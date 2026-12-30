from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from nvda_rdp_linux.client.protocol import (
    ProtocolSession,
    render_sequence,
)
from nvda_rdp_linux.common.rdaccess import (
    CONNECTION_XON,
    MESSAGE_PROTOCOL_VERSION,
    encode_json_line,
    legacy_protocol_version_frame,
)
from nvda_rdp_linux.common.speech import Prosody

PROTOCOL_VERSION_2_LEGACY = legacy_protocol_version_frame(b"S")
# What the client announces right after XON, without waiting for the server.
CLIENT_VERSION = encode_json_line(MESSAGE_PROTOCOL_VERSION, version=2, channel="NVDA-SPEECH")

FIXTURES = (
    Path(__file__).parents[1] / "fixtures" / "rdaccess-v2-2da84e8496519cf23614c0cfb3ace61ee0f9cd95"
)


def fixture_bytes(name: str) -> bytes:
    return bytes.fromhex((FIXTURES / name).read_text())


class FakeOutput:
    def __init__(self) -> None:
        self.spoken: list[tuple[str, bool]] = []
        self.done_callbacks: list[Callable[[], None]] = []
        self.begin_callbacks: list[Callable[[], None]] = []
        self.mark_callbacks: list[Callable[[str], None]] = []
        self.marks: list[tuple[tuple[int, str], ...]] = []
        self.cancel_count = 0
        self.states: list[dict[str, object]] = []
        self.breaks: list[int] = []
        self.pauses: list[bool] = []
        self.settings: dict[str, object] = {"rate": 75, "voice": "fr"}

    def speak(
        self,
        text: str,
        *,
        character_mode: bool = False,
        marks: tuple[tuple[int, str], ...] = (),
        on_begin: Callable[[], None] | None = None,
        on_mark: Callable[[str], None] | None = None,
        on_done: Callable[[], None] | None = None,
        **state: object,
    ) -> None:
        self.spoken.append((text, character_mode))
        self.states.append(state)
        self.marks.append(marks)
        if on_begin is not None:
            self.begin_callbacks.append(on_begin)
        if on_mark is not None:
            self.mark_callbacks.append(on_mark)
        if on_done is not None:
            self.done_callbacks.append(on_done)

    def insert_break(self, milliseconds: int) -> None:
        self.breaks.append(milliseconds)

    def cancel(self) -> None:
        self.cancel_count += 1

    def pause(self, switch: bool) -> None:
        self.pauses.append(switch)

    def available_languages(self) -> list[str | None]:
        return ["en", "fr", None]

    def supported_settings(self, language: str) -> list[object]:
        return [["NumericDriverSetting", {"id": "rate", "language": language}]]

    def get_setting(self, setting_id: str) -> object:
        return self.settings[setting_id]

    def set_setting(self, setting_id: str, value: object) -> bool:
        if setting_id not in self.settings:
            return False
        self.settings[setting_id] = value
        return True

    def available_values(self, setting_id: str) -> dict[str, object] | None:
        return {"fr": ["VoiceInfo", {"id": "fr", "displayName": "fr", "language": "fr"}]}


def test_render_text_only() -> None:
    assert render_sequence(["hello ", "world"]).text == "hello world"


def test_render_real_index_command() -> None:
    rendered = render_sequence(["Bureau  ", "fenêtre  ", ["IndexCommand", {"index": 1}]])
    assert rendered.text == "Bureau  fenêtre"
    assert rendered.commands[0].name == "IndexCommand"
    assert rendered.commands[0].parameters == {"index": 1}


def test_render_character_mode_segments() -> None:
    rendered = render_sequence(
        [
            "Alt+",
            ["CharacterModeCommand", {"state": True, "isDefault": False}],
            "F",
            ["CharacterModeCommand", {"state": False, "isDefault": True}],
            "1 sur 3",
        ]
    )
    assert [(segment.text, segment.character_mode) for segment in rendered.segments] == [
        ("Alt+", False),
        ("F", True),
        ("1 sur 3", False),
    ]


def test_character_mode_is_limited_to_one_speak_message() -> None:
    output = FakeOutput()
    session = ProtocolSession(output)
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(
        b'{"type":"speak","sequence":[["CharacterModeCommand",'
        b'{"state":true,"isDefault":false}],"q"]}\n'
    )
    session.feed(b'{"type":"speak","sequence":["normal"]}\n')
    assert output.spoken == [("q", True), ("normal", False)]


def test_real_character_mode_fixture_preserves_order() -> None:
    output = FakeOutput()
    session = ProtocolSession(output)
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(fixture_bytes("character-mode-speak-v2-jsonl.hex"))
    assert output.spoken == [("Quitter  ", False), ("q", True)]


def test_indexes_are_sent_only_when_speech_finishes() -> None:
    output = FakeOutput()
    sent: list[bytes] = []
    session = ProtocolSession(output, send=sent.append)
    session.connect()
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(b'{"type":"speak","sequence":["mot",["IndexCommand",{"index":7}]]}\n')
    assert sent == [CONNECTION_XON, CLIENT_VERSION]

    output.done_callbacks[-1]()

    assert sent[-2:] == [
        b'{"index": 7, "type": "index"}\n',
        b'{"index": 0, "type": "index"}\n',
    ]


def test_muting_cancels_locally_and_reports_done() -> None:
    output = FakeOutput()
    sent: list[bytes] = []
    session = ProtocolSession(output, send=sent.append)
    session.connect()
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(b'{"type":"speak","sequence":["long text",["IndexCommand",{"index":3}]]}\n')

    session.set_muted(True)
    session.set_muted(True)

    assert output.cancel_count == 1
    assert sent[-1] == b'{"index": 0, "type": "index"}\n'


def test_muting_survives_a_broken_transport() -> None:
    def broken(_payload: bytes) -> None:
        raise BrokenPipeError

    output = FakeOutput()
    session = ProtocolSession(output, send=broken)
    session._connected = True
    session.set_muted(True)
    assert output.cancel_count == 1


def test_speech_received_while_muted_is_reported_done_without_speaking() -> None:
    # What NVDA says after the blur, e.g. about the Alt key that the RDP
    # client releases when it loses the focus, must not be heard.
    output = FakeOutput()
    sent: list[bytes] = []
    session = ProtocolSession(output, send=sent.append)
    session.connect()
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.set_muted(True)
    del sent[:]

    session.feed(
        b'{"type":"speak","sequence":[["IndexCommand",{"index":4}],"Barre de menus",'
        b'["IndexCommand",{"index":5}],"Fichier",["IndexCommand",{"index":6}]]}\n'
    )

    assert output.spoken == []
    assert output.cancel_count == 1
    assert [json.loads(payload)["index"] for payload in sent] == [4, 5, 6, 0]


def test_muted_session_leaves_the_shared_voice_alone() -> None:
    output = FakeOutput()
    sent: list[bytes] = []
    session = ProtocolSession(output, send=sent.append, enable_pause=True)
    session.set_muted(True)
    session.connect()
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(b'{"type":"cancel"}\n{"type":"pause_speech","switch":true}\n')
    assert (output.cancel_count, output.pauses) == (0, [])
    assert sent[-1] == b'{"index": 0, "type": "index"}\n'


def test_muting_a_paused_session_resumes_the_shared_voice() -> None:
    output = FakeOutput()
    session = ProtocolSession(output, send=lambda _payload: None, enable_pause=True)
    session.connect()
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(b'{"type":"pause_speech","switch":true}\n')
    session.set_muted(True)
    session.disconnect()
    assert output.pauses == [True, False]


def test_reactions_are_reported_before_they_are_handled() -> None:
    output = FakeOutput()
    seen: list[tuple[bool, int]] = []
    session = ProtocolSession(
        output, on_reaction=lambda to_user: seen.append((to_user, output.cancel_count))
    )
    session.feed(b'{"type":"cancel"}\n{"type":"speak","sequence":["a"]}\n')
    assert seen == [(True, 0), (False, 1)]


def test_unmuting_speaks_again() -> None:
    output = FakeOutput()
    session = ProtocolSession(output)
    session.connect()
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.set_muted(True)
    session.feed(b'{"type":"speak","sequence":["hidden"]}\n')
    session.set_muted(False)
    session.feed(b'{"type":"speak","sequence":["back"]}\n')
    assert output.spoken == [("back", False)]
    assert output.cancel_count == 1


def test_unmuting_an_unmuted_session_does_nothing() -> None:
    output = FakeOutput()
    session = ProtocolSession(output)
    session.set_muted(False)
    assert output.cancel_count == 0


def test_unknown_command_is_not_spoken(caplog: pytest.LogCaptureFixture) -> None:
    rendered = render_sequence(["safe", ["FutureCommand", {"value": 3}]])
    assert rendered.text == "safe"
    assert rendered.commands[0].name == "FutureCommand"
    assert "ignoring unsupported speech command" in caplog.text


def test_real_handshake_and_speak_fixture() -> None:
    output = FakeOutput()
    sent: list[bytes] = []
    session = ProtocolSession(output, send=sent.append)
    session.connect()
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(fixture_bytes("server-protocol-version-v2-jsonl.hex"))
    session.feed(fixture_bytes("first-speak-v2-jsonl.hex"))
    assert sent == [CONNECTION_XON, CLIENT_VERSION]
    assert output.spoken == [("Bureau  fenêtre", False)]


def test_language_request_sends_json_attribute_value() -> None:
    output = FakeOutput()
    sent: list[bytes] = []
    session = ProtocolSession(output, send=sent.append, language="fr")
    session.connect()
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(fixture_bytes("server-language-request-v2-jsonl.hex"))
    assert sent == [
        CONNECTION_XON,
        CLIENT_VERSION,
        b'{"attribute": "language", "value": "fr", "type": "attribute_value"}\n',
    ]


def test_real_supported_commands_request_sends_implemented_commands() -> None:
    output = FakeOutput()
    sent: list[bytes] = []
    session = ProtocolSession(output, send=sent.append)
    session.connect()
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(fixture_bytes("server-supported-commands-v2-jsonl.hex"))
    assert sent == [
        CONNECTION_XON,
        CLIENT_VERSION,
        (
            b'{"attribute": "supportedCommands", "value": '
            b'["BreakCommand", "CharacterModeCommand", "IndexCommand", "LangChangeCommand", '
            b'"PitchCommand", "RateCommand", "VolumeCommand"], "type": "attribute_value"}\n'
        ),
    ]


def test_cancel() -> None:
    output = FakeOutput()
    session = ProtocolSession(output)
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(b'{"type":"cancel"}\n')
    assert output.cancel_count == 1


def test_real_pause_fixture_is_recognized_and_ignored(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("DEBUG")
    output = FakeOutput()
    session = ProtocolSession(output)
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(fixture_bytes("pause-speech-v2-jsonl.hex"))
    session.feed(b'{"switch": false, "type": "pause_speech"}\n')
    assert "ignoring unsupported pause_speech switch=True" in caplog.text
    assert "ignoring unsupported pause_speech switch=False" in caplog.text


@pytest.mark.parametrize("switch", [None, 1, "true"])
def test_invalid_pause_switch_is_ignored(
    switch: object,
    caplog: pytest.LogCaptureFixture,
) -> None:
    output = FakeOutput()
    session = ProtocolSession(output)
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(json.dumps({"switch": switch, "type": "pause_speech"}).encode() + b"\n")
    assert "invalid pause_speech switch" in caplog.text


def test_disconnect_discards_fragment_and_allows_reconnect() -> None:
    output = FakeOutput()
    sent: list[bytes] = []
    session = ProtocolSession(output, send=sent.append)
    session.connect()
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(b'{"type":"speak","sequence":["stale')
    session.disconnect()
    session.connect()
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    session.feed(b'{"type":"speak","sequence":["fresh"]}\n')
    assert output.spoken == [("fresh", False)]
    assert sent == [
        CONNECTION_XON,
        CLIENT_VERSION,
        CONNECTION_XON,
        CLIENT_VERSION,
    ]


# Synthetic messages below follow RDAccess 2.0.5's serializer format
# ([ClassName, __dict__] pairs); they were not captured from a real session.


def connected_session(**kwargs) -> tuple[ProtocolSession, FakeOutput, list[bytes]]:
    output = FakeOutput()
    sent: list[bytes] = []
    session = ProtocolSession(output, send=sent.append, **kwargs)
    session.connect()
    session.feed(PROTOCOL_VERSION_2_LEGACY)
    sent.clear()
    return session, output, sent


def speak_line(*sequence: object) -> bytes:
    return json.dumps({"sequence": list(sequence), "type": "speak"}).encode() + b"\n"


def test_render_prosody_language_and_break() -> None:
    rendered = render_sequence(
        [
            "a ",
            ["PitchCommand", {"_offset": 20, "_multiplier": 1, "isDefault": False}],
            ["LangChangeCommand", {"lang": "en_US", "isDefault": False}],
            "b ",
            ["BreakCommand", {"time": 250}],
            ["RateCommand", {"_offset": 0, "_multiplier": 0.5, "isDefault": False}],
            "c",
        ]
    )
    a, b, c = rendered.segments
    assert (a.text, a.pitch, a.language) == ("a ", Prosody(), None)
    assert (b.text, b.pitch, b.language) == ("b ", Prosody(offset=20), "en_US")
    assert (c.text, c.rate, c.break_before_ms) == ("c", Prosody(multiplier=0.5), 250)
    assert c.pitch == Prosody(offset=20)


def test_prosody_apply_mirrors_nvda_new_value() -> None:
    assert Prosody(offset=10).apply(50) == 60
    assert Prosody(multiplier=1.5).apply(50) == 75
    assert Prosody(offset=80).apply(50) == 100
    assert Prosody().apply(42) == 42


def test_indexes_do_not_split_text_and_are_reported_in_order() -> None:
    # Orca marks every word: one Speech Dispatcher message per word would put
    # a pause between words.
    session, output, sent = connected_session()
    session.feed(
        speak_line(
            ["IndexCommand", {"index": 1}],
            "one ",
            ["IndexCommand", {"index": 2}],
            "two",
            ["IndexCommand", {"index": 3}],
        )
    )
    assert output.spoken == [("one two", False)]
    assert output.marks == [((4, "2"),)]
    output.begin_callbacks[0]()
    assert [json.loads(p)["index"] for p in sent] == [1]
    output.mark_callbacks[0]("2")
    assert [json.loads(p)["index"] for p in sent] == [1, 2]
    output.done_callbacks[0]()
    assert [json.loads(p)["index"] for p in sent] == [1, 2, 3, 0]


def test_orca_word_marks_stay_in_one_message() -> None:
    # What the server sends for Orca's "<mark/>word <mark/>word" SSML.
    rendered = render_sequence(
        [
            ["IndexCommand", {"index": 10}],
            ["IndexCommand", {"index": 11}],
            "Bonjour ",
            ["IndexCommand", {"index": 12}],
            "le ",
            ["IndexCommand", {"index": 13}],
            "monde",
            ["IndexCommand", {"index": 14}],
        ]
    )
    (segment,) = rendered.segments
    assert segment.text == "Bonjour le monde"
    assert segment.leading_indexes == (10, 11)
    assert segment.marks == ((8, 12), (11, 13))
    assert segment.indexes == (14,)


def test_marks_next_to_whitespace_are_leading_or_trailing() -> None:
    rendered = render_sequence(
        ["  ", ["IndexCommand", {"index": 1}], "mot  ", ["IndexCommand", {"index": 2}], " "]
    )
    (segment,) = rendered.segments
    assert (segment.text, segment.leading_indexes, segment.marks, segment.indexes) == (
        "mot",
        (1,),
        (),
        (2,),
    )


def test_marks_shift_with_stripped_leading_whitespace() -> None:
    rendered = render_sequence(["  un ", ["IndexCommand", {"index": 1}], "deux"])
    assert rendered.segments[0].marks == ((3, 1),)
    assert rendered.segments[0].text[3:] == "deux"


def test_character_mode_reports_inner_indexes_at_the_end() -> None:
    session, output, sent = connected_session()
    session.feed(
        speak_line(
            ["CharacterModeCommand", {"state": True}],
            "a",
            ["IndexCommand", {"index": 1}],
            "b",
        )
    )
    assert output.spoken == [("ab", True)]
    assert output.marks == [()]
    output.done_callbacks[0]()
    assert [json.loads(p)["index"] for p in sent] == [1, 0]


def test_state_change_still_splits_and_keeps_index_order() -> None:
    rendered = render_sequence(
        [
            "a ",
            ["IndexCommand", {"index": 1}],
            "b",
            ["PitchCommand", {"_offset": 10, "_multiplier": 1, "isDefault": False}],
            ["IndexCommand", {"index": 2}],
            "c",
        ]
    )
    first, second = rendered.segments
    assert (first.text, first.marks, first.indexes) == ("a b", ((2, 1),), (2,))
    assert (second.text, second.all_indexes) == ("c", ())


def test_sequence_without_text_reports_indexes_immediately() -> None:
    session, output, sent = connected_session()
    session.feed(speak_line(["IndexCommand", {"index": 4}], "  "))
    assert output.spoken == []
    assert [json.loads(p)["index"] for p in sent] == [4, 0]


def test_cancel_reports_done_speaking() -> None:
    session, output, sent = connected_session()
    session.feed(b'{"type":"cancel"}\n')
    assert output.cancel_count == 1
    assert sent == [b'{"index": 0, "type": "index"}\n']


def test_pitch_change_wraps_remote_speech() -> None:
    session, output, _sent = connected_session(pitch_change=10)
    session.feed(speak_line("mot"))
    assert output.states == [
        {"language": None, "pitch": Prosody(offset=10), "rate": Prosody(), "volume": Prosody()}
    ]


def test_break_is_inserted_before_text() -> None:
    session, output, _sent = connected_session()
    session.feed(speak_line("a", ["BreakCommand", {"time": 300}], "b"))
    assert output.breaks == [300]
    assert output.spoken == [("a", False), ("b", False)]


def test_end_utterance_and_phoneme_text() -> None:
    rendered = render_sequence(
        ["a", ["EndUtteranceCommand", {}], ["PhonemeCommand", {"ipa": "x", "text": "b"}]]
    )
    assert [segment.text for segment in rendered.segments] == ["a", "b"]


def test_invalid_prosody_is_ignored(caplog: pytest.LogCaptureFixture) -> None:
    rendered = render_sequence(["a", ["PitchCommand", {"_offset": "x"}], "b"])
    assert [segment.text for segment in rendered.segments] == ["ab"]
    assert "ignoring invalid PitchCommand" in caplog.text


def test_pause_is_forwarded_when_enabled() -> None:
    session, output, _sent = connected_session(enable_pause=True)
    session.feed(b'{"switch": true, "type": "pause_speech"}\n')
    session.feed(b'{"switch": false, "type": "pause_speech"}\n')
    assert output.pauses == [True, False]


class FakeAudio:
    def __init__(self) -> None:
        self.tones: list[tuple[object, ...]] = []
        self.waves: list[str] = []

    def tone(self, hz, length, left=50, right=50) -> bool:
        self.tones.append((hz, length, left, right))
        return True

    def wave(self, file_name: str) -> bool:
        self.waves.append(file_name)
        return True


def test_tone_and_wave_reach_audio_output() -> None:
    audio = FakeAudio()
    session, _output, _sent = connected_session(audio=audio)
    session.feed(b'{"hz": 440, "length": 40, "left": 50, "right": 50, "type": "tone"}\n')
    session.feed(b'{"fileName": "waves\\\\error.wav", "asynchronous": true, "type": "wave"}\n')
    session.feed(b'{"hz": "loud", "length": 40, "type": "tone"}\n')
    assert audio.tones == [(440, 40, 50, 50)]
    assert audio.waves == ["waves\\error.wav"]


def test_tone_and_wave_are_dropped_while_muted() -> None:
    audio = FakeAudio()
    session, _output, _sent = connected_session(audio=audio)
    session.set_muted(True)
    session.feed(b'{"hz": 440, "length": 40, "left": 50, "right": 50, "type": "tone"}\n')
    session.feed(b'{"fileName": "waves\\\\error.wav", "asynchronous": true, "type": "wave"}\n')
    session.set_muted(False)
    session.feed(b'{"hz": 880, "length": 40, "left": 50, "right": 50, "type": "tone"}\n')
    assert audio.tones == [(880, 40, 50, 50)]
    assert audio.waves == []


def test_available_languages_attribute() -> None:
    session, _output, sent = connected_session()
    session.feed(b'{"attribute":"_availableLanguages","type":"attribute_request"}\n')
    assert json.loads(sent[-1])["value"] == ["en", "fr", None]


def test_settings_are_hidden_without_settings_management() -> None:
    session, output, sent = connected_session()
    for attribute in ("supportedSettings", "setting_rate", "availableVoices"):
        session.feed(json.dumps({"attribute": attribute, "type": "attribute_request"}).encode())
        session.feed(b"\n")
    session.feed(b'{"attribute":"setting_rate","value":10,"type":"attribute_value"}\n')
    assert [json.loads(p)["value"] for p in sent] == [[], None, {}]
    assert output.settings["rate"] == 75


def test_settings_management_reads_and_writes_settings() -> None:
    session, output, sent = connected_session(settings_management=True, language="fr")
    for attribute in ("supportedSettings", "setting_rate", "setting_voice", "availableVoices"):
        session.feed(json.dumps({"attribute": attribute, "type": "attribute_request"}).encode())
        session.feed(b"\n")
    session.feed(b'{"attribute":"setting_rate","value":40,"type":"attribute_value"}\n')
    values = [json.loads(p)["value"] for p in sent]
    assert values[0] == [["NumericDriverSetting", {"id": "rate", "language": "fr"}]]
    assert values[1:3] == [75, "fr"]
    assert values[3]["fr"][0] == "VoiceInfo"
    assert output.settings["rate"] == 40


def test_unknown_setting_is_not_answered() -> None:
    session, _output, sent = connected_session(settings_management=True)
    session.feed(b'{"attribute":"setting_inflection","type":"attribute_request"}\n')
    session.feed(b'{"attribute":"availableVariants","type":"attribute_request"}\n')
    assert sent == []
