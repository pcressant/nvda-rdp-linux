"""RDAccess ``NVDA-SPEECH`` client: the Linux counterpart of RDAccess's
``remoteSpeechHandler``.

The remote NVDA sends speech sequences, cancel/pause commands, tones and
wave files; this client renders them through Speech Dispatcher and the local
audio player, reports reached indexes, and answers the attributes the remote
synthesizer driver asks for.
"""

from __future__ import annotations

import functools
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from ..common import settings
from ..common.language import DEFAULT_LANGUAGE
from ..common.rdaccess import is_int, is_number
from ..common.speech import (
    ATTRIBUTE_AVAILABLE_LANGUAGES,
    ATTRIBUTE_LANGUAGE,
    ATTRIBUTE_SUPPORTED_COMMANDS,
    CHANNEL_NAME,
    COMMAND_BREAK,
    COMMAND_CHARACTER_MODE,
    COMMAND_END_UTTERANCE,
    COMMAND_INDEX,
    COMMAND_LANG_CHANGE,
    COMMAND_PHONEME,
    COMMAND_PITCH,
    COMMAND_RATE,
    COMMAND_VOLUME,
    DEFAULT_PROSODY,
    DRIVER_TYPE,
    MESSAGE_CANCEL,
    MESSAGE_INDEX,
    MESSAGE_PAUSE_SPEECH,
    MESSAGE_SPEAK,
    MESSAGE_TONE,
    MESSAGE_WAVE,
    PROSODY_COMMANDS,
    Prosody,
    parse_prosody,
    prosody_command,
)
from .audio import AudioOutput
from .session import MISSING, RdAccessSession

LOG = logging.getLogger(__name__)

SUPPORTED_COMMANDS = tuple(
    sorted(
        (
            COMMAND_BREAK,
            COMMAND_CHARACTER_MODE,
            COMMAND_INDEX,
            COMMAND_LANG_CHANGE,
            COMMAND_PITCH,
            COMMAND_RATE,
            COMMAND_VOLUME,
        )
    )
)
MAX_BREAK_MS = 10000


class SpeechOutput(Protocol):
    def speak(
        self,
        text: str,
        *,
        character_mode: bool = False,
        language: str | None = None,
        pitch: Prosody = DEFAULT_PROSODY,
        rate: Prosody = DEFAULT_PROSODY,
        volume: Prosody = DEFAULT_PROSODY,
        marks: tuple[tuple[int, str], ...] = (),
        on_begin: Callable[[], None] | None = None,
        on_mark: Callable[[str], None] | None = None,
        on_done: Callable[[], None] | None = None,
    ) -> None: ...

    def insert_break(self, milliseconds: int) -> None: ...

    def cancel(self) -> None: ...

    def pause(self, switch: bool) -> None: ...

    def available_languages(self) -> list[str | None]: ...

    def supported_settings(self, language: str) -> list[object]: ...

    def get_setting(self, setting_id: str) -> object: ...

    def set_setting(self, setting_id: str, value: object) -> bool: ...

    def available_values(self, setting_id: str) -> dict[str, object] | None: ...


@dataclass(frozen=True)
class SpeechCommand:
    name: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class SpeechSegment:
    """One Speech Dispatcher message and the state it is spoken with.

    Indexes do not split a message: Orca marks every word, and one Speech
    Dispatcher message per word puts a pause between words.  They are
    reported to the remote NVDA when the synthesizer reaches them:
    ``leading_indexes`` when the message begins, ``marks`` (offset in
    ``text``, index) at an SSML mark inside the text, ``indexes`` once the
    message has been spoken.  ``break_before_ms`` is silence inserted before
    it.
    """

    text: str
    character_mode: bool = False
    language: str | None = None
    pitch: Prosody = DEFAULT_PROSODY
    rate: Prosody = DEFAULT_PROSODY
    volume: Prosody = DEFAULT_PROSODY
    indexes: tuple[int, ...] = ()
    break_before_ms: int = 0
    leading_indexes: tuple[int, ...] = ()
    marks: tuple[tuple[int, int], ...] = ()

    @property
    def all_indexes(self) -> tuple[int, ...]:
        return (*self.leading_indexes, *(index for _offset, index in self.marks), *self.indexes)


def _place_indexes(segment: SpeechSegment, marks: list[tuple[int, int]]) -> SpeechSegment:
    """Sort marks into leading, inner and trailing indexes of ``segment.text``.

    A mark with only whitespace before it is reached when the message begins,
    one with only whitespace after it when the message ends.
    """
    text = segment.text
    leading = list(segment.leading_indexes)
    inner: list[tuple[int, int]] = []
    trailing: list[int] = []
    for offset, index in marks:
        offset = max(0, min(len(text), offset))
        if not text[:offset].strip():
            leading.append(index)
        elif not text[offset:].strip():
            trailing.append(index)
        else:
            inner.append((offset, index))
    return replace(
        segment,
        leading_indexes=tuple(leading),
        marks=tuple(inner),
        indexes=(*trailing, *segment.indexes),
    )


@dataclass(frozen=True)
class RenderedSequence:
    text: str
    commands: tuple[SpeechCommand, ...]
    segments: tuple[SpeechSegment, ...]
    unattached_indexes: tuple[int, ...] = ()


class _SequenceRenderer:
    """The state of ``render_sequence`` while it reads a sequence's items."""

    def __init__(self) -> None:
        self.commands: list[SpeechCommand] = []
        self.segments: list[SpeechSegment] = []
        # Indexes before any text.
        self.leading_indexes: list[int] = []
        # The text of the segment being built, and its marks (offset, index).
        self._parts: list[str] = []
        self._length = 0
        self._marks: list[tuple[int, int]] = []
        # The voice state of the next segment.
        self._character_mode = False
        self._language: str | None = None
        self._prosody = dict.fromkeys(PROSODY_COMMANDS.values(), DEFAULT_PROSODY)
        self._break_ms = 0
        self._handlers: dict[str, Callable[[str, dict[str, Any]], None]] = {
            COMMAND_INDEX: self._index,
            COMMAND_CHARACTER_MODE: self._character_mode_command,
            COMMAND_LANG_CHANGE: self._lang_change,
            COMMAND_BREAK: self._break,
            COMMAND_END_UTTERANCE: lambda _name, _parameters: self.flush_text(),
            COMMAND_PHONEME: self._phoneme,
            **dict.fromkeys(PROSODY_COMMANDS, self._prosody_command),
        }

    # Items

    def feed(self, item: object) -> None:
        if isinstance(item, str):
            self._add_text(item)
            return
        if not (
            isinstance(item, list)
            and len(item) == 2
            and isinstance(item[0], str)
            and isinstance(item[1], dict)
        ):
            LOG.warning("ignoring unsupported speech sequence item: %r", item)
            return
        command = SpeechCommand(item[0], item[1])
        self.commands.append(command)
        handler = self._handlers.get(command.name)
        if handler is None:
            LOG.warning(
                "ignoring unsupported speech command name=%s parameters=%s",
                command.name,
                command.parameters,
            )
            return
        handler(command.name, command.parameters)

    def _add_text(self, text: str) -> None:
        self._parts.append(text)
        self._length += len(text)

    def flush_text(self) -> None:
        """End the segment being built, if it has text."""
        if not self._parts:
            return
        segment = SpeechSegment(
            "".join(self._parts),
            self._character_mode,
            self._language,
            self._prosody["pitch"],
            self._prosody["rate"],
            self._prosody["volume"],
            break_before_ms=self._break_ms,
        )
        self.segments.append(_place_indexes(segment, self._marks))
        self._parts.clear()
        self._marks.clear()
        self._length = 0
        self._break_ms = 0

    # Commands

    def _index(self, _name: str, parameters: dict[str, Any]) -> None:
        index = parameters.get("index")
        if not is_int(index):
            LOG.warning("ignoring invalid IndexCommand parameters=%s", parameters)
            return
        LOG.debug("received IndexCommand parameters=%s", parameters)
        if self._parts:
            self._marks.append((self._length, index))
        elif self.segments:
            last = self.segments[-1]
            self.segments[-1] = replace(last, indexes=(*last.indexes, index))
        else:
            self.leading_indexes.append(index)

    def _character_mode_command(self, _name: str, parameters: dict[str, Any]) -> None:
        value = parameters.get("state")
        if not isinstance(value, bool):
            LOG.warning("ignoring invalid CharacterModeCommand parameters=%s", parameters)
            return
        self.flush_text()
        self._character_mode = value
        LOG.debug("received CharacterModeCommand state=%s", value)

    def _lang_change(self, _name: str, parameters: dict[str, Any]) -> None:
        lang = parameters.get("lang")
        if lang is not None and not isinstance(lang, str):
            LOG.warning("ignoring invalid LangChangeCommand parameters=%s", parameters)
            return
        self.flush_text()
        self._language = lang or None
        LOG.debug("received LangChangeCommand lang=%r", lang)

    def _prosody_command(self, name: str, parameters: dict[str, Any]) -> None:
        prosody = parse_prosody(parameters)
        if prosody is None:
            LOG.warning("ignoring invalid %s parameters=%s", name, parameters)
            return
        self.flush_text()
        self._prosody[PROSODY_COMMANDS[name]] = prosody
        LOG.debug("received %s %s", name, prosody)

    def _break(self, _name: str, parameters: dict[str, Any]) -> None:
        time = parameters.get("time", 0)
        if not is_number(time) or time < 0:
            LOG.warning("ignoring invalid BreakCommand parameters=%s", parameters)
            return
        self.flush_text()
        self._break_ms = min(MAX_BREAK_MS, self._break_ms + int(time))

    def _phoneme(self, _name: str, parameters: dict[str, Any]) -> None:
        text = parameters.get("text")
        if isinstance(text, str):
            self._add_text(text)


def _strip_ends(segments: list[SpeechSegment]) -> None:
    """Strip the whitespace before the first segment and after the last one."""
    if not segments:
        return
    first = segments[0]
    removed = len(first.text) - len(first.text.lstrip())
    segments[0] = replace(
        first,
        text=first.text[removed:],
        marks=tuple((offset - removed, index) for offset, index in first.marks),
    )
    last = segments[-1]
    segments[-1] = replace(last, text=last.text.rstrip())


def _drop_empty(
    segments: list[SpeechSegment], leading_indexes: list[int]
) -> tuple[list[SpeechSegment], list[int]]:
    """The segments with text, the indexes of the others moved to their
    neighbours; and the indexes left without any text."""
    kept: list[SpeechSegment] = []
    pending = list(leading_indexes)
    for segment in segments:
        if segment.text:
            if pending:
                segment = replace(segment, leading_indexes=(*pending, *segment.leading_indexes))
                pending.clear()
            kept.append(segment)
        elif kept:
            kept[-1] = replace(kept[-1], indexes=(*kept[-1].indexes, *segment.all_indexes))
        else:
            pending.extend(segment.all_indexes)
    return kept, pending


def render_sequence(sequence: object) -> RenderedSequence:
    """Split an NVDA speech sequence into segments of uniform voice state.

    Items are plain strings or ``[CommandClassName, __dict__]`` pairs, as
    produced by RDAccess's serializer.  A new segment starts whenever the
    voice state changes and at each utterance end; indexes are placed inside
    the segment they occur in (see ``SpeechSegment``).
    """
    if not isinstance(sequence, list):
        raise TypeError("speak.sequence must be a list")
    renderer = _SequenceRenderer()
    for item in sequence:
        renderer.feed(item)
    renderer.flush_text()
    _strip_ends(renderer.segments)
    kept, unattached = _drop_empty(renderer.segments, renderer.leading_indexes)
    return RenderedSequence(
        "".join(segment.text for segment in kept).strip(),
        tuple(renderer.commands),
        tuple(kept),
        tuple(unattached),
    )


class ProtocolSession(RdAccessSession):
    DRIVER_TYPE = DRIVER_TYPE
    CHANNEL_NAME = CHANNEL_NAME
    KIND = "speech"

    def __init__(
        self,
        output: SpeechOutput,
        *,
        send: Callable[[bytes], None] | None = None,
        language: str = DEFAULT_LANGUAGE,
        audio: AudioOutput | None = None,
        pitch_change: int = 0,
        enable_pause: bool = False,
        settings_management: bool = False,
        request_versions: bool = False,
        on_caps_lock_toggle: Callable[[bool], None] | None = None,
        on_reaction: Callable[[bool], None] | None = None,
    ) -> None:
        super().__init__(
            send=send,
            request_versions=request_versions,
            on_caps_lock_toggle=on_caps_lock_toggle,
        )
        self._output = output
        # Called when NVDA speaks (False) or cancels its speech, as it does at
        # each key press (True).
        self._on_reaction = on_reaction
        self._language = language
        self._audio = audio
        self._pitch_change = pitch_change
        self._enable_pause = enable_pause
        self._settings_management = settings_management
        # Held while a message is rendered and while the mute state changes, so
        # that speech checked before a blur is never submitted after its cancel.
        self._mute_lock = threading.Lock()
        self._muted = False
        self._paused = False

    def disconnect(self) -> None:
        super().disconnect()
        with self._mute_lock:
            self._resume()

    def _handle_channel_message(self, message_type: object, message: dict[str, Any]) -> bool:
        # Before the lock: the reaction may mute or unmute this session.
        if self._on_reaction is not None and message_type in (MESSAGE_SPEAK, MESSAGE_CANCEL):
            self._on_reaction(message_type == MESSAGE_CANCEL)
        with self._mute_lock:
            return self._handle_speech_message(message_type, message)

    def _handle_speech_message(self, message_type: object, message: dict[str, Any]) -> bool:
        if message_type == MESSAGE_SPEAK:
            self._speak(message.get("sequence"))
        elif message_type == MESSAGE_CANCEL:
            # The voice is shared: while muted, this would cut another session.
            if not self._muted:
                LOG.debug("cancelling local speech")
                self._output.cancel()
            self._send_reached_indexes((), done=True)
        elif message_type == MESSAGE_PAUSE_SPEECH:
            self._pause(message)
        elif message_type == MESSAGE_TONE:
            self._tone(message)
        elif message_type == MESSAGE_WAVE:
            self._wave(message)
        else:
            return False
        return True

    def _pause(self, message: dict[str, Any]) -> None:
        switch = message.get("switch")
        if not isinstance(switch, bool):
            LOG.error("invalid pause_speech switch=%r", switch)
        elif self._muted:
            LOG.debug("ignoring pause_speech switch=%s while muted", switch)
        elif self._enable_pause:
            LOG.debug("pausing local speech switch=%s", switch)
            self._output.pause(switch)
            self._paused = switch
        else:
            LOG.debug("ignoring unsupported pause_speech switch=%s", switch)

    def _resume(self) -> None:
        """Leave the shared voice usable by the other sessions."""
        if not self._paused:
            return
        self._paused = False
        try:
            self._output.pause(False)
        except Exception as error:  # noqa: BLE001 - SSIP failure from another thread.
            LOG.warning("cannot resume speech: %s", error)

    def _wave(self, message: dict[str, Any]) -> None:
        file_name = message.get("fileName")
        if not isinstance(file_name, str):
            LOG.error("invalid wave message: %r", message)
        elif self._muted:
            LOG.debug("ignoring wave fileName=%r while muted", file_name)
        elif self._audio is None:
            LOG.debug("ignoring wave fileName=%r without audio output", file_name)
        else:
            self._audio.wave(file_name)

    def set_muted(self, muted: bool) -> None:
        """Mute or unmute the remote speech, beeps and sounds.

        The RDP client mutes the session while it does not have the focus, so
        that the remote voice does not talk over the local screen reader.
        Muting cancels this client's Speech Dispatcher messages, as NVDA's own
        cancel would; while muted, speech that still arrives (for instance
        what NVDA says about the keys the RDP client releases on blur) is not
        spoken but reported as done at once, so that NVDA never waits for it.
        A session muted before it connects has nothing to stop, and must not
        cut the session that is speaking.
        """
        with self._mute_lock:
            if muted == self._muted:
                return
            self._muted = muted
            if not muted:
                LOG.info("unmuting remote speech: RDP client has the focus")
                return
            if not self._connected:
                return
            LOG.info("muting remote speech: RDP client lost focus")
            try:
                self._output.cancel()
                self._send_reached_indexes((), done=True)
            except Exception as error:  # noqa: BLE001 - SSIP or IPC failure from another thread.
                LOG.warning("cannot stop remote speech: %s", error)
            self._resume()

    def _speak(self, sequence: object) -> None:
        if isinstance(sequence, list) and self._pitch_change != 0:
            sequence = [
                prosody_command(COMMAND_PITCH, Prosody(self._pitch_change)),
                *sequence,
                prosody_command(COMMAND_PITCH),
            ]
        try:
            rendered = render_sequence(sequence)
        except (TypeError, ValueError) as error:
            LOG.error("invalid speak message: %s", error)
            return
        if not rendered.segments:
            self._send_reached_indexes(rendered.unattached_indexes, done=True)
            return
        if self._muted:
            LOG.debug("not speaking while muted text=%r", rendered.text)
            indexes = [index for segment in rendered.segments for index in segment.all_indexes]
            self._send_reached_indexes((*indexes, *rendered.unattached_indexes), done=True)
            return
        LOG.debug("submitting speech text=%r", rendered.text)
        last = len(rendered.segments) - 1
        for position, segment in enumerate(rendered.segments):
            if segment.character_mode and segment.marks:
                # Spelled text stays plain text: its inner indexes are reported
                # once it has been spoken.
                segment = replace(
                    segment,
                    marks=(),
                    indexes=(*(index for _offset, index in segment.marks), *segment.indexes),
                )
            on_begin = None
            if segment.leading_indexes:
                on_begin = self._index_reporter(segment.leading_indexes, done=False)
            on_done = None
            if segment.indexes or position == last:
                on_done = self._index_reporter(segment.indexes, done=position == last)
            if segment.break_before_ms:
                self._output.insert_break(segment.break_before_ms)
            self._output.speak(
                segment.text,
                character_mode=segment.character_mode,
                language=segment.language,
                pitch=segment.pitch,
                rate=segment.rate,
                volume=segment.volume,
                marks=tuple((offset, str(index)) for offset, index in segment.marks),
                on_begin=on_begin,
                on_mark=self._mark_reporter if segment.marks else None,
                on_done=on_done,
            )

    def _mark_reporter(self, name: str) -> None:
        try:
            index = int(name)
        except ValueError:
            LOG.debug("ignoring Speech Dispatcher mark %r", name)
            return
        self._send_reached_indexes((index,), done=False)

    def _index_reporter(self, indexes: tuple[int, ...], *, done: bool) -> Callable[[], None]:
        return functools.partial(self._send_reached_indexes, indexes, done=done)

    def _tone(self, message: dict[str, Any]) -> None:
        hz = message.get("hz")
        length = message.get("length")
        left = message.get("left", 50)
        right = message.get("right", 50)
        if not (is_number(hz) and is_number(length) and is_number(left) and is_number(right)):
            LOG.error("invalid tone message: %r", message)
        elif self._muted:
            LOG.debug("ignoring tone hz=%r length=%r while muted", hz, length)
        elif self._audio is None:
            LOG.debug("ignoring tone hz=%r length=%r without audio output", hz, length)
        else:
            self._audio.tone(hz, int(length), int(left), int(right))

    def _send_reached_indexes(self, indexes: tuple[int, ...], *, done: bool) -> None:
        """Report indexes; index 0 is RDAccess's "done speaking" sentinel."""
        for index in (*indexes, 0) if done else indexes:
            if self.send_message(MESSAGE_INDEX, index=index):
                LOG.debug("sent speech index=%d", index)

    def _attribute_value(self, attribute: str) -> object:
        if attribute == ATTRIBUTE_LANGUAGE:
            return self._language
        if attribute == ATTRIBUTE_SUPPORTED_COMMANDS:
            return list(SUPPORTED_COMMANDS)
        if attribute == ATTRIBUTE_AVAILABLE_LANGUAGES:
            return self._output.available_languages()
        setting_id = settings.setting_id_from_attribute(attribute)
        if setting_id is not None:
            return self._setting_value(setting_id)
        if settings.is_available_values_attribute(attribute):
            return self._available_values(attribute)
        return super()._attribute_value(attribute)

    def _setting_value(self, setting_id: str) -> object:
        if not self._settings_management:
            return None
        try:
            return self._output.get_setting(setting_id)
        except KeyError:
            return MISSING

    def _available_values(self, attribute: str) -> object:
        if not self._settings_management:
            return {}
        # The voice is the only setting with a list of values.
        if attribute == settings.available_values_attribute(settings.SETTING_VOICE):
            return self._output.available_values(settings.SETTING_VOICE)
        return MISSING

    def _supported_settings(self) -> list[object]:
        if not self._settings_management:
            return []
        return self._output.supported_settings(self._language)

    def _handle_channel_attribute_value(self, attribute: str, value: object) -> bool:
        setting_id = settings.setting_id_from_attribute(attribute)
        if setting_id is None:
            return False
        if not self._settings_management:
            LOG.info("ignoring %s=%r: settings management is disabled", attribute, value)
        elif self._output.set_setting(setting_id, value):
            LOG.info("applied remote setting %s=%r", setting_id, value)
        else:
            LOG.warning("refused remote setting %s=%r", setting_id, value)
        return True
