# SPDX-License-Identifier: GPL-2.0-or-later
# Interface from gnome-remote-desktop!475 (branch rdp-channel-door,
# GNOME/gnome-remote-desktop#394): src/org.gnome.RemoteDesktop.Rdp.Channels.xml
# and docs/rdp-channels.md. No code copied.

"""GNOME Remote Desktop's channel door: dynamic virtual channels over D-Bus.

With the door, each GNOME Remote Desktop daemon in the session
(``org.gnome.RemoteDesktop.Handover``, ``.Headless`` or ``.User``) exports
one object per RDP connection under ``/org/gnome/RemoteDesktop/Rdp/Connections``,
listed by an object manager there.  Its ``OpenChannel (name)`` returns, once
the client has accepted the channel, one end of a Unix stream socket that
carries each channel message in one frame of the 32-bit length framing: the
framing of the preload's sockets.  Only channels named in a ``channels.d``
file can be opened, and at the login screen only those that allow it.

A GNOME Remote Desktop without the door either owns no such name or answers
with an unknown object or method: the caller then falls back to the preload.
"""

from __future__ import annotations

import enum
import logging
import socket
from collections.abc import Callable
from dataclasses import dataclass

from gi.repository import Gio, GLib

LOG = logging.getLogger(__name__)

# The daemons that can hold an RDP connection in the session, most specific
# first: the remote login (and its login screen), headless, desktop sharing.
BUS_NAMES = (
    "org.gnome.RemoteDesktop.Handover",
    "org.gnome.RemoteDesktop.Headless",
    "org.gnome.RemoteDesktop.User",
)
CONNECTIONS_PATH = "/org/gnome/RemoteDesktop/Rdp/Connections"
CHANNELS_INTERFACE = "org.gnome.RemoteDesktop.Rdp.Channels"
OBJECT_MANAGER_INTERFACE = "org.freedesktop.DBus.ObjectManager"
ERROR_PREFIX = "org.gnome.RemoteDesktop.Error."
# The daemon gives the client 10 s to accept a channel; leave it the time to
# answer.
OPEN_TIMEOUT_MS = 20000
LIST_TIMEOUT_MS = 5000


class Outcome(enum.Enum):
    OPENED = enum.auto()
    # No daemon with the door, or no RDP connection: use the preload.
    UNAVAILABLE = enum.auto()
    # The door refused the channel name: channels.d does not list it.
    NOT_ALLOWED = enum.auto()
    # The client refused the channel or did not answer: RDAccess is not there.
    REFUSED = enum.auto()
    # Anything else (channel already open, connection ending...): retry.
    FAILED = enum.auto()


@dataclass
class OpenResult:
    outcome: Outcome
    sock: socket.socket | None = None
    detail: str = ""


def _connection_number(path: str) -> int:
    tail = path.rsplit("/", 1)[-1]
    return int(tail) if tail.isdigit() else -1


def _classify(error: GLib.Error) -> Outcome:
    remote = Gio.DBusError.get_remote_error(error) or ""
    if remote.startswith(ERROR_PREFIX):
        kind = remote[len(ERROR_PREFIX) :]
        if kind == "ChannelNotAllowed":
            return Outcome.NOT_ALLOWED
        if kind in ("ChannelRefused", "Timeout"):
            return Outcome.REFUSED
        return Outcome.FAILED
    if remote in (
        "org.freedesktop.DBus.Error.ServiceUnknown",
        "org.freedesktop.DBus.Error.NameHasNoOwner",
        "org.freedesktop.DBus.Error.UnknownMethod",
        "org.freedesktop.DBus.Error.UnknownObject",
        "org.freedesktop.DBus.Error.UnknownInterface",
    ):
        return Outcome.UNAVAILABLE
    return Outcome.FAILED


class GrdChannelDoor:
    """Opens channels through the door of the GNOME Remote Desktop daemons.

    ``on_connection_added`` is called when a daemon announces a new RDP
    connection, so that a channel waiting for one can open at once.  ``bus``
    is the session bus unless given.
    """

    def __init__(self, bus: Gio.DBusConnection | None = None) -> None:
        self._bus = bus
        self._bus_failed = False
        self._owners: dict[str, str] = {}
        self._watch_ids: list[int] = []
        self._subscriptions: dict[str, int] = {}
        # Names whose owner (or absence) the watchers have reported: opening
        # waits for all of them, so as not to fall back to the preload while
        # the daemons are still unknown.
        self._reported: set[str] = set()
        self._pending: list[tuple[str, Callable[[OpenResult], None]]] = []
        self._on_connection_added: Callable[[], None] | None = None

    def start(self, on_connection_added: Callable[[], None]) -> None:
        self._on_connection_added = on_connection_added
        if self._watch_ids or self._bus_failed:
            return
        if self._bus is None:
            try:
                self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            except GLib.Error as error:
                LOG.info("no session bus, GNOME Remote Desktop's door unused: %s", error.message)
                self._bus_failed = True
                return
        for name in BUS_NAMES:
            self._watch_ids.append(
                Gio.bus_watch_name_on_connection(
                    self._bus,
                    name,
                    Gio.BusNameWatcherFlags.NONE,
                    self._on_name_appeared,
                    self._on_name_vanished,
                )
            )

    def stop(self) -> None:
        for watch_id in self._watch_ids:
            Gio.bus_unwatch_name(watch_id)
        self._watch_ids.clear()
        if self._bus is not None:
            for subscription in self._subscriptions.values():
                self._bus.signal_unsubscribe(subscription)
        self._subscriptions.clear()
        self._owners.clear()
        self._reported.clear()
        self._pending.clear()
        self._on_connection_added = None

    def _report(self, name: str) -> None:
        self._reported.add(name)
        if len(self._reported) == len(BUS_NAMES):
            pending, self._pending = self._pending, []
            for channel_name, callback in pending:
                self.open(channel_name, callback)

    def _on_name_appeared(self, bus: Gio.DBusConnection, name: str, owner: str) -> None:
        self._owners[name] = owner
        if name not in self._subscriptions:
            # Matched on the unique name of the current owner only.
            self._subscriptions[name] = bus.signal_subscribe(
                owner,
                OBJECT_MANAGER_INTERFACE,
                "InterfacesAdded",
                CONNECTIONS_PATH,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_interfaces_added,
            )
        self._report(name)
        # Its connections may predate the subscription.
        if self._on_connection_added is not None:
            self._on_connection_added()

    def _on_name_vanished(self, bus: Gio.DBusConnection | None, name: str) -> None:
        self._owners.pop(name, None)
        subscription = self._subscriptions.pop(name, 0)
        if subscription and bus is not None:
            bus.signal_unsubscribe(subscription)
        self._report(name)

    def _on_interfaces_added(
        self,
        _bus: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _interface: str,
        _signal: str,
        parameters: GLib.Variant,
    ) -> None:
        _object_path, interfaces = parameters.unpack()
        if CHANNELS_INTERFACE in interfaces and self._on_connection_added is not None:
            self._on_connection_added()

    # Opening

    def open(self, channel_name: str, callback: Callable[[OpenResult], None]) -> None:
        """Open ``channel_name`` on the most recent connection of the first
        daemon that has one; ``callback`` gets the result, always later."""
        if self._watch_ids and len(self._reported) < len(BUS_NAMES):
            self._pending.append((channel_name, callback))
            return
        owners = [self._owners[name] for name in BUS_NAMES if name in self._owners]
        if self._bus is None or not owners:

            def unavailable() -> bool:
                callback(OpenResult(Outcome.UNAVAILABLE))
                return GLib.SOURCE_REMOVE

            GLib.idle_add(unavailable)
            return
        self._list_connections(self._bus, owners, channel_name, callback)

    def _list_connections(
        self,
        bus: Gio.DBusConnection,
        owners: list[str],
        channel_name: str,
        callback: Callable[[OpenResult], None],
    ) -> None:
        if not owners:
            callback(OpenResult(Outcome.UNAVAILABLE, detail="no RDP connection"))
            return
        owner, rest = owners[0], owners[1:]

        def listed(connection: Gio.DBusConnection, result: Gio.AsyncResult) -> None:
            try:
                objects = connection.call_finish(result).unpack()[0]
            except GLib.Error as error:
                LOG.debug("%s: no channel door: %s", owner, error.message)
                self._list_connections(bus, rest, channel_name, callback)
                return
            paths = sorted(
                (path for path, interfaces in objects.items() if CHANNELS_INTERFACE in interfaces),
                key=_connection_number,
            )
            if not paths:
                self._list_connections(bus, rest, channel_name, callback)
                return
            self._open_channel(bus, owner, paths[-1], channel_name, callback)

        bus.call(
            owner,
            CONNECTIONS_PATH,
            OBJECT_MANAGER_INTERFACE,
            "GetManagedObjects",
            None,
            GLib.VariantType("(a{oa{sa{sv}}})"),
            Gio.DBusCallFlags.NO_AUTO_START,
            LIST_TIMEOUT_MS,
            None,
            listed,
        )

    def _open_channel(
        self,
        bus: Gio.DBusConnection,
        owner: str,
        path: str,
        channel_name: str,
        callback: Callable[[OpenResult], None],
    ) -> None:
        def opened(connection: Gio.DBusConnection, result: Gio.AsyncResult) -> None:
            try:
                reply, fd_list = connection.call_with_unix_fd_list_finish(result)
            except GLib.Error as error:
                callback(OpenResult(_classify(error), detail=error.message))
                return
            fds = fd_list.steal_fds() if fd_list is not None else []
            index = reply.unpack()[0]
            sock = None
            for position, fd in enumerate(fds):
                if position == index:
                    sock = socket.socket(fileno=fd)
                else:
                    socket.close(fd)
            if sock is None:
                callback(OpenResult(Outcome.FAILED, detail="no file descriptor in the reply"))
                return
            callback(OpenResult(Outcome.OPENED, sock=sock, detail=path))

        bus.call_with_unix_fd_list(
            owner,
            path,
            CHANNELS_INTERFACE,
            "OpenChannel",
            GLib.Variant("(s)", (channel_name,)),
            GLib.VariantType("(h)"),
            Gio.DBusCallFlags.NO_AUTO_START,
            OPEN_TIMEOUT_MS,
            None,
            None,
            opened,
        )
