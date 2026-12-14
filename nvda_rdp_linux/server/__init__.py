"""Server role: Orca, in a GNOME session reached over RDP, speaking and
showing braille through NVDA on the RDP client machine.

* ``channel``: the server side of one RDAccess channel, on the GLib loop,
  with the session's time since input for both channels (``input_time``);
* ``speechd_module``: a Speech Dispatcher output module that speaks through
  NVDA, with per-utterance prosody (``prosody``, ``orca_speech``);
* ``brlapi_server``: a BrlAPI server that offers the client's braille display
  to Orca (``braille_bridge``, ``orca_braille``), with display keys and
  braille typing (``braille_input``, ``mutter_input``);
* ``driver_settings``: the client's synthesizer and display settings, offered
  to ``nvda-rdp-settings`` (``settings_cli``) by ``settings_service``;
* ``orca_dbus``: Orca's public D-Bus service; ``paths``: the session's files;
  ``glib_loop``: logging and main loop of the server programs;
  ``socket_writer``: writes that never block the main loop.

Imported from the study draft-nvda-orca-rdp at faae513 (experiments 03 to
13), then ported onto ``common``.
"""
