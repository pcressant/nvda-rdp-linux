from __future__ import annotations

import pytest

from nvda_rdp_linux.client.speech import (
    LocalSpeechSilencer,
    SpeechDispatcherOutput,
    orca_rate_to_ssip,
)


@pytest.mark.parametrize(
    ("orca_rate", "ssip_rate"),
    [(0, -100), (50, 0), (70, 40), (75, 50), (100, 100)],
)
def test_orca_rate_to_ssip(orca_rate: int, ssip_rate: int) -> None:
    assert orca_rate_to_ssip(orca_rate) == ssip_rate


@pytest.mark.parametrize("rate", [-1, 101])
def test_invalid_orca_rate(rate: int) -> None:
    with pytest.raises(ValueError):
        orca_rate_to_ssip(rate)


class FakeConnection:
    def __init__(self, calls: list[tuple[object, ...]]) -> None:
        self.calls = calls

    def send_command(self, command: str, *args: object) -> tuple[int, str, tuple[str, ...]]:
        self.calls.append((command.lower(), *args))
        return 225, "OK MESSAGE QUEUED", ("42",)


class FakeCallbackHandler:
    def __init__(self) -> None:
        self.callbacks: dict[int, tuple[object, object]] = {}

    def add_callback(self, msg_id: int, callback: object, event_types: object) -> None:
        self.callbacks[msg_id] = (callback, event_types)


class FakeSSIPClient:
    instance: FakeSSIPClient

    def __init__(self, *_args: object, **_kwargs: object) -> None:
        self.calls: list[tuple[object, ...]] = []
        self._conn = FakeConnection(self.calls)
        self._callback_handler = FakeCallbackHandler()
        FakeSSIPClient.instance = self

    def set_output_module(self, value: str) -> None:
        self.calls.append(("module", value))

    def set_language(self, value: str) -> None:
        self.calls.append(("language", value))

    def set_rate(self, value: int) -> None:
        self.calls.append(("rate", value))

    def set_spelling(self, value: bool) -> None:
        self.calls.append(("spelling", value))

    def speak(
        self,
        text: str,
        callback: object = None,
        event_types: object = None,
    ) -> None:
        self.calls.append(("speak", text, callback, event_types))

    def cancel(self, scope: object = "self") -> None:
        self.calls.append(("cancel",) if scope == "self" else ("cancel", scope))

    def close(self) -> None:
        self.calls.append(("close",))


def test_character_mode_spells_longer_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("speechd.client.SSIPClient", FakeSSIPClient)
    output = SpeechDispatcherOutput()
    client = FakeSSIPClient.instance
    client.calls.clear()

    output.speak("qu", character_mode=True)
    output.speak("normal")

    assert client.calls == [
        ("spelling", True),
        ("speak", "qu", None, None),
        ("spelling", False),
        ("spelling", False),
        ("speak", "normal", None, None),
    ]


@pytest.mark.parametrize(
    ("character", "argument"), [(".", "."), ("●", "●"), (" ", "space"), ("q", "q")]
)
def test_single_character_in_character_mode_is_a_char(
    monkeypatch: pytest.MonkeyPatch, character: str, argument: str
) -> None:
    # Speech Dispatcher names a CHAR from its own symbol tables, as for Orca's
    # local characters; spelling mode would leave "." silent and "●" to the
    # module, which espeak-ng reads as a character code.
    monkeypatch.setattr("speechd.client.SSIPClient", FakeSSIPClient)
    output = SpeechDispatcherOutput()
    client = FakeSSIPClient.instance
    client.calls.clear()
    submitted = output.submitted

    output.speak(character, character_mode=True)

    assert client.calls == [("char", argument)]
    assert client._callback_handler.callbacks == {}
    assert output.submitted == submitted + 1


def test_char_reports_its_events(monkeypatch: pytest.MonkeyPatch) -> None:
    from speechd.client import CallbackType

    monkeypatch.setattr("speechd.client.SSIPClient", FakeSSIPClient)
    output = SpeechDispatcherOutput()
    client = FakeSSIPClient.instance
    events: list[str] = []

    output.speak(
        ".",
        character_mode=True,
        on_begin=lambda: events.append("begin"),
        on_done=lambda: events.append("end"),
    )

    callback, event_types = client._callback_handler.callbacks[42]
    assert event_types == (CallbackType.BEGIN, CallbackType.END)
    callback(CallbackType.BEGIN)
    callback(CallbackType.END)
    assert events == ["begin", "end"]


def test_speech_dispatcher_end_callback_reports_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from speechd.client import CallbackType

    monkeypatch.setattr("speechd.client.SSIPClient", FakeSSIPClient)
    output = SpeechDispatcherOutput()
    client = FakeSSIPClient.instance
    client.calls.clear()
    done: list[bool] = []

    output.speak("mot", on_done=lambda: done.append(True))
    _name, _text, callback, event_types = client.calls[-1]
    assert event_types == (CallbackType.END,)
    assert callable(callback)
    callback(CallbackType.CANCEL)
    assert done == []
    callback(CallbackType.END)
    assert done == [True]


class RichFakeSSIPClient(FakeSSIPClient):
    voices = (("fr-voice", "fr-FR", None), ("en-voice", "en-US", "f1"), ("other", None, None))

    def set_pitch(self, value: int) -> None:
        self.calls.append(("pitch", value))

    def set_volume(self, value: int) -> None:
        self.calls.append(("volume", value))

    def set_data_mode(self, value: object) -> None:
        self.calls.append(("data_mode", value))

    def set_synthesis_voice(self, value: str) -> None:
        self.calls.append(("voice", value))

    def list_synthesis_voices(self):
        return self.voices

    def pause(self) -> None:
        self.calls.append(("pause",))

    def resume(self) -> None:
        self.calls.append(("resume",))


@pytest.fixture
def rich_output(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[SpeechDispatcherOutput, RichFakeSSIPClient]:
    monkeypatch.setattr("speechd.client.SSIPClient", RichFakeSSIPClient)
    output = SpeechDispatcherOutput(language="fr", orca_rate=50)
    client = RichFakeSSIPClient.instance
    client.calls.clear()
    return output, client


def test_prosody_and_language_are_applied_then_restored(rich_output) -> None:
    from nvda_rdp_linux.common.speech import Prosody

    output, client = rich_output
    output.speak("a", pitch=Prosody(offset=10), language="en_US", rate=Prosody(multiplier=2))
    output.speak("b")
    assert client.calls == [
        ("language", "en-US"),
        ("pitch", 20),
        ("rate", 100),
        ("spelling", False),
        ("speak", "a", None, None),
        ("language", "fr"),
        ("pitch", 0),
        ("rate", 0),
        ("spelling", False),
        ("speak", "b", None, None),
    ]


def test_break_uses_ssml_mode(rich_output) -> None:
    from speechd.client import DataMode

    output, client = rich_output
    output.insert_break(250)
    assert client.calls == [
        ("data_mode", DataMode.SSML),
        ("speak", '<speak><break time="250ms"/></speak>', None, None),
        ("data_mode", DataMode.TEXT),
    ]


def test_pause_and_resume(rich_output) -> None:
    output, client = rich_output
    output.pause(True)
    output.pause(False)
    assert client.calls == [("pause",), ("resume",)]


def test_available_languages_are_sorted_with_none_last(rich_output) -> None:
    output, _client = rich_output
    assert output.available_languages() == ["en_US", "fr", "fr_FR", None]


def test_settings_round_trip(rich_output) -> None:
    output, client = rich_output
    ids = [setting[1]["id"] for setting in output.supported_settings("fr")]
    assert ids == ["voice", "rate", "pitch", "volume"]
    assert output.get_setting("voice") == "fr-voice"
    assert output.get_setting("volume") == 100
    assert output.set_setting("rate", 80)
    assert not output.set_setting("rate", 101)
    assert not output.set_setting("rate", True)
    assert output.set_setting("voice", "en-voice")
    assert not output.set_setting("voice", "missing")
    assert ("voice", "en-voice") in client.calls
    assert output.available_values("voice")["en-voice"] == [
        "VoiceInfo",
        {"id": "en-voice", "displayName": "en-voice (f1)", "language": "en_US"},
    ]
    output.speak("x")
    assert ("rate", 60) in client.calls


def test_numeric_setting_encoding_matches_nvda_fields() -> None:
    from nvda_rdp_linux.common.settings import NumericSetting, encode_numeric_setting

    name, state = encode_numeric_setting(NumericSetting("pitch"), "fr")
    assert name == "NumericDriverSetting"
    assert set(state) == {
        "id",
        "displayNameWithAccelerator",
        "displayName",
        "availableInSettingsRing",
        "defaultVal",
        "useConfig",
        "minVal",
        "maxVal",
        "minStep",
        "normalStep",
        "largeStep",
    }
    assert state["displayName"] == "Hauteur"


def test_commands_from_two_threads_are_not_interleaved(rich_output) -> None:
    import threading
    import time

    from nvda_rdp_linux.common.speech import Prosody

    output, client = rich_output
    barrier = threading.Barrier(2)

    def yielding(method):
        def call(*args, **kwargs):
            method(*args, **kwargs)
            time.sleep(0.0002)  # let the other thread run, like a real socket round trip

        return call

    client.speak = yielding(client.speak)
    client.set_pitch = yielding(client.set_pitch)

    def worker(text: str, offset: int) -> None:
        barrier.wait()
        for _ in range(50):
            output.speak(text, pitch=Prosody(offset=offset))

    threads = [
        threading.Thread(target=worker, args=("speech", 10)),
        threading.Thread(target=worker, args=("braille", 0)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    # Each speak must be directly preceded by its own spelling reset, and the
    # pitch in force for "speech" must always be the +10 one (SSIP +20).
    pitch = 0
    for call in client.calls:
        if call[0] == "pitch":
            pitch = call[1]
        elif call[0] == "speak":
            assert pitch == (20 if call[1] == "speech" else 0)


def test_marks_are_sent_as_ssml_and_reported(rich_output) -> None:
    from speechd.client import CallbackType, DataMode

    output, client = rich_output
    events: list[object] = []
    output.speak(
        "un & deux",
        marks=((3, "7"),),
        on_begin=lambda: events.append("begin"),
        on_mark=events.append,
        on_done=lambda: events.append("end"),
    )
    assert client.calls[:3] == [
        ("spelling", False),
        ("data_mode", DataMode.SSML),
        (
            "speak",
            '<speak>un <mark name="7"/>&amp; deux</speak>',
            client.calls[2][2],
            (CallbackType.BEGIN, CallbackType.INDEX_MARK, CallbackType.END),
        ),
    ]
    assert client.calls[3:] == [("data_mode", DataMode.TEXT)]
    callback = client.calls[2][2]
    callback(CallbackType.BEGIN)
    callback(CallbackType.INDEX_MARK, index_mark="7")
    callback(CallbackType.END)
    assert events == ["begin", "7", "end"]


def test_text_without_marks_stays_plain_text(rich_output) -> None:
    output, client = rich_output
    output.speak("a < b", on_begin=lambda: None)
    assert [call[0] for call in client.calls] == ["spelling", "speak"]
    assert client.calls[1][1] == "a < b"


def test_cancel_all_spares_speech_submitted_since(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("speechd.client.SSIPClient", FakeSSIPClient)
    output = SpeechDispatcherOutput()
    client = FakeSSIPClient.instance
    mark = output.submitted
    assert output.cancel_all(unless_submitted_after=mark)
    output.speak("bonjour")
    assert not output.cancel_all(unless_submitted_after=mark)
    assert [call for call in client.calls if call[0] == "cancel"] == [("cancel", "all")]


class FakeOutput:
    def __init__(self) -> None:
        self.submitted = 0
        self.cancels: list[int | None] = []
        self.fail = False

    def cancel_all(self, *, unless_submitted_after: int | None = None) -> bool:
        if self.fail:
            raise OSError("no Speech Dispatcher")
        if unless_submitted_after is not None and unless_submitted_after != self.submitted:
            return False
        self.cancels.append(unless_submitted_after)
        return True


class FakeTimer:
    def __init__(self, delay: float, function: object) -> None:
        self.delay = delay
        self.function = function
        self.started = False
        self.cancelled = False

    def start(self) -> None:
        self.started = True

    def cancel(self) -> None:
        self.cancelled = True


def make_silencer() -> tuple[LocalSpeechSilencer, FakeOutput, list[FakeTimer]]:
    output = FakeOutput()
    timers: list[FakeTimer] = []

    def factory(delay: float, function: object) -> FakeTimer:
        timers.append(FakeTimer(delay, function))
        return timers[-1]

    return LocalSpeechSilencer(output, timer_factory=factory), output, timers  # type: ignore[arg-type]


def test_silencer_cancels_local_speech_on_focus_and_once_more() -> None:
    silencer, output, timers = make_silencer()
    silencer.focus_changed(True)
    assert output.cancels == [None]
    assert len(timers) == 1 and timers[0].started and timers[0].delay == 0.3
    # Orca's announcement of the RDP window arrives after the first cancel.
    timers[0].function()  # type: ignore[operator]
    assert output.cancels == [None, 0]


def test_silencer_does_nothing_on_blur() -> None:
    silencer, output, timers = make_silencer()
    silencer.focus_changed(False)
    assert output.cancels == [] and timers == []


def test_silencer_spares_remote_speech_started_meanwhile() -> None:
    silencer, output, timers = make_silencer()
    silencer.focus_changed(True)
    output.submitted += 1
    timers[0].function()  # type: ignore[operator]
    assert output.cancels == [None]


def test_silencer_drops_the_second_cancel_when_focus_moves_again() -> None:
    silencer, output, timers = make_silencer()
    silencer.focus_changed(True)
    silencer.focus_changed(False)
    assert timers[0].cancelled
    # A timer already firing must not cut what Orca says about the new window.
    timers[0].function()  # type: ignore[operator]
    assert output.cancels == [None]


def test_silencer_close_drops_the_second_cancel() -> None:
    silencer, output, timers = make_silencer()
    silencer.focus_changed(True)
    silencer.close()
    timers[0].function()  # type: ignore[operator]
    assert timers[0].cancelled and output.cancels == [None]


def test_silencer_survives_speech_dispatcher_failure(caplog: pytest.LogCaptureFixture) -> None:
    silencer, output, timers = make_silencer()
    output.fail = True
    silencer.focus_changed(True)
    assert timers == []
    assert "cannot silence local speech" in caplog.text
