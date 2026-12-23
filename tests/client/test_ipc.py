from __future__ import annotations

import os
import socket
from pathlib import Path

import pytest

from nvda_rdp_linux.client.ipc import (
    UnixFrameServer,
    default_socket_paths,
    peer_pid,
    receive_frames,
)
from nvda_rdp_linux.common.framing import encode_frame


def test_socket_permissions_and_framing(tmp_path: Path) -> None:
    path = tmp_path / "private" / "speech.sock"
    with UnixFrameServer(path) as server:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.connect(str(path))
        with client, server.accept() as connection:
            client.sendall(encode_frame(b"one") + encode_frame(b"two"))
            client.shutdown(socket.SHUT_WR)
            assert list(receive_frames(connection)) == [b"one", b"two"]
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.parent.stat().st_mode & 0o777 == 0o700
    assert not path.exists()


def test_reconnect_after_disconnect(tmp_path: Path) -> None:
    path = tmp_path / "speech.sock"
    with UnixFrameServer(path) as server:
        for payload in (b"first", b"second"):
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.connect(str(path))
            with client, server.accept() as connection:
                client.sendall(encode_frame(payload))
                client.shutdown(socket.SHUT_WR)
                assert list(receive_frames(connection)) == [payload]


def test_regular_file_is_never_replaced(tmp_path: Path) -> None:
    path = tmp_path / "speech.sock"
    path.write_text("keep me")
    with pytest.raises(RuntimeError, match="non-socket"), UnixFrameServer(path):
        pass
    assert path.read_text() == "keep me"


def test_default_paths_serve_both_freerdp_channels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NVDA_RDP_SOCKET", raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    assert default_socket_paths() == (
        Path("/run/user/1000/rdaccess/speech.sock"),
        Path("/run/user/1000/nvda-rdp-linux/speech.sock"),
    )
    monkeypatch.setenv("NVDA_RDP_SOCKET", "/tmp/one.sock")
    assert default_socket_paths() == (Path("/tmp/one.sock"),)


def test_accepts_on_every_path(tmp_path: Path) -> None:
    paths = (tmp_path / "rdaccess" / "speech.sock", tmp_path / "nvda-rdp-linux" / "speech.sock")
    with UnixFrameServer(*paths) as server:
        for path in (*paths, *reversed(paths)):
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.connect(str(path))
            with client, server.accept() as connection:
                client.sendall(encode_frame(str(path).encode()))
                client.shutdown(socket.SHUT_WR)
                assert list(receive_frames(connection)) == [str(path).encode()]
    assert not any(path.exists() for path in paths)


def test_failure_on_one_path_releases_the_others(tmp_path: Path) -> None:
    first = tmp_path / "first.sock"
    occupied = tmp_path / "occupied.sock"
    occupied.write_text("keep me")
    with pytest.raises(RuntimeError, match="non-socket"), UnixFrameServer(first, occupied):
        pass
    assert not first.exists()
    assert occupied.read_text() == "keep me"


def test_peer_pid(tmp_path: Path) -> None:
    path = tmp_path / "speech.sock"
    with (
        UnixFrameServer(path) as server,
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client,
    ):
        client.connect(str(path))
        with server.accept() as connection:
            assert peer_pid(connection) == os.getpid()
