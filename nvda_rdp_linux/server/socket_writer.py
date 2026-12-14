# SPDX-License-Identifier: GPL-2.0-or-later

"""Writes to a non-blocking socket without blocking the GLib loop.

A server must not stop because one peer (GNOME Remote Desktop's channel,
a BrlAPI client) stops reading: what the socket does not take at once waits,
in order, and goes when the socket is writable again.  A peer that lets more
than ``max_pending`` bytes wait is taken as gone.
"""

from __future__ import annotations

import socket
from collections.abc import Callable

from gi.repository import GLib

MAX_PENDING = 1024 * 1024


class SocketWriter:
    """``on_error`` is called once, with the reason, when writing fails; the
    writer then drops everything, and its owner closes the socket."""

    def __init__(
        self,
        sock: socket.socket,
        on_error: Callable[[str], None],
        max_pending: int = MAX_PENDING,
    ) -> None:
        sock.setblocking(False)
        self._sock = sock
        self._on_error = on_error
        self._max_pending = max_pending
        self._pending = bytearray()
        self._watch_id = 0
        self._failed = False
        self._on_sent: Callable[[], None] | None = None

    def write(self, data: bytes) -> bool:
        """Send ``data`` now or once the socket is writable; False if writing failed."""
        if self._failed:
            return False
        if self._pending:
            # Behind what is already waiting, to keep the order.
            if len(self._pending) + len(data) > self._max_pending:
                self._fail(f"the peer does not read ({len(self._pending)} bytes waiting)")
                return False
            self._pending.extend(data)
            return True
        try:
            sent = self._sock.send(data)
        except BlockingIOError:
            sent = 0
        except OSError as error:
            self._fail(str(error))
            return False
        if sent < len(data):
            self._pending.extend(data[sent:])
            self._watch_id = GLib.io_add_watch(
                self._sock.fileno(), GLib.PRIORITY_DEFAULT, GLib.IOCondition.OUT, self._on_writable
            )
        return True

    def when_sent(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` once everything written so far has gone, now if
        nothing waits; never if writing fails."""
        if self._failed:
            return
        if self._pending:
            self._on_sent = callback
        else:
            callback()

    def close(self) -> None:
        """Drop what waits; the owner closes the socket."""
        self._failed = True
        self._on_sent = None
        self._pending.clear()
        if self._watch_id:
            GLib.source_remove(self._watch_id)
            self._watch_id = 0

    def _on_writable(self, _fd: int, _condition: GLib.IOCondition) -> bool:
        try:
            sent = self._sock.send(self._pending)
        except BlockingIOError:
            return GLib.SOURCE_CONTINUE
        except OSError as error:
            self._watch_id = 0
            self._fail(str(error))
            return GLib.SOURCE_REMOVE
        del self._pending[:sent]
        if self._pending:
            return GLib.SOURCE_CONTINUE
        self._watch_id = 0
        on_sent, self._on_sent = self._on_sent, None
        if on_sent is not None:
            on_sent()
        return GLib.SOURCE_REMOVE

    def _fail(self, reason: str) -> None:
        self.close()
        self._on_error(reason)
