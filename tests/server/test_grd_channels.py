"""The channel through GNOME Remote Desktop's door, and the fall back to the preload.

A fake GNOME Remote Desktop daemon, on a private bus, implements the door's
interface as gnome-remote-desktop!475 describes it.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from gi.repository import Gio, GLib

from nvda_rdp_linux.common.framing import FrameDecoder, encode_frame
from nvda_rdp_linux.common.rdaccess import CONNECTION_XON, legacy_protocol_version_frame
from nvda_rdp_linux.server import channel as channel_module
from nvda_rdp_linux.server.channel import SOCKET_DIRECTORY, Channel
from nvda_rdp_linux.server.grd_channels import (
    CHANNELS_INTERFACE,
    CONNECTIONS_PATH,
    GrdChannelDoor,
    OpenResult,
    Outcome,
)

pytestmark = pytest.mark.skipif(shutil.which("dbus-daemon") is None, reason="no dbus-daemon")

HANDOVER = "org.gnome.RemoteDesktop.Handover"
USER = "org.gnome.RemoteDesktop.User"
ERROR = "org.gnome.RemoteDesktop.Error."

BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:dir={directory}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""

INTROSPECTION = Gio.DBusNodeInfo.new_for_xml(
    """<node>
  <interface name="org.freedesktop.DBus.ObjectManager">
    <method name="GetManagedObjects">
      <arg name="objects" direction="out" type="a{oa{sa{sv}}}"/>
    </method>
    <signal name="InterfacesAdded">
      <arg name="object" type="o"/>
      <arg name="interfaces" type="a{sa{sv}}"/>
    </signal>
  </interface>
  <interface name="org.gnome.RemoteDesktop.Rdp.Channels">
    <method name="OpenChannel">
      <arg name="name" direction="in" type="s"/>
      <arg name="fd" direction="out" type="h"/>
    </method>
  </interface>
</node>"""
)


def wait_for(condition: Callable[[], Any], timeout: float = 5.0) -> Any:
    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not (value := condition()):
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        context.iteration(False)
        time.sleep(0.001)
    return value


def connect(address: str) -> Gio.DBusConnection:
    return Gio.DBusConnection.new_for_address_sync(
        address,
        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
        | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
        None,
        None,
    )


@pytest.fixture
def bus_address() -> Iterator[str]:
    with tempfile.TemporaryDirectory(prefix="nvda-rdp-") as directory:
        config = Path(directory) / "bus.conf"
        config.write_text(BUS_CONFIG.format(directory=directory))
        daemon = subprocess.Popen(
            ["dbus-daemon", f"--config-file={config}", "--nofork", "--print-address=1"],
            stdout=subprocess.PIPE,
        )
        assert daemon.stdout is not None
        address = daemon.stdout.readline().decode().strip()
        try:
            yield address
        finally:
            daemon.terminate()
            daemon.wait()


class FakeDaemon:
    """A GNOME Remote Desktop daemon with the door, owning ``name``.

    ``answer`` is what OpenChannel does: "open" hands over a socket, any other
    value is the name of the error returned.  ``door`` False registers
    nothing: a daemon without the door.
    """

    def __init__(self, address: str, name: str = HANDOVER, door: bool = True) -> None:
        self.bus = connect(address)
        self.answer = "open"
        self.connections: list[str] = []
        self.opened: list[tuple[str, str]] = []
        self.peers: list[socket.socket] = []
        self._registrations: list[int] = []
        self._door = door
        if door:
            self._registrations.append(
                self.bus.register_object(
                    CONNECTIONS_PATH, INTROSPECTION.interfaces[0], self._on_call, None, None
                )
            )
        owned: list[bool] = []
        Gio.bus_own_name_on_connection(
            self.bus,
            name,
            Gio.BusNameOwnerFlags.NONE,
            lambda *_: owned.append(True),
            None,
        )
        wait_for(lambda: owned)

    def add_connection(self, number: int, announce: bool = True) -> str:
        path = f"{CONNECTIONS_PATH}/{number}"
        self._registrations.append(
            self.bus.register_object(path, INTROSPECTION.interfaces[1], self._on_call, None, None)
        )
        self.connections.append(path)
        if announce:
            self.bus.emit_signal(
                None,
                CONNECTIONS_PATH,
                "org.freedesktop.DBus.ObjectManager",
                "InterfacesAdded",
                GLib.Variant("(oa{sa{sv}})", (path, {CHANNELS_INTERFACE: {}})),
            )
        return path

    def _on_call(
        self,
        _bus: Gio.DBusConnection,
        _sender: str,
        path: str,
        _interface: str,
        method: str,
        parameters: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method == "GetManagedObjects":
            objects = {path: {CHANNELS_INTERFACE: {}} for path in self.connections}
            invocation.return_value(GLib.Variant("(a{oa{sa{sv}}})", (objects,)))
            return
        (name,) = parameters.unpack()
        self.opened.append((path, name))
        if self.answer != "open":
            invocation.return_dbus_error(ERROR + self.answer, f"Channel {name}: refused")
            return
        ours, theirs = socket.socketpair()
        self.peers.append(ours)
        fd_list = Gio.UnixFDList()
        index = fd_list.append(theirs.fileno())
        theirs.close()
        invocation.return_value_with_unix_fd_list(GLib.Variant("(h)", (index,)), fd_list)

    def close(self) -> None:
        for registration in self._registrations:
            self.bus.unregister_object(registration)
        for peer in self.peers:
            peer.close()
        self.bus.close_sync(None)


@pytest.fixture
def daemon(bus_address: str) -> Iterator[FakeDaemon]:
    value = FakeDaemon(bus_address)
    yield value
    value.close()


@pytest.fixture
def door(bus_address: str) -> Iterator[GrdChannelDoor]:
    value = GrdChannelDoor(connect(bus_address))
    yield value
    value.stop()


def open_channel(door: GrdChannelDoor, name: str = "NVDA-SPEECH") -> OpenResult:
    results: list[OpenResult] = []
    door.open(name, results.append)
    return wait_for(lambda: results and results[0])


def started(door: GrdChannelDoor, owners: int = 1) -> GrdChannelDoor:
    door.start(lambda: None)
    wait_for(lambda: len(door._owners) == owners)
    return door


# The door alone


def test_without_daemon_the_door_is_unavailable(door: GrdChannelDoor) -> None:
    door.start(lambda: None)
    assert open_channel(door).outcome is Outcome.UNAVAILABLE


def test_a_daemon_without_the_door_is_unavailable(bus_address: str, door) -> None:
    daemon = FakeDaemon(bus_address, door=False)
    try:
        assert open_channel(started(door)).outcome is Outcome.UNAVAILABLE
    finally:
        daemon.close()


def test_a_daemon_without_connection_is_unavailable(daemon: FakeDaemon, door) -> None:
    assert open_channel(started(door)).outcome is Outcome.UNAVAILABLE
    assert daemon.opened == []


def test_the_channel_is_opened_on_the_latest_connection(daemon: FakeDaemon, door) -> None:
    for number in (2, 10, 9):
        daemon.add_connection(number, announce=False)
    result = open_channel(started(door), "NVDA-BRAILLE")
    assert result.outcome is Outcome.OPENED
    assert daemon.opened == [(f"{CONNECTIONS_PATH}/10", "NVDA-BRAILLE")]
    assert result.sock is not None
    result.sock.sendall(b"ping")
    assert daemon.peers[0].recv(4) == b"ping"
    result.sock.close()


def test_the_handover_daemon_comes_first(bus_address: str, door) -> None:
    user = FakeDaemon(bus_address, USER)
    handover = FakeDaemon(bus_address, HANDOVER)
    try:
        user.add_connection(1, announce=False)
        handover.add_connection(1, announce=False)
        result = open_channel(started(door, owners=2))
        assert result.outcome is Outcome.OPENED
        assert (len(handover.opened), len(user.opened)) == (1, 0)
        assert result.sock is not None
        result.sock.close()
    finally:
        user.close()
        handover.close()


@pytest.mark.parametrize(
    ("answer", "outcome"),
    [
        ("ChannelNotAllowed", Outcome.NOT_ALLOWED),
        ("ChannelRefused", Outcome.REFUSED),
        ("Timeout", Outcome.REFUSED),
        ("ChannelBusy", Outcome.FAILED),
        ("ConnectionClosed", Outcome.FAILED),
    ],
)
def test_errors(daemon: FakeDaemon, door, answer: str, outcome: Outcome) -> None:
    daemon.add_connection(1, announce=False)
    daemon.answer = answer
    result = open_channel(started(door))
    assert result.outcome is outcome
    assert result.sock is None


def test_a_new_connection_is_announced(daemon: FakeDaemon, door: GrdChannelDoor) -> None:
    announced: list[bool] = []
    door.start(lambda: announced.append(True))
    wait_for(lambda: door._owners)
    daemon.add_connection(1)
    wait_for(lambda: announced)


# The channel


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="nvda-rdp-") as directory:
        monkeypatch.setenv("XDG_RUNTIME_DIR", directory)
        sockets = Path(directory) / SOCKET_DIRECTORY
        sockets.mkdir()
        yield sockets


def preload_listener(runtime: Path) -> socket.socket:
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(runtime / "nvda-speech.sock"))
    listener.listen(1)
    listener.settimeout(5)
    return listener


def make_channel(door: GrdChannelDoor) -> Channel:
    return Channel("NVDA-SPEECH", b"S", "nvda-speech.sock", lambda _message: None, door=door)


def receive_frame(peer: socket.socket) -> bytes:
    decoder = FrameDecoder()
    peer.settimeout(5)
    while True:
        frames = decoder.feed(peer.recv(65536))
        if frames:
            return frames[0]


def test_the_channel_speaks_through_the_door(daemon: FakeDaemon, door, runtime: Path) -> None:
    daemon.add_connection(1, announce=False)
    listener = preload_listener(runtime)
    channel = make_channel(door)
    try:
        channel.start()
        wait_for(lambda: channel._sock is not None)
        peer = daemon.peers[0]
        peer.sendall(encode_frame(CONNECTION_XON))
        assert wait_for(lambda: channel._got_xon)
        assert receive_frame(peer) == legacy_protocol_version_frame(b"S")
        # The preload's socket was left alone.
        listener.setblocking(False)
        with pytest.raises(BlockingIOError):
            listener.accept()
    finally:
        channel.stop()
        listener.close()


def test_without_the_door_the_channel_uses_the_preload(door, runtime: Path) -> None:
    listener = preload_listener(runtime)
    channel = make_channel(door)
    try:
        channel.start()
        wait_for(lambda: channel._sock is not None)
        peer, _ = listener.accept()
        peer.close()
    finally:
        channel.stop()
        listener.close()


def test_a_channel_not_allowed_falls_back_to_the_preload(
    daemon: FakeDaemon, door, runtime: Path, caplog: pytest.LogCaptureFixture
) -> None:
    daemon.add_connection(1, announce=False)
    daemon.answer = "ChannelNotAllowed"
    listener = preload_listener(runtime)
    channel = make_channel(door)
    try:
        channel.start()
        wait_for(lambda: channel._sock is not None)
        peer, _ = listener.accept()
        peer.close()
        assert "channels.d" in caplog.text
    finally:
        channel.stop()
        listener.close()


def test_a_refusing_client_is_asked_again_later(
    daemon: FakeDaemon, door, runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    daemon.add_connection(1, announce=False)
    daemon.answer = "ChannelRefused"
    channel = make_channel(door)
    delays: list[int] = []
    monkeypatch.setattr(channel, "_schedule_retry", delays.append)
    channel.start()
    wait_for(lambda: delays)
    assert delays == [channel_module.RETRY_SECONDS_NO_CLIENT]
    assert channel._sock is None
    channel.stop()


def test_a_new_connection_opens_the_channel_at_once(
    daemon: FakeDaemon, door, runtime: Path
) -> None:
    channel = make_channel(door)
    try:
        channel.start()
        # No connection, no preload: a retry is pending.
        wait_for(lambda: channel._retry_id)
        daemon.add_connection(1)
        wait_for(lambda: channel._sock is not None)
        assert channel._retry_id == 0
    finally:
        channel.stop()


def test_a_channel_opened_after_stop_is_closed(daemon: FakeDaemon, door, runtime: Path) -> None:
    daemon.add_connection(1, announce=False)
    channel = make_channel(door)
    channel.start()
    # The daemon answered; its reply arrives after the channel stopped.
    wait_for(lambda: daemon.peers)
    assert channel._opening
    channel.stop()
    peer = daemon.peers[0]
    peer.setblocking(False)

    def closed() -> bool:
        try:
            return peer.recv(1) == b""
        except BlockingIOError:
            return False

    wait_for(closed)
    assert channel._sock is None
