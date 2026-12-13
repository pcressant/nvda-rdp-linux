# SPDX-License-Identifier: GPL-2.0-or-later
# Interface read in orca@7f241c6 (also present in the VM's orca a0ebd32):
# every Extension is published as /org/gnome/Orca1/Service/<class name>,
# interface org.gnome.Orca1.<class name> (src/orca/extension.py:280-285,
# dbus_service.py:385, 1104); getters become properties named without get_
# (dbus_service.py:292-297). No code copied.

"""Orca's public D-Bus service (the Remote Controller), not its Python
internals: properties of its extensions, read asynchronously so that a server
never blocks while Orca answers."""

from __future__ import annotations

from collections.abc import Callable

from gi.repository import Gio, GLib

BUS_NAME = "org.gnome.Orca1.Service"
PROPERTIES_INTERFACE = "org.freedesktop.DBus.Properties"
TIMEOUT_MS = 2000


def read_properties(
    bus: Gio.DBusConnection,
    extension: str,
    callback: Callable[[Gio.DBusConnection, Gio.AsyncResult], None],
    name: str | None = None,
) -> None:
    """Ask for the property ``name`` of Orca's ``extension`` (``(v)``), or for
    all of them (``(a{sv})``); ``callback`` finishes the call."""
    interface = f"org.gnome.Orca1.{extension}"
    if name is None:
        method, args, reply = "GetAll", GLib.Variant("(s)", (interface,)), "(a{sv})"
    else:
        method, args, reply = "Get", GLib.Variant("(ss)", (interface, name)), "(v)"
    bus.call(
        BUS_NAME,
        f"/org/gnome/Orca1/Service/{extension}",
        PROPERTIES_INTERFACE,
        method,
        args,
        GLib.VariantType(reply),
        # Orca is never started for this.
        Gio.DBusCallFlags.NO_AUTO_START,
        TIMEOUT_MS,
        None,
        callback,
    )
