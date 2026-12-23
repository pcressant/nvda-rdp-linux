"""Run the RDAccess client: speech and braille channels in one process.

The FreeRDP channel connects to one Unix socket per DVC (``speech.sock`` and
``braille.sock``).  This process listens on both, serves each connection in
its own thread, so that several RDP sessions can be open at once, and shares
one Speech Dispatcher connection, one audio player and one configuration
between them.  ``client/router.py`` chooses the session that speaks.  A failure
on one connection is logged and contained: the others keep working, and BrlAPI
is reconnected in the background.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import logging
import shlex
import signal
import socket
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__
from .client.audio import DEFAULT_PLAYER, AudioOutput, default_waves_dir
from .client.braille import (
    DEFAULT_NUM_CELLS,
    DEFAULT_NUM_ROWS,
    BrailleProtocolSession,
    check_dimensions,
)
from .client.brltty import (
    BRLTTY_GESTURE_MAP,
    DEFAULT_FOCUS_APPLICATIONS,
    PRIORITY_REMOTE_ACTIVE,
    AtSpiFocusTracker,
    ReconnectingBrailleDisplay,
)
from .client.capslock import CapsLockSync, default_backend
from .client.ipc import (
    BRAILLE_SOCKET_ENV,
    BRAILLE_SOCKET_NAME,
    UnixFrameServer,
    default_socket_paths,
    peer_pid,
    receive_frames,
    send_frame,
)
from .client.notify import MODES, ConnectionNotifier
from .client.protocol import ProtocolSession
from .client.router import BrailleRouter, RdpWindow, SessionRouter, SpeechRouter
from .client.session import RdAccessSession
from .client.speech import (
    DEFAULT_ORCA_RATE,
    DEFAULT_OUTPUT_MODULE,
    LocalSpeechSilencer,
    SpeechDispatcherOutput,
)
from .common.braille import BrailleGesture
from .common.language import system_language

LOG = logging.getLogger(__name__)


def _stop(_signal_number: int, _frame: object) -> None:
    raise KeyboardInterrupt


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="nvda-rdp-client")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument(
        "--language",
        default=system_language(),
        help="voice and message language, e.g. fr_FR (default: from the locale)",
    )
    parser.add_argument("--notify", choices=MODES, default="message")
    parser.add_argument(
        "--nvda-waves-dir",
        type=Path,
        default=default_waves_dir(),
        help="directory holding a copy of NVDA's waves (default: $NVDA_WAVES_DIR)",
    )
    parser.add_argument("--audio-player", default=" ".join(DEFAULT_PLAYER))

    speech = parser.add_argument_group("speech")
    speech.add_argument("--no-speech", action="store_true", help="do not handle NVDA-SPEECH")
    speech.add_argument("--rate", type=int, default=DEFAULT_ORCA_RATE, metavar="ORCA_RATE")
    speech.add_argument("--output-module", default=DEFAULT_OUTPUT_MODULE)
    speech.add_argument(
        "--pitch-change",
        type=int,
        default=10,
        help="pitch offset applied to remote speech, like RDAccess (0 disables)",
    )
    speech.add_argument(
        "--enable-pause",
        action="store_true",
        help="honour pause_speech (sd_espeak-ng may repeat the sentence on resume)",
    )
    speech.add_argument(
        "--settings-management",
        action="store_true",
        help="let the remote NVDA read and change the local voice settings",
    )
    speech.add_argument(
        "--keep-speech-on-blur",
        action="store_true",
        help="keep remote speech going when the RDP client loses focus "
        "(default: stop it, as NVDA's cancel would, and mute it until it is back)",
    )
    speech.add_argument(
        "--keep-local-speech-on-focus",
        action="store_true",
        help="let local speech (Orca) go on when the RDP client gets the focus "
        "(default: cancel it, for every Speech Dispatcher client)",
    )

    braille = parser.add_argument_group("braille")
    braille.add_argument("--no-braille", action="store_true", help="do not handle NVDA-BRAILLE")
    braille.add_argument(
        "--braille-capture",
        action="store_true",
        help="only log braille cells; do not use BrlAPI",
    )
    braille.add_argument(
        "--cells", type=int, default=DEFAULT_NUM_CELLS, help="size until BrlAPI answers"
    )
    braille.add_argument("--rows", type=int, default=DEFAULT_NUM_ROWS)
    braille.add_argument("--brlapi-priority", type=int, default=PRIORITY_REMOTE_ACTIVE)
    braille.add_argument(
        "--no-braille-input",
        action="store_true",
        help="do not forward braille display keys to the remote NVDA",
    )
    braille.add_argument(
        "--sync-caps-lock",
        action="store_true",
        help="align the local Caps Lock with the remote NVDA when the RDP client loses focus",
    )
    parser.add_argument(
        "--focus-application",
        action="append",
        help="window or application name of the RDP client; repeatable "
        f"(default: {', '.join(DEFAULT_FOCUS_APPLICATIONS)})",
    )
    args = parser.parse_args(argv)
    if args.no_speech and args.no_braille:
        parser.error("--no-speech and --no-braille leave nothing to do")
    try:
        check_dimensions(args.cells, args.rows)
    except ValueError as error:
        parser.error(f"--cells and --rows: {error}")
    return args


def serve[T: RdAccessSession](
    server: UnixFrameServer,
    make_session: Callable[[Callable[[bytes], None]], T],
    notifier: ConnectionNotifier,
    router: SessionRouter[T],
) -> None:
    """Accept plugin connections until the listener is closed.

    Each RDP session has its own connection, served in its own thread.
    """
    while True:
        try:
            connection = server.accept()
        except OSError:
            return
        threading.Thread(
            target=serve_connection,
            args=(connection, make_session, notifier, router),
            name=threading.current_thread().name,
            daemon=True,
        ).start()


def serve_connection[T: RdAccessSession](
    connection: socket.socket,
    make_session: Callable[[Callable[[bytes], None]], T],
    notifier: ConnectionNotifier,
    router: SessionRouter[T],
) -> None:
    """Run one session until its RDP client disconnects.

    Errors are logged and end this session only, so a protocol bug never stops
    the process.
    """
    with connection:
        session = make_session(functools.partial(send_frame, connection))
        try:
            # Before the session connects: a session opened while the RDP
            # client is in the background starts muted.
            router.add(session, peer_pid(connection))
            session.connect()
            notifier.notify(True)
            for payload in receive_frames(connection):
                session.feed(payload)
        except (OSError, ValueError) as error:
            LOG.warning("%s plugin connection failed: %s", session.KIND, error)
        except Exception:
            LOG.exception("unexpected error on the %s channel", session.KIND)
        finally:
            router.remove(session)
            session.disconnect()
            LOG.info("FreeRDP %s plugin disconnected", session.KIND)
            notifier.notify(False)


def main(argv: list[str] | None = None) -> None:
    args = parse_arguments(argv)
    logging.basicConfig(
        level=args.log_level,
        format="%(asctime)s.%(msecs)03d [nvda-rdp] %(levelname)s (%(threadName)s) %(message)s",
        datefmt="%H:%M:%S",
    )
    signal.signal(signal.SIGTERM, _stop)

    audio = AudioOutput(waves_dir=args.nvda_waves_dir, player=shlex.split(args.audio_player))
    speech_output = None if args.no_speech else _open_speech_output(args)
    speak = speech_output.speak if speech_output is not None else None

    with contextlib.ExitStack() as stack:
        caps_lock = None
        if args.sync_caps_lock:
            backend = default_backend()
            caps_lock = CapsLockSync(backend) if backend is not None else None

        threads: list[threading.Thread] = []
        routers: list[SessionRouter[Any]] = []
        display = None
        if not args.no_braille and not args.braille_capture:
            display = ReconnectingBrailleDisplay(
                priority=args.brlapi_priority,
                fallback_cells=args.cells,
                fallback_rows=args.rows,
            )
        if speech_output is not None:
            stack.callback(speech_output.close)
            silencer = None
            if not args.keep_local_speech_on_focus:
                silencer = LocalSpeechSilencer(speech_output)
                stack.callback(silencer.close)
            speech = SpeechRouter(
                keep_on_blur=args.keep_speech_on_blur,
                on_active=silencer.focus_changed if silencer is not None else lambda _active: None,
                caps_lock=caps_lock,
            )
            routers.append(speech)
            threads.append(_speech_channel(args, stack, speech_output, audio, speech))
        if not args.no_braille:
            braille = BrailleRouter(display, caps_lock=caps_lock)
            # The display is given back before the voice changes.
            routers.insert(0, braille)
            if display is not None:
                stack.callback(display.close)
            threads.append(_braille_channel(args, stack, display, speak, audio, braille))
            if display is not None:
                _start_display(display, braille, braille_input=not args.no_braille_input)

        if speech_output is not None or display is not None or caps_lock is not None:
            _track_focus(args, stack, caps_lock, routers)

        if not threads:
            LOG.error("no channel could be started")
            return
        _run_threads(threads)


def _open_speech_output(args: argparse.Namespace) -> SpeechDispatcherOutput | None:
    try:
        return SpeechDispatcherOutput(
            language=args.language,
            orca_rate=args.rate,
            output_module=args.output_module,
        )
    except Exception:
        LOG.exception("cannot connect to Speech Dispatcher; speech channel disabled")
        return None


def _start_display(
    display: ReconnectingBrailleDisplay, braille: BrailleRouter, braille_input: bool
) -> None:
    """Connect the display to the braille sessions, and start it."""

    def forward_gesture(gesture: BrailleGesture) -> None:
        session = braille.current
        if session is not None:
            session.send_gesture(gesture)

    def push_dimensions() -> None:
        for session in braille.sessions:
            session.push_dimensions()

    if braille_input:
        display.enable_input(forward_gesture)
    display.on_dimensions_changed = push_dimensions
    display.start()


def _track_focus(
    args: argparse.Namespace,
    stack: contextlib.ExitStack,
    caps_lock: CapsLockSync | None,
    routers: list[SessionRouter[Any]],
) -> None:
    """Tell everything that follows the RDP client's focus when it changes."""

    def on_window_changed(window: RdpWindow | None) -> None:
        # First: the routers may change the remote Caps Lock state, which must
        # not be applied to the local one while the RDP client has the focus.
        if caps_lock is not None:
            caps_lock.set_remote_focused(window is not None)
        for router in routers:
            router.focus(window)

    focus_tracker = AtSpiFocusTracker(
        on_window_changed,
        application_patterns=tuple(args.focus_application or DEFAULT_FOCUS_APPLICATIONS),
    )
    focus_tracker.start()
    stack.callback(focus_tracker.close)


def _run_threads(threads: list[threading.Thread]) -> None:
    """Run the channels until they end or the user interrupts."""
    for thread in threads:
        thread.start()
    try:
        while any(thread.is_alive() for thread in threads):
            for thread in threads:
                thread.join(timeout=1)
    except KeyboardInterrupt:
        LOG.info("stopping on keyboard interrupt")


def _speech_channel(
    args: argparse.Namespace,
    stack: contextlib.ExitStack,
    speech_output: SpeechDispatcherOutput,
    audio: AudioOutput,
    router: SpeechRouter,
) -> threading.Thread:
    server = stack.enter_context(UnixFrameServer(*default_socket_paths()))

    def make_session(send: Callable[[bytes], None]) -> ProtocolSession:
        session = ProtocolSession(
            speech_output,
            send=send,
            language=args.language,
            audio=audio,
            pitch_change=args.pitch_change,
            enable_pause=args.enable_pause,
            settings_management=args.settings_management,
            request_versions=True,
            on_caps_lock_toggle=lambda state: router.caps_lock_toggled(session, state),
            on_reaction=lambda to_user: router.reacted(session, to_user=to_user),
        )
        return session

    notifier = ConnectionNotifier(
        args.notify,
        kind="speech",
        language=args.language,
        speak=speech_output.speak,
        audio=audio,
    )
    return threading.Thread(
        target=serve,
        args=(server, make_session, notifier, router),
        name="speech",
        daemon=True,
    )


def _braille_channel(
    args: argparse.Namespace,
    stack: contextlib.ExitStack,
    display: ReconnectingBrailleDisplay | None,
    speak: Callable[[str], None] | None,
    audio: AudioOutput,
    router: BrailleRouter,
) -> threading.Thread:
    socket_paths = default_socket_paths(environment=BRAILLE_SOCKET_ENV, name=BRAILLE_SOCKET_NAME)
    server = stack.enter_context(UnixFrameServer(*socket_paths))
    braille_input = display is not None and not args.no_braille_input

    def make_session(send: Callable[[bytes], None]) -> BrailleProtocolSession:
        output = router.output()
        session = BrailleProtocolSession(
            send=send,
            num_cells=args.cells,
            num_rows=args.rows,
            output=output,
            gesture_map=BRLTTY_GESTURE_MAP if braille_input else None,
            request_versions=True,
            on_caps_lock_toggle=lambda state: router.caps_lock_toggled(session, state),
        )
        if output is not None:
            router.bind(output, session)
        return session

    # Braille connection notifications only make sense with a braille display.
    def speak_if_display(text: str) -> None:
        if speak is not None and display is not None and display.connected:
            speak(text)

    notifier = ConnectionNotifier(
        args.notify if display is not None else "none",
        kind="braille",
        language=args.language,
        speak=speak_if_display,
        audio=audio,
    )
    return threading.Thread(
        target=serve,
        args=(server, make_session, notifier, router),
        name="braille",
        daemon=True,
    )
