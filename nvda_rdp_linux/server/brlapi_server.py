# SPDX-License-Identifier: GPL-2.0-or-later
# From draft-nvda-orca-rdp faae513, experiment 06 (rdaccess_brlapi/brlapi_server.py).
# Written from the protocol as the BrlAPI client library sends and expects it
# (brltty@3c0a178: Programs/brlapi_protocol.h, Programs/brlapi_client.c,
# Programs/brlapi_server.c, Programs/brlapi_param.h). No BRLTTY code copied.

"""A minimal BrlAPI server, protocol version 8, on the GLib loop, for one
virtual braille display.

It speaks just enough of the protocol for a client such as Orca
(orca@7f241c6: src/orca/braille.py) to use the display as it would a display
driven by BRLTTY:

1. handshake: server version, client version, key authorization;
2. display size, entering and leaving tty mode, key ranges, priority;
3. write packets (text, attributes, cursor), handed to the owner;
4. key packets (BrlAPI command codes) sent by the owner to the client.

Several clients may connect. Like BRLTTY with no screen focus, the last
client that wrote is the one shown, and keys go to the last client that
entered tty mode and accepts them.
"""

from __future__ import annotations

import contextlib
import enum
import hmac
import logging
import os
import secrets
import socket
import struct
from collections.abc import Callable
from dataclasses import dataclass, field

from gi.repository import GLib

from .socket_writer import SocketWriter

LOG = logging.getLogger(__name__)

PROTOCOL_VERSION = 8
MAX_PACKET_SIZE = 4096
HEADER = struct.Struct("!II")  # payload size, packet type


def _type(name: str) -> int:
    return ord(name) if len(name) == 1 else (ord(name[0]) << 8) | ord(name[1])


# brlapi_protocol.h:58-81
P_VERSION = _type("v")
P_AUTH = _type("a")
P_GETDRIVERNAME = _type("n")
P_GETMODELID = _type("d")
P_GETDISPLAYSIZE = _type("s")
P_ENTERTTYMODE = _type("t")
P_SETFOCUS = _type("F")
P_LEAVETTYMODE = _type("L")
P_KEY = _type("k")
P_IGNOREKEYRANGES = _type("m")
P_ACCEPTKEYRANGES = _type("u")
P_WRITE = _type("w")
P_ACK = _type("A")
P_ERROR = _type("e")
P_SYNCHRONIZE = _type("Z")
P_PARAM_VALUE = _type("PV")

AUTH_KEY = ord("K")  # brlapi_protocol.h, BRLAPI_AUTH_KEY

# brlapi_protocol.h:129-135
WF_DISPLAYNUMBER = 0x01
WF_REGION = 0x02
WF_TEXT = 0x04
WF_ATTR_AND = 0x08
WF_ATTR_OR = 0x10
WF_CURSOR = 0x20
WF_CHARSET = 0x40

# brlapi.h.in:1292-1318
ERROR_UNKNOWN_INSTRUCTION = 4
ERROR_ILLEGAL_INSTRUCTION = 5
ERROR_INVALID_PACKET = 7
ERROR_AUTHENTICATION = 17

DRIVER_NAME = b"RDAccess"
MODEL_ID = b"nvda"


@dataclass
class Write:
    """One write packet, decoded."""

    region_begin: int = 0
    region_size: int = 0
    text: str | None = None
    and_mask: bytes | None = None
    or_mask: bytes | None = None
    cursor: int | None = None  # None: leave as is; 0: no cursor; n: cell n (1-based)


def parse_write(payload: bytes, display_size: int) -> Write:
    """Decodes a write packet (field order: brlapi_client.c, brlapi__write)."""

    (flags,) = struct.unpack_from("!I", payload, 0)
    pos = 4
    w = Write()
    if flags & WF_DISPLAYNUMBER:
        pos += 4
    if flags & WF_REGION:
        w.region_begin, size = struct.unpack_from("!Ii", payload, pos)
        pos += 8
        w.region_size = abs(size)
    else:
        w.region_begin, w.region_size = 1, display_size
    raw_text = None
    if flags & WF_TEXT:
        (length,) = struct.unpack_from("!I", payload, pos)
        pos += 4
        raw_text = payload[pos : pos + length]
        pos += length
    if flags & WF_ATTR_AND:
        w.and_mask = payload[pos : pos + w.region_size]
        pos += w.region_size
    if flags & WF_ATTR_OR:
        w.or_mask = payload[pos : pos + w.region_size]
        pos += w.region_size
    if flags & WF_CURSOR:
        (w.cursor,) = struct.unpack_from("!I", payload, pos)
        pos += 4
    charset = "UTF-8"
    if flags & WF_CHARSET:
        length = payload[pos]
        charset = payload[pos + 1 : pos + 1 + length].decode("ascii", "replace") or "UTF-8"
        pos += 1 + length
    if raw_text is not None:
        try:
            w.text = raw_text.decode(charset, "replace")
        except LookupError:
            w.text = raw_text.decode("latin-1")
    return w


class _State(enum.Enum):
    VERSION = enum.auto()
    AUTH = enum.auto()
    READY = enum.auto()


@dataclass
class _Connection:
    sock: socket.socket
    watch_id: int = 0
    buffer: bytearray = field(default_factory=bytearray)
    state: _State = _State.VERSION
    in_tty: bool = False
    accepted: list[tuple[int, int]] = field(default_factory=list)
    serial: int = 0
    writer: SocketWriter = field(init=False)


class BrlapiServer:
    """Listens on 127.0.0.1:<port> and serves one virtual display."""

    def __init__(self, port: int, key_path: str, on_write: Callable[[Write], None]) -> None:
        self._port = port
        self._key_path = key_path
        self._on_write = on_write
        self._key = b""
        self._listener: socket.socket | None = None
        self._listen_id = 0
        self._connections: list[_Connection] = []
        self._serial = 0
        # Packets a client sends once authorized.
        self._requests: dict[int, Callable[[_Connection, bytes], None]] = {
            P_GETDISPLAYSIZE: self._get_display_size,
            P_ENTERTTYMODE: self._enter_tty_mode,
            P_LEAVETTYMODE: self._leave_tty_mode,
            P_SETFOCUS: self._set_focus,
            P_IGNOREKEYRANGES: self._key_ranges(accept=False),
            P_ACCEPTKEYRANGES: self._key_ranges(accept=True),
            P_WRITE: self._write,
            # Setting a parameter (Orca sets its client priority): accepted, ignored.
            P_PARAM_VALUE: self._ack,
            P_SYNCHRONIZE: self._ack,
            P_GETDRIVERNAME: self._get_driver_name,
            P_GETMODELID: self._get_model_id,
        }
        self.display_size = 0

    # Lifecycle

    def start(self) -> None:
        self._key = secrets.token_bytes(32)
        fd = os.open(self._key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(self._key)
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", self._port))
        listener.listen(4)
        listener.setblocking(False)
        self._listener = listener
        self._listen_id = GLib.io_add_watch(
            listener.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN, self._on_accept
        )
        LOG.info("listening on 127.0.0.1:%d, key in %s", self._port, self._key_path)

    def stop(self) -> None:
        self.disconnect_all()
        if self._listen_id:
            GLib.source_remove(self._listen_id)
            self._listen_id = 0
        if self._listener is not None:
            self._listener.close()
            self._listener = None

    def disconnect_all(self) -> None:
        for conn in list(self._connections):
            self._close(conn)

    @property
    def has_clients(self) -> bool:
        return any(c.in_tty for c in self._connections)

    # Keys

    def send_key(self, code: int) -> bool:
        """Sends a key code to the client in tty mode that accepts it."""

        candidates = [c for c in self._connections if c.in_tty]
        for conn in sorted(candidates, key=lambda c: c.serial, reverse=True):
            if any(first <= code <= last for first, last in conn.accepted):
                self._send(conn, P_KEY, struct.pack("!II", code >> 32, code & 0xFFFFFFFF))
                return True
        LOG.debug("no client accepts key %#x", code)
        return False

    # Connections

    def _on_accept(self, _fd: int, _condition: GLib.IOCondition) -> bool:
        assert self._listener is not None
        try:
            sock, _addr = self._listener.accept()
        except BlockingIOError:
            return GLib.SOURCE_CONTINUE
        conn = _Connection(sock)

        def on_write_error(reason: str) -> None:
            LOG.warning("send failed: %s", reason)
            # Not while the packet being handled may still use the connection.
            GLib.idle_add(self._close_later, conn)

        conn.writer = SocketWriter(sock, on_write_error)  # Non-blocking from here.
        conn.watch_id = GLib.io_add_watch(
            sock.fileno(),
            GLib.PRIORITY_DEFAULT,
            GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
            self._on_readable,
            conn,
        )
        self._connections.append(conn)
        self._send(conn, P_VERSION, struct.pack("!I", PROTOCOL_VERSION))
        LOG.info("BrlAPI client connected")
        return GLib.SOURCE_CONTINUE

    def _close(self, conn: _Connection) -> None:
        if conn.watch_id:
            GLib.source_remove(conn.watch_id)
            conn.watch_id = 0
        conn.writer.close()
        with contextlib.suppress(OSError):
            conn.sock.close()
        if conn in self._connections:
            self._connections.remove(conn)
            LOG.info("BrlAPI client disconnected")

    def _send(self, conn: _Connection, packet_type: int, payload: bytes = b"") -> None:
        conn.writer.write(HEADER.pack(len(payload), packet_type) + payload)

    def _send_error(self, conn: _Connection, code: int) -> None:
        self._send(conn, P_ERROR, struct.pack("!I", code))

    def _close_later(self, conn: _Connection) -> bool:
        self._close(conn)
        return GLib.SOURCE_REMOVE

    def _close_from_watch(self, conn: _Connection) -> bool:
        """Close ``conn`` from its own watch, which GLib then removes."""
        conn.watch_id = 0
        self._close(conn)
        return GLib.SOURCE_REMOVE

    def _on_readable(self, _fd: int, condition: GLib.IOCondition, conn: _Connection) -> bool:
        try:
            data = conn.sock.recv(65536)
        except BlockingIOError:
            return GLib.SOURCE_CONTINUE
        except OSError:
            data = b""
        if not data:
            return self._close_from_watch(conn)
        conn.buffer.extend(data)
        while len(conn.buffer) >= HEADER.size:
            size, packet_type = HEADER.unpack_from(conn.buffer)
            if size > MAX_PACKET_SIZE:
                LOG.warning("packet too large (%d), closing", size)
                return self._close_from_watch(conn)
            end = HEADER.size + size
            if len(conn.buffer) < end:
                break
            payload = bytes(conn.buffer[HEADER.size : end])
            del conn.buffer[:end]
            if not self._handle(conn, packet_type, payload):
                return self._close_from_watch(conn)
        return GLib.SOURCE_CONTINUE

    # Packets

    def _handle(self, conn: _Connection, packet_type: int, payload: bytes) -> bool:
        """Returns False to close the connection."""
        if conn.state is _State.VERSION:
            return self._handle_version(conn, packet_type, payload)
        if conn.state is _State.AUTH:
            return self._handle_auth(conn, packet_type, payload)
        handler = self._requests.get(packet_type)
        if handler is None:
            LOG.debug("unsupported packet type %#x", packet_type)
            self._send_error(conn, ERROR_UNKNOWN_INSTRUCTION)
        else:
            handler(conn, payload)
        return True

    def _handle_version(self, conn: _Connection, packet_type: int, payload: bytes) -> bool:
        if (
            packet_type != P_VERSION
            or len(payload) < 4
            or struct.unpack("!I", payload[:4])[0] < PROTOCOL_VERSION
        ):
            self._send_error(conn, ERROR_INVALID_PACKET)
            return False
        conn.state = _State.AUTH
        self._send(conn, P_AUTH, struct.pack("!I", AUTH_KEY))
        return True

    def _handle_auth(self, conn: _Connection, packet_type: int, payload: bytes) -> bool:
        ok = (
            packet_type == P_AUTH
            and len(payload) >= 4
            and struct.unpack("!I", payload[:4])[0] == AUTH_KEY
            and hmac.compare_digest(payload[4:], self._key)
        )
        if not ok:
            LOG.warning("authorization refused")
            self._send_error(conn, ERROR_AUTHENTICATION)
            return False
        conn.state = _State.READY
        self._send(conn, P_ACK)
        return True

    # Requests of an authorized client

    def _ack(self, conn: _Connection, _payload: bytes) -> None:
        self._send(conn, P_ACK)

    def _get_display_size(self, conn: _Connection, _payload: bytes) -> None:
        self._send(conn, P_GETDISPLAYSIZE, struct.pack("!II", self.display_size, 1))

    def _get_driver_name(self, conn: _Connection, _payload: bytes) -> None:
        self._send(conn, P_GETDRIVERNAME, DRIVER_NAME + b"\0")

    def _get_model_id(self, conn: _Connection, _payload: bytes) -> None:
        self._send(conn, P_GETMODELID, MODEL_ID + b"\0")

    def _enter_tty_mode(self, conn: _Connection, _payload: bytes) -> None:
        conn.in_tty = True
        self._bring_forward(conn)
        self._send(conn, P_ACK)

    def _leave_tty_mode(self, conn: _Connection, _payload: bytes) -> None:
        conn.in_tty = False
        conn.accepted = []
        self._send(conn, P_ACK)

    def _set_focus(self, _conn: _Connection, _payload: bytes) -> None:
        pass  # no reply (brlapi_client.c, brlapi__setFocus)

    def _key_ranges(self, accept: bool) -> Callable[[_Connection, bytes], None]:
        def handle(conn: _Connection, payload: bytes) -> None:
            ranges = [
                (
                    struct.unpack_from("!Q", payload, i)[0],
                    struct.unpack_from("!Q", payload, i + 8)[0],
                )
                for i in range(0, len(payload) - 15, 16)
            ]
            self._update_ranges(conn, ranges, accept)
            self._send(conn, P_ACK)

        return handle

    def _write(self, conn: _Connection, payload: bytes) -> None:
        if not conn.in_tty:
            self._send_error(conn, ERROR_ILLEGAL_INSTRUCTION)
            return
        try:
            write = parse_write(payload, self.display_size)
        except (struct.error, IndexError):
            self._send_error(conn, ERROR_INVALID_PACKET)
            return
        self._bring_forward(conn)
        self._on_write(write)

    def _bring_forward(self, conn: _Connection) -> None:
        """``conn`` becomes the last client that wrote or entered tty mode."""
        self._serial += 1
        conn.serial = self._serial

    @staticmethod
    def _update_ranges(conn: _Connection, ranges: list[tuple[int, int]], accept: bool) -> None:
        if accept:
            conn.accepted.extend(ranges)
            return
        kept: list[tuple[int, int]] = []
        for first, last in conn.accepted:
            pieces = [(first, last)]
            for ifirst, ilast in ranges:
                next_pieces = []
                for a, b in pieces:
                    if ilast < a or ifirst > b:
                        next_pieces.append((a, b))
                        continue
                    if a < ifirst:
                        next_pieces.append((a, ifirst - 1))
                    if b > ilast:
                        next_pieces.append((ilast + 1, b))
                pieces = next_pieces
            kept.extend(pieces)
        conn.accepted = kept
