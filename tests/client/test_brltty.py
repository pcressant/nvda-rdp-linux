from __future__ import annotations

from types import SimpleNamespace

from nvda_rdp_linux.client.brltty import (
    NAME_EVENT,
    AtSpiFocusTracker,
    BrlApiOutput,
    command_names,
    translate_key,
)
from nvda_rdp_linux.client.router import RdpWindow


class FakeConnection:
    displaySize = (20, 2)
    driverName = b"bm"

    def __init__(self) -> None:
        self.keys: list[int] = []
        self.ignored: list[tuple[object, object]] = []
        self.priorities: list[int] = []
        self.writes: list[bytes] = []
        self.entered = False
        self.left = False
        self.closed = False

    def enterTtyModeWithPath(self) -> None:
        self.entered = True

    def setParameter(self, _parameter, _subparam, _global, value) -> None:
        self.priorities.append(value)

    def writeDots(self, cells: bytes) -> None:
        self.writes.append(cells)

    def readKey(self, wait: bool) -> int:
        assert wait is False
        return self.keys.pop(0) if self.keys else 0

    def ignoreKeys(self, key_type, keys) -> None:
        self.ignored.append((key_type, tuple(keys)))

    def leaveTtyMode(self) -> None:
        self.left = True

    def closeConnection(self) -> None:
        self.closed = True


class FakeApi:
    PARAM_CLIENT_PRIORITY = 1
    KEY_TYPE_CMD = 0x20000000
    KEY_TYPE_SYM = 0
    KEY_CMD_ARG_MASK = 0xFFFF
    KEY_CMD_BLK_SHIFT = 16
    KEY_CMD_FWINLT = 23
    KEY_CMD_ROUTE = 0x10000
    KEY_CMD_PASSDOTS = 0x220000
    DOTC = 0x100
    rangeType_type = "type"

    @staticmethod
    def expandKeyCode(code: int) -> dict[str, int]:
        return {
            "type": code & 0x20000000,
            "command": code & 0x1FFF0000 or code & 0xFFFF,
            "argument": code & 0xFFFF if code & 0x1FFF0000 else 0,
            "flags": 0,
        }

    def __init__(self) -> None:
        self.connection = FakeConnection()

    def Connection(self) -> FakeConnection:
        return self.connection


def test_brlapi_output_is_idle_until_freerdp_is_active() -> None:
    api = FakeApi()
    output = BrlApiOutput(api=api, priority=60)
    cells = list(range(40))
    output.display(cells)
    assert api.connection.priorities == [0]
    assert api.connection.writes == []

    output.set_active(True)
    assert api.connection.priorities == [0, 60]
    assert api.connection.writes == [bytes(cells)]

    output.set_active(False)
    output.display([0] * 40)
    assert api.connection.priorities == [0, 60, 0]
    assert api.connection.writes == [bytes(cells)]

    output.close()
    assert api.connection.priorities[-1] == 0
    assert api.connection.left
    assert api.connection.closed


class FakeRegistry:
    def __init__(self) -> None:
        self.listeners = []

    def registerEventListener(self, callback, event_type) -> None:
        self.listeners.append((callback, event_type))

    def deregisterEventListener(self, callback, event_type) -> None:
        self.listeners.remove((callback, event_type))

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


def event(event_type: str, application_name: str, window_name: str = "", source=None):
    """An AT-SPI window event; pass ``source`` to target an existing window."""
    if source is None:
        application = SimpleNamespace(name=application_name)
        source = SimpleNamespace(name=window_name, getApplication=lambda: application)
    return SimpleNamespace(type=event_type, source=source)


def test_focus_tracker_yields_on_alt_tab() -> None:
    states: list[bool] = []
    registry = FakeRegistry()
    tracker = AtSpiFocusTracker(lambda window: states.append(window is not None), registry=registry)
    tracker.start()

    tracker._on_window_event(event("window:activate", "xfreerdp"))
    tracker._on_window_event(event("window:deactivate", "xfreerdp"))
    tracker._on_window_event(event("window:activate", "org.gnome.Terminal"))
    assert states == [True, False]
    tracker.close()


def test_focus_tracker_recognizes_freerdp_xwayland_frame() -> None:
    states: list[bool] = []
    tracker = AtSpiFocusTracker(
        lambda window: states.append(window is not None), registry=FakeRegistry()
    )
    activate = event("window:activate", "mutter-x11-frames", "FreeRDP: windows-remote")
    tracker._on_window_event(activate)
    tracker._on_window_event(
        event("window:deactivate", "mutter-x11-frames", "FreeRDP: windows-remote", activate.source)
    )
    assert states == [True, False]


def test_focus_tracker_keeps_focus_when_remmina_switches_to_full_screen() -> None:
    """Remmina moves the session to a new window; the old one deactivates late."""
    states: list[bool] = []
    tracker = AtSpiFocusTracker(
        lambda window: states.append(window is not None), registry=FakeRegistry()
    )
    old = event("window:activate", "org.remmina.Remmina", "work")
    tracker._on_window_event(old)
    tracker._on_window_event(event("window:activate", "org.remmina.Remmina", "work"))
    tracker._on_window_event(event("window:deactivate", "org.remmina.Remmina", "work", old.source))
    assert states == [True]

    tracker._on_window_event(event("window:activate", "gnome-shell", "Main stage"))
    assert states == [True, False]


def test_focus_tracker_close_survives_a_vanished_atspi_bus() -> None:
    class VanishedRegistry(FakeRegistry):
        def deregisterEventListener(self, callback, event_type) -> None:
            raise RuntimeError("Did not receive a reply")

        def stop(self) -> None:
            raise RuntimeError("Did not receive a reply")

    states: list[bool] = []
    tracker = AtSpiFocusTracker(
        lambda window: states.append(window is not None), registry=VanishedRegistry()
    )
    tracker._on_window_event(event("window:activate", "remmina"))
    tracker.close()
    assert states == [True, False]


def test_focus_tracker_ignores_delayed_deactivation_of_previous_window() -> None:
    states: list[bool] = []
    tracker = AtSpiFocusTracker(
        lambda window: states.append(window is not None), registry=FakeRegistry()
    )

    tracker._on_window_event(
        event("window:activate", "mutter-x11-frames", "FreeRDP: windows-remote")
    )
    tracker._on_window_event(event("window:deactivate", "org.gnome.Terminal"))
    assert states == [True]

    tracker._on_window_event(event("window:activate", "org.gnome.Terminal"))
    assert states == [True, False]


def test_focus_tracker_follows_the_title_of_the_focused_window() -> None:
    """Remmina names its window after the connection of the selected tab."""
    windows: list[RdpWindow | None] = []
    tracker = AtSpiFocusTracker(windows.append, registry=FakeRegistry())
    activate = event("window:activate", "org.remmina.Remmina", "work")
    activate.source.get_process_id = lambda: 42
    tracker._on_window_event(activate)
    activate.source.name = "home"
    tracker._on_name_event(event(NAME_EVENT, "org.remmina.Remmina", "home", activate.source))
    other = event(NAME_EVENT, "org.gnome.Terminal", "remmina notes")
    tracker._on_name_event(other)
    assert windows == [RdpWindow(42, "work"), RdpWindow(42, "home")]

    tracker._on_window_event(event("window:activate", "org.gnome.Terminal"))
    tracker._on_name_event(event(NAME_EVENT, "org.remmina.Remmina", "work", activate.source))
    assert windows[2:] == [None]


def test_command_names_skip_masks() -> None:
    names = command_names(FakeApi)
    assert names[23] == "fwinlt"
    assert names[0x10000] == "route"
    assert "arg_mask" not in names.values()


def test_translate_key_matches_nvda_brltty_gestures() -> None:
    api = FakeApi
    names = command_names(api)
    route = translate_key(api.expandKeyCode(0x20000000 | 0x10000 | 7), api, names, "bm")
    assert (route.source, route.id, route.routing_index, route.model) == (
        "brltty",
        "route",
        7,
        "bm",
    )
    scroll = translate_key(api.expandKeyCode(0x20000000 | 23), api, names, "bm")
    assert (scroll.id, scroll.routing_index, scroll.is_braille_input) == ("fwinlt", None, False)
    dots = translate_key(api.expandKeyCode(0x20000000 | 0x220000 | 0x105), api, names, "bm")
    assert (dots.id, dots.dots, dots.space, dots.is_braille_input) == ("passdots", 5, True, True)
    assert translate_key(api.expandKeyCode(0x41), api, names, "bm") is None


def test_keys_are_forwarded_only_while_active() -> None:
    api = FakeApi()
    output = BrlApiOutput(api=api)
    assert output.model == "bm"
    gestures = []
    output.start_input(gestures.append)
    output.close()
    assert api.connection.ignored == [("type", (0,))]

    output = BrlApiOutput(api=api)
    output._on_gesture = gestures.append
    names = command_names(api)
    api.connection.keys = [0x20000000 | 23]
    output.poll_keys(names)
    assert gestures == []
    output.set_active(True)
    api.connection.keys = [0x20000000 | 23, 0x20000000 | 0x10000 | 3]
    output.poll_keys(names)
    assert [(g.id, g.routing_index) for g in gestures] == [("fwinlt", None), ("route", 3)]


def test_focus_tracker_recognizes_remmina_by_default() -> None:
    states: list[bool] = []
    tracker = AtSpiFocusTracker(
        lambda window: states.append(window is not None), registry=FakeRegistry()
    )
    tracker._on_window_event(event("window:activate", "remmina", "windows-remote"))
    tracker._on_window_event(event("window:activate", "org.gnome.Terminal"))
    assert states == [True, False]


class FakeDisplayOutput:
    def __init__(self, cells: int = 40, rows: int = 1) -> None:
        import threading

        self.num_cells = cells
        self.num_rows = rows
        self.failed = threading.Event()
        self.displays: list[list[int]] = []
        self.active: list[bool] = []
        self.inputs = 0
        self.closed = False
        self.fail_display = False

    def display(self, cells: list[int]) -> None:
        if self.fail_display:
            raise RuntimeError("BrlAPI gone")
        self.displays.append(cells)

    def set_active(self, active: bool) -> None:
        self.active.append(active)

    def start_input(self, _on_gesture) -> None:
        self.inputs += 1

    def close(self) -> None:
        self.closed = True


def test_reconnecting_display_falls_back_until_brlapi_answers() -> None:
    from nvda_rdp_linux.client.brltty import ReconnectingBrailleDisplay

    attempts: list[FakeDisplayOutput] = []

    def connect() -> FakeDisplayOutput:
        if not attempts:
            attempts.append(None)  # first attempt fails, like a polkit refusal
            raise RuntimeError("Authentication failed")
        output = FakeDisplayOutput(cells=80)
        attempts.append(output)
        return output

    changes: list[int] = []
    display = ReconnectingBrailleDisplay(fallback_cells=40, retry_interval=0.01, connect=connect)
    display.on_dimensions_changed = lambda: changes.append(display.num_cells)
    display.enable_input(lambda _gesture: None)
    display.set_active(True)
    assert (display.connected, display.num_cells) == (False, 40)
    display.display([0] * 40)  # only logged

    display.start()
    for _ in range(200):
        if display.connected:
            break
        import time

        time.sleep(0.01)
    output = attempts[-1]
    assert display.connected and display.num_cells == 80
    assert changes == [80]
    assert output.inputs == 1 and output.active == [True]

    output.fail_display = True
    display.display([1] * 80)
    assert output.failed.is_set()
    for _ in range(200):
        if output.closed:
            break
        time.sleep(0.01)
    assert output.closed
    display.close()


def wait_until(condition) -> None:
    import time

    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


class SizedConnection(FakeConnection):
    """A BrlAPI connection whose display can appear, or whose BRLTTY can stop."""

    def __init__(self) -> None:
        super().__init__()
        self.size: tuple[int, int] | None = (0, 0)
        self.reads = 0

    @property
    def displaySize(self) -> tuple[int, int]:
        self.reads += 1
        if self.size is None:
            raise OSError("BRLTTY stopped")
        return self.size


class CountingApi(FakeApi):
    def __init__(self) -> None:
        super().__init__()
        self.connections: list[SizedConnection] = []

    def Connection(self) -> SizedConnection:
        self.connections.append(SizedConnection())
        return self.connections[-1]


def waiting_display(api: CountingApi):
    from nvda_rdp_linux.client.brltty import ReconnectingBrailleDisplay

    display = ReconnectingBrailleDisplay(
        fallback_cells=40, retry_interval=0.01, connect=lambda: BrlApiOutput(api=api)
    )
    display.start()
    wait_until(lambda: api.connections and api.connections[0].reads >= 5)
    return display


def test_missing_display_is_awaited_on_a_single_connection() -> None:
    api = CountingApi()
    display = waiting_display(api)
    try:
        assert len(api.connections) == 1
        assert (display.connected, display.num_cells) == (False, 40)

        api.connections[0].size = (80, 1)
        wait_until(lambda: display.connected)
        assert display.num_cells == 80
        assert len(api.connections) == 1 and not api.connections[0].closed
    finally:
        display.close()
    assert api.connections[0].closed


def test_brltty_stopping_while_a_display_is_awaited_reconnects() -> None:
    api = CountingApi()
    display = waiting_display(api)
    try:
        api.connections[0].size = None
        wait_until(lambda: len(api.connections) == 2)
        assert api.connections[0].closed
    finally:
        display.close()


def test_close_while_a_display_is_awaited_closes_the_connection() -> None:
    api = CountingApi()
    display = waiting_display(api)
    display.close()
    assert len(api.connections) == 1 and api.connections[0].closed
