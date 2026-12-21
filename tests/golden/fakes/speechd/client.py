"""Golden fake of ``speechd.client``: records every SSIP call.

Option ``ssip_auto_end`` (default true): report the events of each spoken
message as soon as it is submitted, so that indexes are sent back
deterministically; ``ssip_events`` lists them (default ``["end"]``).  Option
``ssip_voices``: the list returned by ``list_synthesis_voices``.  Option
``ssip_fail``: refuse the connection.
"""

from __future__ import annotations

import re
from enum import Enum

import golden_trace

_MARK = re.compile(r'<mark name="([^"]*)"/>')


class CallbackType(str, Enum):
    BEGIN = "begin"
    END = "end"
    CANCEL = "cancel"
    PAUSE = "pause"
    RESUME = "resume"
    INDEX_MARK = "index_marks"


class DataMode(str, Enum):
    TEXT = "text"
    SSML = "ssml"


def _plain(value: object) -> object:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _report_events(text: str, callback, event_types) -> None:
    """Report a submitted message's events at once, with ``ssip_auto_end``."""
    if callback is None or not golden_trace.option("ssip_auto_end", True):
        return
    requested = {_plain(event) for event in event_types or ()}
    for event in golden_trace.option("ssip_events", ["begin", "index_marks", "end"]):
        if requested and event not in requested:
            continue
        if event == CallbackType.INDEX_MARK.value:
            for name in _MARK.findall(text):
                callback(CallbackType.INDEX_MARK, index_mark=name)
        else:
            callback(CallbackType(event))


class _Connection:
    """``SSIPClient._conn``: only the ``CHAR`` command is expected through it."""

    def send_command(self, command: str, *args: object) -> tuple[int, str, tuple[str, ...]]:
        golden_trace.record("ssip", "send_command", command, *[_plain(arg) for arg in args])
        return 225, "OK MESSAGE QUEUED", ("1",)


class _CallbackHandler:
    """``SSIPClient._callback_handler``: a registered callback gets its events."""

    def add_callback(self, msg_id: int, callback, event_types) -> None:
        golden_trace.record("ssip", "add_callback", msg_id, _plain(event_types))
        _report_events("", callback, event_types)


class SSIPClient:
    def __init__(self, *args: object, **kwargs: object) -> None:
        if golden_trace.option("ssip_fail", False):
            raise ConnectionRefusedError("golden fake: Speech Dispatcher unavailable")
        golden_trace.record(
            "ssip", "connect", list(args), {key: _plain(kwargs[key]) for key in sorted(kwargs)}
        )
        self._conn = _Connection()
        self._callback_handler = _CallbackHandler()

    def speak(self, text: str, callback=None, event_types=None) -> None:
        golden_trace.record("ssip", "speak", text, callback is not None, _plain(event_types))
        _report_events(text, callback, event_types)

    def list_synthesis_voices(self) -> list[tuple[str, str, str]]:
        golden_trace.record("ssip", "list_synthesis_voices")
        return [tuple(voice) for voice in golden_trace.option("ssip_voices", [])]

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*args: object, **kwargs: object) -> None:
            golden_trace.record(
                "ssip",
                name,
                *[_plain(arg) for arg in args],
                *([{key: _plain(kwargs[key]) for key in sorted(kwargs)}] if kwargs else []),
            )

        return call
