# Changelog

The notable changes of each release. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/). The French translation of this page
is [CHANGELOG.fr.md](CHANGELOG.fr.md).

## [Unreleased]

## [0.5.1] - 2026-12-30

### Added

- Client: several RDP sessions at once. Only the first one had speech and
  braille; now the session of the focused window or Remmina tab has them.
- Client: local speech (Orca's) is silenced when the RDP client gets the
  focus, so that it does not talk over the remote NVDA;
  `--keep-local-speech-on-focus` keeps it.
- `--version` for `nvda-rdp-client` and `nvda-rdp-settings`.
- Server: the channels are opened through GNOME Remote Desktop's channel door
  (D-Bus `org.gnome.RemoteDesktop.Rdp.Channels`, gnome-remote-desktop!475)
  when GNOME Remote Desktop has it, with no preload; otherwise through the
  preload as before. The package lists `NVDA-SPEECH` and `NVDA-BRAILLE` in
  GNOME Remote Desktop's allow-list (`channels.d/nvda-rdp-server.conf`).
- Continuous integration: lint, unit, golden and system tests, package builds.
- Release workflow: the Debian packages are built and attached to the GitHub
  release of each tag.

### Changed

- Client: remote speech is muted, not only cancelled, from the moment the RDP
  client loses the focus until it gets it back; speech, tones and sounds
  received meanwhile are dropped.
- Nix packages: `freerdp-with-nvda-rdp` uses FreeRDP's own `rdaccess` channel
  instead of the `nvda-rdp-dvc` plugin. Connections made for the Nix packages
  must change their dynamic virtual channel from `nvda-rdp-dvc` to `rdaccess`.
  The Arch Linux and Debian packages keep the plugin.
- Client: it listens in `$XDG_RUNTIME_DIR/rdaccess/` as well as in
  `$XDG_RUNTIME_DIR/nvda-rdp-linux/`; `NVDA_RDP_SOCKET` and
  `NVDA_RDP_BRAILLE_SOCKET` override both.
- Server: the computer braille table and the language of the speech module
  without NVDA follow the locale as the client does (`LC_ALL`, then
  `LC_MESSAGES`, then `LANG`), instead of `LANG` alone.
- `nvda-rdp-client`: `--cells` and `--rows` are checked when the client starts.

### Fixed

- Client: speech and braille negotiate with RDAccess 3.0 on the remote computer.
  Its server sends nothing before the client's first message, so the client now
  announces its protocol version as soon as it connects, instead of waiting for
  the server's. RDAccess 2.x is still supported.
- Client: while BRLTTY runs without a braille display, the client keeps one
  BrlAPI connection and waits for a display on it, instead of opening a new
  connection every 5 seconds. With BRLTTY 6.9.1, which leaks a file descriptor
  at each polkit authorization, this ended up flooding the journal.
- Server: a single character spoken through NVDA (Orca's character
  navigation and spelling) is wrapped in `CharacterModeCommand` when NVDA
  reports supporting it, so that the synthesizer names punctuation;
  whitespace, which character mode leaves silent, is sent as its spoken name
  in the utterance's language. Previously both reached the synthesizer raw
  and stayed silent.
- `nvda-rdp-client`: a single character in NVDA's character mode is sent to
  Speech Dispatcher as a `CHAR`, as Orca sends a local character, so that
  Speech Dispatcher names it from its own symbol tables, whatever the
  output module. Spelling mode, used before, left punctuation to the module:
  espeak-ng read "●" (a password field) as its character code, and other
  modules said nothing for ".".
- Server: a braille key that types a backslash in computer braille is typed,
  no longer dropped.
- Server: the connection to the session's Speech Dispatcher, used while NVDA
  is not attached, is closed when it fails instead of being left open.
- Server: a peer that stops reading (GNOME Remote Desktop's channel, a BrlAPI
  client) no longer blocks the speech or braille server; what it does not
  take waits, and past 1 MiB the server drops the connection.

### Removed

- `overlays.brltty`: nixpkgs builds BRLTTY with Polkit.

## [0.5.0] - 2026-11-26

### Added

- Server: NVDA's driver settings, as RDAccess's remote driver: NVDA's voices
  in Orca, and the new `nvda-rdp-settings` command to read and change the
  settings of NVDA's synthesizer and braille display.
- Server: contracted braille typing with Orca's contraction table; display
  gestures resolved in NVDA's order, model bindings included; braille modifier
  toggles.
- Server: `timeSinceInput` answered on both channels from Mutter's idle time.
- Server: pause at Speech Dispatcher's next sentence mark; sound icons and
  Orca's capital icon played by NVDA; SSML languages and breaks within a
  message.

### Changed

- Server: braille size from rows and columns; a removed display is reported to
  Orca; a channel attaching again forgets the previous client's attributes.
- Client: Orca's words spoken in one message, without a pause between words,
  when the server is this project's.

### Documented

- Caps Lock is not synchronized by the server.

## [0.4.0] - 2026-11-22

### Fixed

- Braille between this project's client and server: the client pushes the
  display size after its protocol version, as RDAccess's handler does, and the
  server asks for it when the channel is ready, as RDAccess's remote braille
  driver does. Before, each waited for the other and Orca's braille never
  reached a Linux client.

## [0.3.0] - 2026-11-22

### Added

- Server side: NVDA on Windows, with RDAccess and mstsc, speaks and shows the
  braille of Orca in a GNOME 49+ session served by GNOME Remote Desktop, the
  remote login screen included.
- Man pages `nvda-rdp-client(1)` and `nvda-rdp-server(7)`, with French
  translations.

### Changed

- Split into `nvda-rdp-common`, `nvda-rdp-freerdp-plugin`, `nvda-rdp-client`
  and `nvda-rdp-server`.
- Client: remote braille kept through Remmina's full screen, BrlAPI priority
  80, remote speech stopped when the RDP client loses focus, plugin
  reconnection, spoken content logged at DEBUG only.

[Unreleased]: https://github.com/pcressant/nvda-rdp-linux/compare/v0.5.1...HEAD
[0.5.1]: https://github.com/pcressant/nvda-rdp-linux/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/pcressant/nvda-rdp-linux/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/pcressant/nvda-rdp-linux/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/pcressant/nvda-rdp-linux/releases/tag/v0.3.0
