"""Run the RDAccess client: speech and braille channels in one process.

The FreeRDP channel connects to one Unix socket per DVC (``speech.sock`` and
``braille.sock``).  This process listens on both, each in its own thread, and
shares one Speech Dispatcher connection, one audio player and one
configuration between them.  A failure on one channel is logged and contained:
the other channel keeps working, a broken connection is followed by a new
``accept()``, and BrlAPI is reconnected in the background.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import logging
import shlex
import signal
import threading
from collections.abc import Callable
from pathlib import Path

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
    receive_frames,
    send_frame,
)
from .client.notify import MODES, ConnectionNotifier
from .client.protocol import ProtocolSession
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


class _CurrentSession[T: RdAccessSession]:
    """The session of a channel's current plugin connection, if any.

    Set from the channel's thread, read from the focus and BrlAPI threads.
    """

    def __init__(self, kind: type[T]) -> None:
        self._kind = kind
        self.session: T | None = None

    def set(self, session: RdAccessSession | None) -> None:
        self.session = session if isinstance(session, self._kind) else None


class _RemoteSpeech(_CurrentSession[ProtocolSession]):
    """The speech session, muted while the RDP client is in the background.

    Unknown focus (no AT-SPI event yet, or no AT-SPI) leaves the speech on.
    """

    def __init__(self) -> None:
        super().__init__(ProtocolSession)
        self._muted = False

    def set(self, session: RdAccessSession | None) -> None:
        super().set(session)
        # Called before the session connects: a session opened while the RDP
        # client is in the background starts muted.
        if self.session is not None:
            self.session.set_muted(self._muted)

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        session = self.session
        if session is not None:
            session.set_muted(muted)


def serve(
    server: UnixFrameServer,
    make_session: Callable[[Callable[[bytes], None]], RdAccessSession],
    notifier: ConnectionNotifier,
    on_session: Callable[[RdAccessSession | None], None] = lambda _session: None,
) -> None:
    """Accept plugin connections until the listener is closed.

    Errors raised while handling one connection are logged and the next
    connection is accepted, so a protocol bug never stops the process.
    """
    while True:
        try:
            connection = server.accept()
        except OSError:
            return
        with connection:
            session = make_session(functools.partial(send_frame, connection))
            on_session(session)
            try:
                session.connect()
                notifier.notify(True)
                for payload in receive_frames(connection):
                    session.feed(payload)
            except (OSError, ValueError) as error:
                LOG.warning("%s plugin connection failed: %s", session.KIND, error)
            except Exception:
                LOG.exception("unexpected error on the %s channel", session.KIND)
            finally:
                on_session(None)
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
        on_caps_lock = caps_lock.set_remote_state if caps_lock is not None else None

        threads: list[threading.Thread] = []
        remote_speech = _RemoteSpeech()
        if speech_output is not None:
            stack.callback(speech_output.close)
            threads.append(
                _speech_channel(args, stack, speech_output, audio, on_caps_lock, remote_speech)
            )

        display = None
        if not args.no_braille:
            if not args.braille_capture:
                display = ReconnectingBrailleDisplay(
                    priority=args.brlapi_priority,
                    fallback_cells=args.cells,
                    fallback_rows=args.rows,
                )
                stack.callback(display.close)
            thread, braille = _braille_channel(args, stack, display, speak, audio, on_caps_lock)
            threads.append(thread)
            if display is not None:
                _start_display(display, braille, braille_input=not args.no_braille_input)

        silencer = None
        if speech_output is not None and not args.keep_local_speech_on_focus:
            silencer = LocalSpeechSilencer(speech_output)
            stack.callback(silencer.close)

        _track_focus(
            args,
            stack,
            display,
            caps_lock,
            silencer,
            remote_speech if speech_output is not None and not args.keep_speech_on_blur else None,
        )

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
    display: ReconnectingBrailleDisplay,
    braille: _CurrentSession[BrailleProtocolSession],
    braille_input: bool,
) -> None:
    """Connect the display to the braille session of the moment, and start it."""

    def forward_gesture(gesture: BrailleGesture) -> None:
        session = braille.session
        if session is not None:
            session.send_gesture(gesture)

    def push_dimensions() -> None:
        session = braille.session
        if session is not None:
            session.push_dimensions()

    if braille_input:
        display.enable_input(forward_gesture)
    display.on_dimensions_changed = push_dimensions
    display.start()


def _track_focus(
    args: argparse.Namespace,
    stack: contextlib.ExitStack,
    display: ReconnectingBrailleDisplay | None,
    caps_lock: CapsLockSync | None,
    silencer: LocalSpeechSilencer | None,
    muted_on_blur: _RemoteSpeech | None,
) -> None:
    """Tell everything that follows the RDP client's focus when it changes.

    ``muted_on_blur`` is the remote speech to mute while the client is in the
    background, if it is to be muted.
    """
    if display is None and caps_lock is None and silencer is None and muted_on_blur is None:
        return

    def on_focus_changed(active: bool) -> None:
        if display is not None:
            display.set_active(active)
        if caps_lock is not None:
            caps_lock.set_remote_focused(active)
        # Silenced before the remote speech is unmuted: the remote
        # NVDA has nothing queued yet and is not cut.
        if silencer is not None:
            silencer.focus_changed(active)
        if muted_on_blur is not None:
            muted_on_blur.set_muted(not active)

    focus_tracker = AtSpiFocusTracker(
        on_focus_changed,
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
    on_caps_lock: Callable[[bool], None] | None,
    remote_speech: _RemoteSpeech,
) -> threading.Thread:
    server = stack.enter_context(UnixFrameServer(*default_socket_paths()))

    def make_session(send: Callable[[bytes], None]) -> ProtocolSession:
        return ProtocolSession(
            speech_output,
            send=send,
            language=args.language,
            audio=audio,
            pitch_change=args.pitch_change,
            enable_pause=args.enable_pause,
            settings_management=args.settings_management,
            request_versions=True,
            on_caps_lock_toggle=on_caps_lock,
        )

    notifier = ConnectionNotifier(
        args.notify,
        kind="speech",
        language=args.language,
        speak=speech_output.speak,
        audio=audio,
    )
    return threading.Thread(
        target=serve,
        args=(server, make_session, notifier, remote_speech.set),
        name="speech",
        daemon=True,
    )


def _braille_channel(
    args: argparse.Namespace,
    stack: contextlib.ExitStack,
    display: ReconnectingBrailleDisplay | None,
    speak: Callable[[str], None] | None,
    audio: AudioOutput,
    on_caps_lock: Callable[[bool], None] | None,
) -> tuple[threading.Thread, _CurrentSession[BrailleProtocolSession]]:
    socket_paths = default_socket_paths(environment=BRAILLE_SOCKET_ENV, name=BRAILLE_SOCKET_NAME)
    server = stack.enter_context(UnixFrameServer(*socket_paths))
    braille_input = display is not None and not args.no_braille_input
    current = _CurrentSession(BrailleProtocolSession)

    def make_session(send: Callable[[bytes], None]) -> BrailleProtocolSession:
        return BrailleProtocolSession(
            send=send,
            num_cells=args.cells,
            num_rows=args.rows,
            output=display,
            gesture_map=BRLTTY_GESTURE_MAP if braille_input else None,
            request_versions=True,
            on_caps_lock_toggle=on_caps_lock,
        )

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
    thread = threading.Thread(
        target=serve,
        args=(server, make_session, notifier, current.set),
        name="braille",
        daemon=True,
    )
    return thread, current
