# NVDA RDP Linux

[![CI](https://github.com/pcressant/nvda-rdp-linux/actions/workflows/ci.yml/badge.svg)](https://github.com/pcressant/nvda-rdp-linux/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/pcressant/nvda-rdp-linux)](https://github.com/pcressant/nvda-rdp-linux/releases/latest)
[![License: GPL-2.0-or-later](https://img.shields.io/badge/license-GPL--2.0--or--later-blue)](LICENSE)

NVDA RDP Linux brings
[RDAccess](https://github.com/LeonarddeR/rdAccess), the NVDA add-on that sends
speech and braille over RDP dynamic virtual channels, to Linux, on both sides
of an RDP connection:

* **client**: a blind Linux user works in a Windows remote desktop with the
  remote NVDA screen reader, and hears its speech and reads its braille
  locally;
* **server**: a blind Windows user, with NVDA and RDAccess, works in a GNOME
  session of a Linux computer reached over RDP, and hears Orca through NVDA's
  synthesizer and reads Orca's braille on NVDA's display.

The French translation of this page is [README.fr.md](README.fr.md).

## Client

It has two parts:

* a FreeRDP channel that only transports `NVDA-SPEECH` and `NVDA-BRAILLE` to
  local Unix sockets: FreeRDP's own `rdaccess` channel, part of FreeRDP from
  3.35 on when it is built with `-DCHANNEL_RDACCESS=ON`, or this project's
  plugin `nvda-rdp-dvc` for a FreeRDP without it;
* a Python client (`nvda-rdp-client`) that implements the RDAccess protocol
  and renders it with Speech Dispatcher, PipeWire and BRLTTY.

Both `xfreerdp` and Remmina can be used, as long as they use a FreeRDP that
contains one of them: `rdaccess` with the Nix packages, `nvda-rdp-dvc` with the
Arch Linux and Debian ones. The client serves both.

### Features

* remote NVDA speech through Speech Dispatcher, with indexes (say all),
  character mode, language switching, pitch/rate/volume changes and pauses;
* NVDA beeps and sounds played locally (from a copy of NVDA's `waves`);
* remote braille on the local BRLTTY display while the RDP window has focus,
  handed back to Orca as soon as it loses focus; the BrlAPI priority (80 by
  default, `--brlapi-priority`) stays above Orca's, flat review included;
* remote speech stopped when the RDP window loses focus, and muted until it
  gets it back, so that it does not talk over Orca (`--keep-speech-on-blur`
  keeps it going);
* local speech (Orca) cancelled when the RDP window gets the focus, so that
  it does not talk over NVDA (`--keep-local-speech-on-focus` keeps it going);
* several RDP sessions at once, in tabs or windows: the one that has the focus
  gets the voice and the braille display;
* braille display keys and routing keys sent back to the remote NVDA, with
  NVDA's standard BRLTTY gesture map; braille keyboard input;
* optional: remote control of the local voice settings from NVDA, Caps Lock
  synchronization, connection notifications;
* one user service for both channels, which keeps working if Speech
  Dispatcher or BRLTTY is unavailable and reconnects to BRLTTY on its own;
  the channel reconnects to the service when it restarts during a session.

Logs stay short at the default `INFO` level. Spoken text, braille cells and
gestures are only logged with `--log-level DEBUG`. The channel dumps DVC blocks
only with `/log-filters:com.freerdp.channels.rdaccess.client:TRACE`
(`rdaccess`) or `NVDA_RDP_DVC_DEBUG` in the RDP client's environment
(`nvda-rdp-dvc`).

The voice and message language follows the locale (`LC_ALL`, `LC_MESSAGES`,
`LANG`) unless `--language` is given.

### Status

Experimental. Real RDP sessions against RDAccess 2.0.4 (NVDA 2026.2) have
confirmed speech, braille output, braille display keys and routing, NVDA
sounds, Remmina, and the single client service; the packaged client was also
checked in real sessions on Arch Linux and Debian forky. Driver settings management,
Caps Lock synchronization, braille keyboard input and `pause_speech` are
implemented and unit-tested, but not yet confirmed in a real session.
RDAccess 1.x is not supported.

### Use

Enable the client and, in your RDP client, add the dynamic virtual channel
(`/dvc:` for `xfreerdp`, "Dynamic virtual channel" in Remmina's advanced
settings): `rdaccess` with the Nix packages, `nvda-rdp-dvc` with the Arch
Linux and Debian ones:

```bash
systemctl --user enable --now nvda-rdp-client.service
```

See [run.md](run.md) for architecture, configuration, testing and
diagnostics, and `man nvda-rdp-client`.

## Server

Orca is not modified. A library loaded into an unmodified GNOME Remote
Desktop presents the two NVDA channels as Unix sockets; in remote sessions
only, a Speech Dispatcher instance and a BrlAPI server of the session send
Orca's speech and braille to NVDA, and the display's keys back to Orca. GDM's
remote login screen is served too. Local sessions keep their usual speech and
braille, and nothing changes on the Windows side.

It needs GNOME 49 or later (GDM, GNOME Remote Desktop, Orca).

### Status

Experimental. It comes from the study `draft-nvda-orca-rdp`, where, from
Windows with NVDA, RDAccess and `mstsc`, speech with say all and Orca's voice
changes, braille output, display keys, braille typing, reconnection and the
remote login screen were verified on NixOS. In this repository, the system
tests in VMs of NixOS, Arch Linux and Debian forky check, from Linux to Linux,
that Orca's speech and braille on the remote login screen reach the client
and that the local login screen is unchanged. Manual tests from Windows with NVDA,
RDAccess and `mstsc`, braille included, passed with this repository's
packages on NixOS (`services.nvda-rdp-server`), Arch Linux and Debian forky.
Daily use of 0.5.0 confirmed contracted braille output and typing and
NVDA's braille display settings; Caps Lock is not synchronized.

See [docs/server.md](docs/server.md) and `man nvda-rdp-server`.

## Installation

| | Client | Server |
| --- | --- | --- |
| NixOS | `overlays.default`: `nvda-rdp-client`, `freerdp-with-nvda-rdp`, `remmina-with-nvda-rdp` | `nixosModules.server`: `services.nvda-rdp-server.enable` |
| Arch Linux (`makepkg`) | `nvda-rdp-client-git` | `nvda-rdp-server-git` |
| Debian forky | `nvda-rdp-common`, `nvda-rdp-freerdp-plugin`, `nvda-rdp-client` | `nvda-rdp-common`, `nvda-rdp-server` |

On Arch Linux, the packages are built with `makepkg` from `packaging/arch/`;
the Debian packages are `.deb` files of the releases. Debian 13 is not
supported. Building, testing in VMs, releasing, and other distributions: [docs/packaging.md](docs/packaging.md).

## Changes, contributing and security

* [CHANGELOG.md](CHANGELOG.md): the changes of each release;
* [CONTRIBUTING.md](CONTRIBUTING.md): bug reports, development and pull
  requests;
* [SECURITY.md](SECURITY.md): how to report a vulnerability privately.

## Credits

This project was inspired by and developed through studying the work of
[Leonard de Ruijter on RDAccess](https://github.com/LeonarddeR/rdAccess).
RDAccess provides the NVDA-side remote accessibility functionality and protocol
behavior that made this project possible. Leonard de Ruijter did not
participate in this project and is not responsible for it.

## Development note

This project started as a personal experiment to solve an accessibility need.
I am a system administrator rather than a professional software developer, and
AI-assisted development tools were used during development. I have nevertheless
tried to understand, test, and document the implementation carefully and to
keep the design and code clean and maintainable. Users should still treat the
project as experimental software.

## License

This project is licensed under the GNU General Public License version 2 or
later (`GPL-2.0-or-later`). See [LICENSE](LICENSE).
