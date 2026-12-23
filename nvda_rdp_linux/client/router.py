"""Choose which of several RDP sessions speaks and shows its braille.

Every RDP session opens its own connection per channel, and only the session
in the focused window may use the local voice and braille display.  Nothing in
a connection names its session, so each session is attached to a window: the
process id and the title of the focused RDP window.  Remmina runs all its
sessions in one process, but gives its window the name of the connection shown,
and changes it with the tab.

A session is attached:

* to the focused window, when it connects there and that window has none;
* otherwise when a window without session gets the focus, if there is no doubt
  about which session and window go together;
* in doubt, when it is the first to react (speech cancelled by a key press, new
  braille) while such a window has the focus.

A session that is alone does not need any of this: it is used whenever an RDP
window has the focus.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from .braille import BrailleOutput, BrailleProtocolSession
from .capslock import CapsLockSync
from .protocol import ProtocolSession
from .session import RdAccessSession

LOG = logging.getLogger(__name__)

# How long a window seen without a session may still be waiting for one.
CONNECTING_SECONDS = 60.0


@dataclass(frozen=True)
class RdpWindow:
    """The focused window of an RDP client."""

    pid: int | None
    title: str

    @property
    def may_hold_session(self) -> bool:
        """False for Remmina's list of connections, whose title names Remmina."""
        return bool(self.title) and "remmina" not in self.title.casefold()


class _Entry[T: RdAccessSession]:
    def __init__(self, session: T, pid: int | None) -> None:
        self.session = session
        self.pid = pid
        self.window: RdpWindow | None = None
        self.caps_lock: bool | None = None


class SessionRouter[T: RdAccessSession]:
    """The live sessions of one channel, and the one the user is working in.

    Called from the connection threads and the focus thread; ``_apply`` runs
    with the lock held whenever the sessions, the focus or the current session
    may have changed.
    """

    KIND = ""

    def __init__(
        self,
        *,
        caps_lock: CapsLockSync | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.RLock()
        self._caps_lock = caps_lock
        self._clock = clock
        self._entries: list[_Entry[T]] = []
        self._window: RdpWindow | None = None
        self._focus_known = False
        # Windows focused while they had no session, and when.
        self._without_session: dict[RdpWindow, float] = {}
        self.current: T | None = None
        """The session in use, or the last one used while no RDP window has the focus."""
        self.active = False
        """Whether ``current`` has the focus."""

    @property
    def sessions(self) -> list[T]:
        with self._lock:
            return [entry.session for entry in self._entries]

    def add(self, session: T, pid: int | None = None) -> None:
        with self._lock:
            entry = _Entry(session, pid)
            self._entries.append(entry)
            self._attach_without_doubt()
            self._update()

    def remove(self, session: T) -> None:
        with self._lock:
            self._entries = [entry for entry in self._entries if entry.session is not session]
            if self.current is session:
                self.current = None
            self._update()

    def focus(self, window: RdpWindow | None) -> None:
        with self._lock:
            # The window left was maybe still connecting until now.
            self._note_window()
            self._window = window
            self._focus_known = True
            self._note_window()
            self._attach_without_doubt()
            self._update()

    def reacted(self, session: T, *, to_user: bool = True) -> None:
        """``session`` did something; ``to_user``: something a key press causes."""
        with self._lock:
            if len(self._entries) < 2 or not self._window_lacks_session():
                return
            waiting = self._candidates(waiting=True)
            candidates = waiting or (self._candidates(waiting=False) if to_user else [])
            for entry in candidates:
                if entry.session is session:
                    self._attach(entry)
                    self._update()
                    return

    def caps_lock_toggled(self, session: T, state: bool) -> None:
        """Only the current session's Caps Lock is copied to the local one."""
        with self._lock:
            for entry in self._entries:
                if entry.session is session:
                    entry.caps_lock = state
            if session is self.current and self._caps_lock is not None:
                self._caps_lock.set_remote_state(state)

    # Attachment

    def _window_lacks_session(self) -> bool:
        window = self._window
        return (
            window is not None
            and window.may_hold_session
            and all(entry.window != window for entry in self._entries)
        )

    def _note_window(self) -> None:
        if self._window is not None and self._window_lacks_session():
            self._without_session[self._window] = self._clock()

    def _candidates(self, *, waiting: bool) -> list[_Entry[T]]:
        """Sessions that may be the focused window's; ``waiting``: attached to none.

        Under Wayland, the frame of an X11 window belongs to another process
        (mutter-x11-frames): an unknown process id does not exclude anything.
        """
        assert self._window is not None
        pid = self._window.pid
        same_process = [entry for entry in self._entries if pid is not None and entry.pid == pid]
        entries = same_process or self._entries
        return [entry for entry in entries if not waiting or entry.window is None]

    def _attach_without_doubt(self) -> None:
        if not self._window_lacks_session():
            return
        waiting = self._candidates(waiting=True)
        since = self._clock() - CONNECTING_SECONDS
        self._without_session = {
            window: seen for window, seen in self._without_session.items() if seen >= since
        }
        others = [
            window
            for window in self._without_session
            if window != self._window and window.pid == self._window_pid
        ]
        if len(waiting) == 1 and not others:
            self._attach(waiting[0])

    @property
    def _window_pid(self) -> int | None:
        return self._window.pid if self._window is not None else None

    def _attach(self, entry: _Entry[T]) -> None:
        assert self._window is not None
        LOG.info("%s session attached to window %r", self.KIND, self._window.title)
        entry.window = self._window
        self._without_session.pop(self._window, None)

    # Selection

    def _update(self) -> None:
        previous = self.current
        self.current, self.active = self._select()
        if self._caps_lock is not None and previous is not None and self.current is not previous:
            for entry in self._entries:
                if entry.session is self.current:
                    self._caps_lock.set_remote_state(entry.caps_lock)
        self._apply(previous)

    def _select(self) -> tuple[T | None, bool]:
        focused = self._window is not None
        if len(self._entries) < 2:
            return (self._entries[0].session if self._entries else None), focused
        if focused:
            for entry in self._entries:
                if entry.window == self._window:
                    return entry.session, True
            return None, False
        if self._focus_known and self.current is not None:
            return self.current, False
        return self._entries[-1].session, False

    def _apply(self, previous: T | None) -> None:
        """Give the voice or the display to ``current``."""


class SpeechRouter(SessionRouter[ProtocolSession]):
    """Mute every speech session but the current one.

    The current one is muted too while the RDP client is in the background,
    unless ``keep_on_blur``.  Unknown focus (no AT-SPI event yet, or no AT-SPI)
    leaves the last connected session on.
    """

    KIND = "speech"

    def __init__(
        self,
        *,
        keep_on_blur: bool = False,
        on_active: Callable[[bool], None] = lambda _active: None,
        caps_lock: CapsLockSync | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(caps_lock=caps_lock, clock=clock)
        self._keep_on_blur = keep_on_blur
        self._on_active = on_active
        self._announced = False

    def _apply(self, previous: ProtocolSession | None) -> None:
        audible = self.active or not self._focus_known or self._keep_on_blur
        for session in self.sessions:
            if session is not self.current or not audible:
                session.set_muted(True)
        self._announce(previous)
        if self.current is not None and audible:
            self.current.set_muted(False)

    def _announce(self, previous: ProtocolSession | None) -> None:
        """Tell ``on_active`` about the focus, before the remote speech is unmuted.

        Told again when the focus goes from one session to another: the local
        screen reader has just announced the other tab.
        """
        switched = previous is not None and previous is not self.current
        if self.active != self._announced or (self.active and switched):
            self._announced = self.active
            self._on_active(self.active)


class SessionCells:
    """The braille output of one session: its cells are shown while it is current."""

    def __init__(self, router: BrailleRouter, display: BrailleOutput) -> None:
        self._router = router
        self._display = display
        self.session: BrailleProtocolSession | None = None
        self.cells: list[int] | None = None
        # The content before ``cells``: a blinking cursor alternates two of them.
        self._previous: list[int] | None = None

    @property
    def num_cells(self) -> int:
        return self._display.num_cells

    @property
    def num_rows(self) -> int:
        return self._display.num_rows

    def display(self, cells: list[int]) -> None:
        self._router.show(self, cells)

    def store(self, cells: list[int]) -> bool:
        """Keep ``cells``; whether they are new, and not the first ones."""
        is_new = self.cells is not None and cells not in (self.cells, self._previous)
        if cells != self.cells:
            self._previous, self.cells = self.cells, cells
        return is_new


class FocusedDisplay(BrailleOutput, Protocol):
    """A display that yields to the local screen reader when it is not active."""

    def set_active(self, active: bool) -> None: ...


class BrailleRouter(SessionRouter[BrailleProtocolSession]):
    """Show the cells of the current session on the display."""

    KIND = "braille"

    def __init__(
        self,
        display: FocusedDisplay | None = None,
        *,
        caps_lock: CapsLockSync | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(caps_lock=caps_lock, clock=clock)
        self._display = display
        self._outputs: dict[BrailleProtocolSession, SessionCells] = {}
        self._display_active = False

    def output(self) -> SessionCells | None:
        """The output to give to a new session; see ``bind``."""
        return SessionCells(self, self._display) if self._display is not None else None

    def bind(self, output: SessionCells, session: BrailleProtocolSession) -> None:
        with self._lock:
            output.session = session
            self._outputs[session] = output

    def remove(self, session: BrailleProtocolSession) -> None:
        with self._lock:
            super().remove(session)
            self._outputs.pop(session, None)

    def show(self, output: SessionCells, cells: list[int]) -> None:
        with self._lock:
            is_new = output.store(cells)
            session = output.session
            if session is None or self._display is None:
                return
            was_current = session is self.current
            if is_new:
                self.reacted(session)
            # A session that has just become current has shown its cells already.
            if was_current:
                self._display.display(cells)

    def _apply(self, previous: BrailleProtocolSession | None) -> None:
        display = self._display
        if display is None:
            return
        current = self.current
        if current is not None and current is not previous:
            self._show_again(display, current)
        if self.active != self._display_active:
            self._display_active = self.active
            display.set_active(self.active)

    def _show_again(self, display: FocusedDisplay, current: BrailleProtocolSession) -> None:
        """Replace the cells of another session by those of ``current``."""
        output = self._outputs.get(current)
        if output is not None and output.cells is not None:
            display.display(output.cells)
        elif len(self._entries) > 1:
            display.display([0] * display.num_cells)
