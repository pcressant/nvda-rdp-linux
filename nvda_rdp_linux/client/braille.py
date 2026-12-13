"""RDAccess ``NVDA-BRAILLE`` client: the Linux counterpart of RDAccess's
``remoteBrailleHandler``.

The remote NVDA sends ``display`` cell arrays; this client shows them on the
local display and sends the display's keys back as ``braille_input``
gestures, interpreted remotely through the ``gestureMap`` advertised here.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Protocol

from ..common import settings
from ..common.braille import (
    ATTRIBUTE_GESTURE_MAP,
    ATTRIBUTE_NUM_CELLS,
    ATTRIBUTE_NUM_COLS,
    ATTRIBUTE_NUM_ROWS,
    CHANNEL_NAME,
    DRIVER_TYPE,
    GESTURE_MAP_TYPE,
    MESSAGE_BRAILLE_INPUT,
    MESSAGE_DISPLAY,
    BrailleGesture,
    parse_cells,
)
from ..common.rdaccess import legacy_protocol_version_frame
from .session import MISSING, RdAccessSession

LOG = logging.getLogger(__name__)

PROTOCOL_VERSION_2_LEGACY = legacy_protocol_version_frame(DRIVER_TYPE)

# The display size offered without a display, or until BrlAPI answers.
DEFAULT_NUM_CELLS = 40
DEFAULT_NUM_ROWS = 1


def check_dimensions(num_cells: int, num_rows: int) -> None:
    """Raise ValueError unless ``num_rows`` rows of a ``num_cells`` display make sense."""
    if num_cells <= 0 or num_cells > 255:
        raise ValueError("num_cells must be between 1 and 255")
    if num_rows <= 0 or num_cells % num_rows:
        raise ValueError("num_rows must divide num_cells")


class BrailleOutput(Protocol):
    @property
    def num_cells(self) -> int: ...

    @property
    def num_rows(self) -> int: ...

    def display(self, cells: list[int]) -> None: ...


class BrailleProtocolSession(RdAccessSession):
    """Negotiate JSON v2, show cells and forward display keys."""

    DRIVER_TYPE = DRIVER_TYPE
    CHANNEL_NAME = CHANNEL_NAME
    KIND = "braille"

    def __init__(
        self,
        *,
        send: Callable[[bytes], None] | None = None,
        num_cells: int = DEFAULT_NUM_CELLS,
        num_rows: int = DEFAULT_NUM_ROWS,
        output: BrailleOutput | None = None,
        gesture_map: dict[str, dict[str, object]] | None = None,
        request_versions: bool = False,
        on_caps_lock_toggle: Callable[[bool], None] | None = None,
    ) -> None:
        super().__init__(
            send=send,
            request_versions=request_versions,
            on_caps_lock_toggle=on_caps_lock_toggle,
        )
        if output is None:
            check_dimensions(num_cells, num_rows)
        self._output = output
        self._num_cells = num_cells
        self._num_rows = num_rows
        self._gesture_map = gesture_map

    def _dimensions(self) -> tuple[int, int]:
        """Current (cells, rows); read from the output, whose size may change."""
        if self._output is None:
            return self._num_cells, self._num_rows
        return self._output.num_cells, self._output.num_rows

    def _after_protocol_version(self) -> None:
        # RDAccess's handler pushes the size on connection, right after its
        # protocol version (rdAccess@19f5c53: addon/globalPlugins/rdAccess/
        # handlers/_remoteHandler.py:78-82, remoteBrailleHandler.py:137-145):
        # a server that only waits for it gets it without asking.
        self.push_dimensions()

    def push_dimensions(self) -> None:
        """Announce a new display size, like ``_handleDisplayDimensionChanges``."""
        for attribute in (ATTRIBUTE_NUM_CELLS, ATTRIBUTE_NUM_COLS, ATTRIBUTE_NUM_ROWS):
            value = self._attribute_value(attribute)
            if self.send_attribute_value(attribute, value):
                LOG.info("pushed braille attribute %s=%r", attribute, value)

    def _handle_channel_message(self, message_type: object, message: dict[str, Any]) -> bool:
        if message_type != MESSAGE_DISPLAY:
            return False
        cells = parse_cells(message.get("cells"))
        if cells is None:
            LOG.error("invalid braille display cells=%r", message.get("cells"))
            return True
        LOG.debug("braille display %d cells: %s", len(cells), " ".join(f"{c:02x}" for c in cells))
        if self._output is not None:
            self._output.display(cells)
        return True

    def _attribute_value(self, attribute: str) -> object:
        num_cells, num_rows = self._dimensions()
        values = {
            ATTRIBUTE_NUM_CELLS: num_cells,
            ATTRIBUTE_NUM_COLS: num_cells // num_rows,
            ATTRIBUTE_NUM_ROWS: num_rows,
        }
        if attribute in values:
            return values[attribute]
        if attribute == ATTRIBUTE_GESTURE_MAP:
            if self._gesture_map is None:
                LOG.info("ignoring gestureMap request: braille input is not enabled")
                return MISSING
            return [GESTURE_MAP_TYPE, self._gesture_map]
        # No driver settings: RDAccess's answers without settings management.
        if settings.setting_id_from_attribute(attribute) is not None:
            return None
        if settings.is_available_values_attribute(attribute):
            return {}
        return super()._attribute_value(attribute)

    def send_gesture(self, gesture: BrailleGesture) -> bool:
        fields = gesture.fields()
        sent = self.send_message(MESSAGE_BRAILLE_INPUT, **fields)
        if sent:
            LOG.debug("sent braille gesture %s", fields)
        return sent
