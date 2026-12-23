from __future__ import annotations

import pytest

from nvda_rdp_linux.client.braille import BrailleProtocolSession
from nvda_rdp_linux.client.router import BrailleRouter, RdpWindow, SessionRouter, SpeechRouter

REMMINA = 7
WORK = RdpWindow(REMMINA, "work")
HOME = RdpWindow(REMMINA, "home")
CONNECTIONS = RdpWindow(REMMINA, "Visionneur de bureaux distants Remmina")


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeSpeech:
    def __init__(self, name: str, log: list[object]) -> None:
        self.name = name
        self.muted = False
        self._log = log

    def set_muted(self, muted: bool) -> None:
        if muted != self.muted:
            self.muted = muted
            self._log.append((self.name, "muted" if muted else "unmuted"))


@pytest.fixture
def log() -> list[object]:
    return []


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def router(log: list[object], clock: Clock) -> SpeechRouter:
    return SpeechRouter(on_active=log.append, clock=clock)


def two_sessions(router: SpeechRouter, log: list[object]) -> tuple[FakeSpeech, FakeSpeech]:
    """``work`` then ``home``, each connected while its tab was selected."""
    work, home = FakeSpeech("work", log), FakeSpeech("home", log)
    for window, session in ((WORK, work), (HOME, home)):
        router.focus(CONNECTIONS)
        router.focus(window)
        router.add(session, REMMINA)
    log.clear()
    return work, home


def test_the_selected_tab_speaks(router: SpeechRouter, log: list[object]) -> None:
    work, home = two_sessions(router, log)
    assert (work.muted, home.muted) == (True, False)
    router.focus(WORK)
    # The other one is silenced first, then Orca, before this one may speak.
    assert log == [("home", "muted"), True, ("work", "unmuted")]
    router.focus(None)
    assert (work.muted, home.muted) == (True, True)
    router.focus(HOME)
    assert (work.muted, home.muted) == (True, False)


def test_connection_list_belongs_to_no_session(router: SpeechRouter, log: list[object]) -> None:
    work, home = two_sessions(router, log)
    router.focus(CONNECTIONS)
    router.reacted(work)
    assert (work.muted, home.muted) == (True, True)
    assert log[-1] is False


def test_a_lone_session_is_used_in_every_rdp_window(
    router: SpeechRouter, log: list[object]
) -> None:
    work, home = two_sessions(router, log)
    router.remove(work)
    router.focus(CONNECTIONS)
    assert not home.muted
    router.focus(None)
    assert home.muted


def test_unknown_focus_leaves_one_session_on(router: SpeechRouter, log: list[object]) -> None:
    first, second = FakeSpeech("first", log), FakeSpeech("second", log)
    router.add(first)
    assert not first.muted
    router.add(second)
    assert (first.muted, second.muted) == (True, False)
    router.remove(second)
    assert not first.muted


def test_keep_on_blur_keeps_the_last_session(log: list[object], clock: Clock) -> None:
    router = SpeechRouter(keep_on_blur=True, clock=clock)
    work, home = two_sessions(router, log)
    router.focus(WORK)
    router.focus(None)
    assert (work.muted, home.muted) == (False, True)


def test_session_that_connects_in_the_background_waits_for_its_window(
    router: SpeechRouter, log: list[object]
) -> None:
    home = FakeSpeech("home", log)
    router.focus(HOME)
    router.add(home, REMMINA)
    router.focus(WORK)
    router.focus(None)
    work = FakeSpeech("work", log)
    router.add(work, REMMINA)
    assert work.muted
    router.focus(HOME)
    assert (work.muted, home.muted) == (True, False)
    router.focus(WORK)
    assert (work.muted, home.muted) == (False, True)


def test_two_connecting_windows_are_told_apart_by_the_reaction(
    router: SpeechRouter, log: list[object]
) -> None:
    router.focus(WORK)
    router.focus(HOME)
    work, home = FakeSpeech("work", log), FakeSpeech("home", log)
    router.add(work, REMMINA)
    router.add(home, REMMINA)
    # Either may be the one of the window "home": wait for one to react.
    assert (work.muted, home.muted) == (True, True)
    router.reacted(home)
    assert (work.muted, home.muted) == (True, False)
    router.focus(WORK)
    assert (work.muted, home.muted) == (False, True)


def test_old_window_without_session_leaves_no_doubt(
    router: SpeechRouter, log: list[object], clock: Clock
) -> None:
    ssh = RdpWindow(REMMINA, "ssh server")
    router.focus(ssh)
    clock.now += 1
    router.focus(HOME)
    clock.now += 61
    home = FakeSpeech("home", log)
    router.add(home, REMMINA)
    router.focus(ssh)
    router.add(FakeSpeech("other", log), REMMINA)
    router.focus(HOME)
    assert router.current is home


def test_wrong_attachment_is_corrected_by_a_key_press(
    router: SpeechRouter, log: list[object]
) -> None:
    work, home = two_sessions(router, log)
    renamed = RdpWindow(REMMINA, "renamed")
    router.focus(renamed)
    router.reacted(home, to_user=False)
    assert home.muted
    router.reacted(home)
    assert (work.muted, home.muted) == (True, False)


def test_process_id_separates_two_clients(router: SpeechRouter, log: list[object]) -> None:
    first, second = FakeSpeech("first", log), FakeSpeech("second", log)
    router.focus(None)
    router.add(first, 1)
    router.add(second, 2)
    router.focus(RdpWindow(2, "FreeRDP: b"))
    assert (first.muted, second.muted) == (True, False)
    router.focus(RdpWindow(1, "FreeRDP: a"))
    assert (first.muted, second.muted) == (False, True)


class FakeDisplay:
    num_cells = 2
    num_rows = 1

    def __init__(self) -> None:
        self.calls: list[object] = []

    def display(self, cells: list[int]) -> None:
        self.calls.append(cells)

    def set_active(self, active: bool) -> None:
        self.calls.append(active)


def braille_session(router: BrailleRouter) -> BrailleProtocolSession:
    output = router.output()
    assert output is not None
    session = BrailleProtocolSession(output=output)
    router.bind(output, session)
    router.add(session, REMMINA)
    return session


def show(session: BrailleProtocolSession, cells: list[int]) -> None:
    session._handle_channel_message("display", {"type": "display", "cells": cells})


def test_each_tab_shows_its_own_cells(clock: Clock) -> None:
    display = FakeDisplay()
    router = BrailleRouter(display, clock=clock)
    router.focus(WORK)
    work = braille_session(router)
    show(work, [1, 1])
    router.focus(HOME)
    home = braille_session(router)
    # Nothing of "work" is left while "home" has shown nothing.
    assert display.calls == [True, [1, 1], [0, 0]]
    del display.calls[:]
    show(home, [2, 2])
    show(work, [3, 3])
    assert display.calls == [[2, 2]]
    router.focus(WORK)
    router.focus(None)
    assert display.calls == [[2, 2], [3, 3], False]
    assert router.current is work


def test_blinking_cursor_is_not_a_reaction(clock: Clock) -> None:
    display = FakeDisplay()
    router = BrailleRouter(display, clock=clock)
    router.focus(WORK)
    router.focus(HOME)
    work, home = braille_session(router), braille_session(router)
    show(work, [1, 1])
    router.focus(None)
    show(work, [1, 9])
    router.focus(HOME)
    del display.calls[:]
    for cells in ([1, 1], [1, 9], [1, 1]):
        show(work, cells)
    show(home, [2, 2])
    assert display.calls == []
    show(home, [2, 3])
    assert display.calls == [[2, 3], True]
    assert router.current is home


class FakeCapsLock:
    def __init__(self) -> None:
        self.states: list[bool | None] = []

    def set_remote_state(self, state: bool | None) -> None:
        self.states.append(state)


def test_caps_lock_follows_the_current_session(clock: Clock) -> None:
    caps_lock = FakeCapsLock()
    router: SessionRouter = SessionRouter(caps_lock=caps_lock, clock=clock)
    work, home = object(), object()
    for window, session in ((WORK, work), (HOME, home)):
        router.focus(CONNECTIONS)
        router.focus(window)
        router.add(session, REMMINA)
    del caps_lock.states[:]
    router.caps_lock_toggled(work, True)
    router.caps_lock_toggled(home, False)
    assert caps_lock.states == [False]
    router.focus(WORK)
    assert caps_lock.states == [False, True]
