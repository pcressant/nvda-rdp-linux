"""Unix socket server connecting the FreeRDP channel to user-space protocol code.

FreeRDP's own ``rdaccess`` channel (3.35) connects to ``rdaccess/`` in the
runtime directory, this project's ``nvda-rdp-dvc`` plugin to
``nvda-rdp-linux/``.  Both use the same frames: the server listens in both
directories and serves one connection at a time.
"""

from __future__ import annotations

import logging
import os
import selectors
import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Self

from ..common.framing import FrameDecoder, encode_frame

LOG = logging.getLogger(__name__)
SOCKET_ENV = "NVDA_RDP_SOCKET"
SOCKET_NAME = "speech.sock"
BRAILLE_SOCKET_ENV = "NVDA_RDP_BRAILLE_SOCKET"
BRAILLE_SOCKET_NAME = "braille.sock"
SOCKET_DIRECTORIES = ("rdaccess", "nvda-rdp-linux")


def default_socket_paths(
    *, environment: str = SOCKET_ENV, name: str = SOCKET_NAME
) -> tuple[Path, ...]:
    """The configured socket alone, or one socket per kind of FreeRDP channel."""
    configured = os.environ.get(environment)
    if configured:
        return (Path(configured),)
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime_dir:
        raise RuntimeError("XDG_RUNTIME_DIR is not set")
    return tuple(Path(runtime_dir) / directory / name for directory in SOCKET_DIRECTORIES)


def _listen(path: Path) -> socket.socket:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    if path.exists():
        if not path.is_socket():
            raise RuntimeError(f"refusing to replace non-socket path: {path}")
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            probe.connect(str(path))
        except ConnectionRefusedError:
            path.unlink()
        else:
            raise RuntimeError(f"another client is already listening on {path}")
        finally:
            probe.close()
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        listener.bind(str(path))
        os.chmod(path, 0o600)
        listener.listen(1)
    except Exception:
        listener.close()
        raise
    LOG.info("listening for FreeRDP on %s", path)
    return listener


class UnixFrameServer:
    """Listen on every path; ``accept`` returns the next connection of any."""

    def __init__(self, *paths: Path) -> None:
        self.paths = paths
        self._listeners: dict[Path, socket.socket] = {}
        self._selector: selectors.BaseSelector | None = None

    def __enter__(self) -> Self:
        self._selector = selectors.DefaultSelector()
        try:
            for path in self.paths:
                listener = _listen(path)
                self._listeners[path] = listener
                self._selector.register(listener, selectors.EVENT_READ, path)
        except Exception:
            self._close()
            raise
        return self

    def __exit__(self, _type: object, _value: object, _traceback: object) -> None:
        self._close()

    def _close(self) -> None:
        if self._selector is not None:
            self._selector.close()
            self._selector = None
        # Only the sockets this server created.
        for path, listener in self._listeners.items():
            listener.close()
            path.unlink(missing_ok=True)
        self._listeners.clear()

    def accept(self) -> socket.socket:
        if self._selector is None:
            raise RuntimeError("server is not listening")
        key, _events = self._selector.select()[0]
        connection, _address = self._listeners[key.data].accept()
        LOG.info("FreeRDP connected on %s", key.data)
        return connection


def receive_frames(connection: socket.socket) -> Iterator[bytes]:
    decoder = FrameDecoder()
    while data := connection.recv(65536):
        yield from decoder.feed(data)


def send_frame(connection: socket.socket, payload: bytes) -> None:
    connection.sendall(encode_frame(payload))
