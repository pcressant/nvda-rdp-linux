"""Persistent Speech Dispatcher output.

Voice parameters are kept on NVDA's 0–100 scale (which is also Orca's) and
converted to SSIP's -100..100 scale when sent: ``SSIP = 2 × value − 100``.
Per-segment prosody and language changes from the speech sequence are
applied relative to these base values and only sent to Speech Dispatcher
when they differ from what was last applied.
"""

from __future__ import annotations

import functools
import html
import logging
import threading
from collections.abc import Callable
from typing import Any

from ..common import settings
from ..common.language import DEFAULT_LANGUAGE, nvda_language, speechd_language
from ..common.speech import DEFAULT_PROSODY, Prosody

LOG = logging.getLogger(__name__)

DEFAULT_PITCH = 50
DEFAULT_VOLUME = 100
DEFAULT_ORCA_RATE = 75
DEFAULT_OUTPUT_MODULE = "espeak-ng"


def percent_to_ssip(value: int) -> int:
    """A rate, pitch or volume from NVDA's (and Orca's) 0–100 scale to SSIP's."""
    if not 0 <= value <= 100:
        raise ValueError("voice parameters must be between 0 and 100")
    return 2 * value - 100


def orca_rate_to_ssip(rate: int) -> int:
    """Orca's rate, on the same 0–100 scale, as SSIP's."""
    return percent_to_ssip(rate)


def ssml_with_marks(text: str, marks: tuple[tuple[int, str], ...]) -> str:
    """``text`` as an SSML document with a ``<mark/>`` at each (offset, name)."""
    parts = ["<speak>"]
    position = 0
    for offset, name in sorted(marks, key=lambda mark: mark[0]):
        parts.append(html.escape(text[position:offset], quote=False))
        parts.append(f'<mark name="{html.escape(name)}"/>')
        position = max(position, offset)
    parts.append(html.escape(text[position:], quote=False))
    parts.append("</speak>")
    return "".join(parts)


def _locked(method: Callable[..., Any]) -> Callable[..., Any]:
    """Serialize a method on the instance's lock (see ``SpeechDispatcherOutput``)."""

    @functools.wraps(method)
    def wrapper(self: SpeechDispatcherOutput, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


class SpeechDispatcherOutput:
    """One SSIP connection shared by the speech and braille channel threads.

    ``SSIPClient`` does not serialize commands sent from several threads, and
    ``speak`` sends several commands that must stay together (language,
    prosody, spelling, text); every public method therefore holds one lock.
    Speech Dispatcher callbacks run on its own thread and only report indexes,
    they never take this lock.
    """

    def __init__(
        self,
        *,
        language: str = DEFAULT_LANGUAGE,
        orca_rate: int = DEFAULT_ORCA_RATE,
        output_module: str = DEFAULT_OUTPUT_MODULE,
        pitch: int = DEFAULT_PITCH,
        volume: int = DEFAULT_VOLUME,
    ) -> None:
        from speechd.client import SSIPClient

        self._lock = threading.RLock()
        # Messages this client has submitted, so that a delayed cancel of all
        # clients can tell whether it would also cut this client's speech.
        self._submitted = 0
        self._client = SSIPClient(
            "nvda-rdp-linux",
            component="rdaccess",
            autospawn=True,
        )
        self._client.set_output_module(output_module)
        self._client.set_language(speechd_language(language))
        ssip_rate = orca_rate_to_ssip(orca_rate)
        self._client.set_rate(ssip_rate)
        self._language = language
        self._values = {
            settings.SETTING_RATE: orca_rate,
            settings.SETTING_PITCH: pitch,
            settings.SETTING_VOLUME: volume,
        }
        self._applied = dict(self._values)
        self._applied_language = language
        self._voice: str | None = None
        self._voices: tuple[tuple[str, str | None, str | None], ...] | None = None
        if pitch != DEFAULT_PITCH:
            self._client.set_pitch(percent_to_ssip(pitch))
        if volume != DEFAULT_VOLUME:
            self._client.set_volume(percent_to_ssip(volume))
        LOG.info(
            "connected to Speech Dispatcher module=%s language=%s Orca-rate=%d SSIP-rate=%d",
            output_module,
            language,
            orca_rate,
            ssip_rate,
        )

    @_locked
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
    ) -> None:
        """Speak ``text`` as one Speech Dispatcher message.

        ``marks`` are (offset in ``text``, name) pairs: the message is then
        sent as SSML with a ``<mark/>`` at each offset, and ``on_mark``
        receives each name when the synthesizer reaches it.  A single
        character in ``character_mode`` is sent as a ``CHAR`` (see ``_char``);
        longer text in ``character_mode`` is spelled by the output module.
        """
        from speechd.client import CallbackType, DataMode

        handlers: dict[object, Callable[..., None]] = {}
        if on_begin is not None:
            handlers[CallbackType.BEGIN] = lambda **_kwargs: on_begin()
        if marks and on_mark is not None:
            handlers[CallbackType.INDEX_MARK] = lambda index_mark="", **_kwargs: on_mark(index_mark)
        if on_done is not None:
            handlers[CallbackType.END] = lambda **_kwargs: on_done()

        def callback(event_type: object, **kwargs: object) -> None:
            handler = handlers.get(event_type)
            if handler is not None:
                handler(**kwargs)

        self._apply_language(language or self._language)
        self._apply_prosody(settings.SETTING_PITCH, pitch)
        self._apply_prosody(settings.SETTING_RATE, rate)
        self._apply_prosody(settings.SETTING_VOLUME, volume)
        if character_mode and len(text) == 1:
            self._submitted += 1
            self._char(text, callback if handlers else None, tuple(handlers))
            LOG.debug("Speech Dispatcher accepted char %r", text)
            return
        self._client.set_spelling(character_mode)
        ssml = bool(marks) and not character_mode
        if ssml:
            self._client.set_data_mode(DataMode.SSML)
        self._submitted += 1
        try:
            self._client.speak(
                ssml_with_marks(text, marks) if ssml else text,
                callback=callback if handlers else None,
                event_types=tuple(handlers) if handlers else None,
            )
        finally:
            if ssml:
                self._client.set_data_mode(DataMode.TEXT)
            if character_mode:
                self._client.set_spelling(False)
        LOG.debug(
            "Speech Dispatcher accepted speak character_mode=%s marks=%d text=%r",
            character_mode,
            len(marks),
            text,
        )

    def _char(
        self,
        character: str,
        callback: Callable[..., None] | None,
        event_types: tuple[object, ...],
    ) -> None:
        """Send ``character`` as an SSIP ``CHAR``, as Orca does for a local character.

        Speech Dispatcher names a ``CHAR`` from its own character-level symbol
        tables, whatever the output module, where spelling mode would leave
        punctuation and symbols to the module (espeak-ng reads "●" as its
        code).  ``SSIPClient.char`` neither returns the message id nor takes a
        callback, so the command goes through its connection and the callback
        is registered as ``SSIPClient.speak`` does.
        """
        _code, _message, data = self._client._conn.send_command(
            "CHAR", character.replace(" ", "space")
        )
        if callback is not None:
            self._client._callback_handler.add_callback(int(data[0]), callback, event_types)

    @_locked
    def insert_break(self, milliseconds: int) -> None:
        from speechd.client import DataMode

        self._client.set_data_mode(DataMode.SSML)
        self._submitted += 1
        try:
            self._client.speak(f'<speak><break time="{int(milliseconds)}ms"/></speak>')
        finally:
            self._client.set_data_mode(DataMode.TEXT)
        LOG.debug("Speech Dispatcher accepted break of %d ms", milliseconds)

    @_locked
    def cancel(self) -> None:
        self._client.cancel()
        LOG.debug("Speech Dispatcher accepted cancel")

    @property
    def submitted(self) -> int:
        """Number of messages this client has submitted so far."""
        return self._submitted

    @_locked
    def cancel_all(self, *, unless_submitted_after: int | None = None) -> bool:
        """Stop the speech of every Speech Dispatcher client, Orca included.

        Speech Dispatcher cannot list its clients, so the local screen reader
        cannot be cancelled alone.  With ``unless_submitted_after``, nothing is
        cancelled once this client has submitted a message since that count
        (see ``submitted``): its own speech must not be cut.  Returns whether
        the cancel was sent.
        """
        from speechd.client import Scope

        if unless_submitted_after is not None and self._submitted != unless_submitted_after:
            LOG.debug("not cancelling all clients: remote speech started meanwhile")
            return False
        self._client.cancel(Scope.ALL)
        LOG.debug("Speech Dispatcher accepted cancel of all clients")
        return True

    @_locked
    def pause(self, switch: bool) -> None:
        if switch:
            self._client.pause()
        else:
            self._client.resume()
        LOG.debug("Speech Dispatcher accepted %s", "pause" if switch else "resume")

    @_locked
    def close(self) -> None:
        self._client.close()
        LOG.info("closed Speech Dispatcher connection")

    # Voice state

    def _apply_language(self, language: str) -> None:
        if language == self._applied_language:
            return
        self._client.set_language(speechd_language(language))
        self._applied_language = language

    def _apply_prosody(self, setting_id: str, prosody: Prosody) -> None:
        value = prosody.apply(self._values[setting_id])
        if value == self._applied[setting_id]:
            return
        # SSIPClient.set_rate / set_pitch / set_volume
        getattr(self._client, f"set_{setting_id}")(percent_to_ssip(value))
        self._applied[setting_id] = value

    def _synthesis_voices(self) -> tuple[tuple[str, str | None, str | None], ...]:
        if self._voices is None:
            self._voices = tuple(self._client.list_synthesis_voices())
        return self._voices

    @_locked
    def available_languages(self) -> list[str | None]:
        """Encode like RDAccess's ``encodeAvailableLanguages``: sorted, None last."""
        languages: set[str | None] = {self._language}
        for _name, language, _variant in self._synthesis_voices():
            languages.add(nvda_language(language) if language else None)
        return sorted(languages, key=lambda lang: (lang is None, lang or ""))

    # Driver settings management

    @_locked
    def supported_settings(self, language: str) -> list[object]:
        result: list[object] = []
        if self._synthesis_voices():
            result.append(settings.encode_string_setting(settings.SETTING_VOICE, language))
        result.extend(
            [
                settings.encode_numeric_setting(settings.NumericSetting(setting_id), language)
                for setting_id in (settings.SETTING_RATE, settings.SETTING_PITCH)
            ]
        )
        result.append(
            settings.encode_numeric_setting(
                settings.NumericSetting(settings.SETTING_VOLUME, default=DEFAULT_VOLUME), language
            )
        )
        return result

    @_locked
    def get_setting(self, setting_id: str) -> object:
        if setting_id in self._values:
            return self._values[setting_id]
        if setting_id == settings.SETTING_VOICE:
            return self._current_voice()
        raise KeyError(setting_id)

    @_locked
    def set_setting(self, setting_id: str, value: object) -> bool:
        if setting_id in self._values:
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100:
                return False
            self._values[setting_id] = value
            return True
        if setting_id == settings.SETTING_VOICE:
            names = {name for name, _language, _variant in self._synthesis_voices()}
            if not isinstance(value, str) or value not in names:
                return False
            self._client.set_synthesis_voice(value)
            self._voice = value
            return True
        return False

    @_locked
    def available_values(self, setting_id: str) -> dict[str, object] | None:
        if setting_id != settings.SETTING_VOICE:
            return None
        return {
            name: settings.encode_voice_info(
                name,
                f"{name} ({variant})" if variant else name,
                nvda_language(language) if language else None,
            )
            for name, language, variant in self._synthesis_voices()
        }

    def _current_voice(self) -> str | None:
        if self._voice is None:
            voices = self._synthesis_voices()
            wanted = speechd_language(self._language).casefold()
            for name, language, _variant in voices:
                if language and language.casefold().startswith(wanted):
                    self._voice = name
                    break
            else:
                self._voice = voices[0][0] if voices else None
        return self._voice


class LocalSpeechSilencer:
    """Silence the local screen reader when the RDP client gets the focus.

    The mirror of muting the remote speech on blur: what Orca was saying, and
    what it says about the RDP window it has just been switched to, must not
    talk over the remote NVDA.  Orca reacts to the same AT-SPI activation as
    the focus tracker, so its announcement can reach Speech Dispatcher just
    after the first cancel; a second cancel follows ``repeat_after`` seconds
    later, unless the focus has moved again or the remote NVDA has started
    speaking meanwhile.
    """

    def __init__(
        self,
        output: SpeechDispatcherOutput,
        *,
        repeat_after: float = 0.3,
        timer_factory: Callable[[float, Callable[[], None]], Any] = threading.Timer,
    ) -> None:
        self._output = output
        self._repeat_after = repeat_after
        self._timer_factory = timer_factory
        self._lock = threading.Lock()
        self._generation = 0
        self._timer: Any = None

    def focus_changed(self, active: bool) -> None:
        with self._lock:
            self._generation += 1
            generation = self._generation
            self._cancel_timer()
            if not active:
                return
            LOG.info("silencing local speech: RDP client has the focus")
            if not self._cancel_all():
                return
            mark = self._output.submitted
            self._timer = self._timer_factory(
                self._repeat_after, lambda: self._repeat(generation, mark)
            )
            self._timer.daemon = True
            self._timer.start()

    def close(self) -> None:
        with self._lock:
            self._generation += 1
            self._cancel_timer()

    def _repeat(self, generation: int, mark: int) -> None:
        with self._lock:
            if generation != self._generation:
                return
            self._timer = None
            self._cancel_all(unless_submitted_after=mark)

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _cancel_all(self, **kwargs: Any) -> bool:
        try:
            self._output.cancel_all(**kwargs)
        except Exception as error:  # noqa: BLE001 - SSIP failure from the AT-SPI thread.
            LOG.warning("cannot silence local speech: %s", error)
            return False
        return True
