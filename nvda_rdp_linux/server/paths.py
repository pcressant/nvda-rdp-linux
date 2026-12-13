# SPDX-License-Identifier: GPL-2.0-or-later

"""Where the server programs keep their files in the session.

No GLib here: ``nvda-rdp-settings`` only needs the path of a socket.
"""

from __future__ import annotations

import os

SETTINGS_DIRECTORY = "nvda-rdp-server"


def runtime_directory() -> str:
    """``$XDG_RUNTIME_DIR``, or the user's usual one when it is not set."""
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"


def runtime_path(*parts: str) -> str:
    return os.path.join(runtime_directory(), *parts)


def settings_socket_path(channel: str) -> str:
    """The driver settings socket of one channel (``speech`` or ``braille``)."""
    return runtime_path(SETTINGS_DIRECTORY, f"{channel}-settings.sock")
