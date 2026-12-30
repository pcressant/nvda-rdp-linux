from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

import pytest

from nvda_rdp_linux import __version__
from nvda_rdp_linux.app import parse_arguments, serve
from nvda_rdp_linux.client.ipc import UnixFrameServer, receive_frames, send_frame
from nvda_rdp_linux.client.router import SessionRouter
from nvda_rdp_linux.client.session import RdAccessSession


def test_language_and_channel_options() -> None:
    args = parse_arguments(["--language", "de_DE", "--no-braille"])
    assert (args.language, args.no_speech, args.no_braille) == ("de_DE", False, True)
    with pytest.raises(SystemExit):
        parse_arguments(["--no-speech", "--no-braille"])


def test_version_option(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        parse_arguments(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == f"nvda-rdp-client {__version__}\n"


class FakeNotifier:
    def __init__(self) -> None:
        self.events: list[bool] = []
        self.disconnected = threading.Semaphore(0)

    def notify(self, connected: bool) -> None:
        self.events.append(connected)
        if not connected:
            self.disconnected.release()


class EchoSession(RdAccessSession):
    """Answers each payload; ``bug`` breaks it."""

    KIND = "test"

    def feed(self, payload: bytes) -> None:
        if payload == b"bug":
            raise KeyError("protocol bug")
        self._send_payload(payload)


def connect(path: Path) -> socket.socket:
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(5)
    client.connect(str(path))
    return client


def test_sessions_are_served_together_and_fail_alone(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "speech.sock"
    notifier = FakeNotifier()
    router: SessionRouter[EchoSession] = SessionRouter()
    with UnixFrameServer(path) as server:
        threading.Thread(
            target=serve,
            args=(server, lambda send: EchoSession(send=send), notifier, router),
            daemon=True,
        ).start()
        with connect(path) as first, connect(path) as second, connect(path) as broken:
            frames = [receive_frames(client) for client in (first, second)]
            # The connection of each one is answered while the others are open.
            assert [next(received) for received in frames] == [b"\x11", b"\x11"]
            for received in frames:
                assert json.loads(next(received))["type"] == "protocol_version"
            send_frame(broken, b"bug")
            assert notifier.disconnected.acquire(timeout=5)
            for client, received in zip((second, first), reversed(frames), strict=True):
                payload = json.dumps({"to": client.fileno()}).encode()
                send_frame(client, payload)
                assert next(received) == payload
            assert len(router.sessions) == 2
        for _client in range(2):
            assert notifier.disconnected.acquire(timeout=5)
    assert router.sessions == []
    assert "unexpected error on the test channel" in caplog.text
    assert sorted(notifier.events) == [False] * 3 + [True] * 3
