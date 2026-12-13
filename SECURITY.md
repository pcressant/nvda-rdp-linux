# Security policy

The French translation of this page is [SECURITY.fr.md](SECURITY.fr.md).

## Supported versions

Only the latest release, and `main`, receive security fixes.

## Reporting a vulnerability

Do not open a public issue. Report it privately with GitHub's
[private vulnerability reporting](https://github.com/pcressant/nvda-rdp-linux/security/advisories/new)
(the repository's Security tab, "Report a vulnerability"). Describe the
problem, the affected side (client, server, FreeRDP plugin, GNOME Remote
Desktop library) and how to reproduce it.

This is a project maintained in spare time: expect an answer within two
weeks. A fix is released as soon as it is ready, with an advisory that credits
the reporter unless they prefer otherwise.

## Scope

In particular:

- the client's handling of what the remote NVDA sends (RDAccess messages,
  tone and wave requests, file paths);
- the Unix sockets of the client and of the server, and who may connect to
  them;
- the library loaded into GNOME Remote Desktop (`nvda-rdp-grd-preload`) and
  the FreeRDP plugin (`nvda-rdp-dvc`);
- the channels opened through GNOME Remote Desktop's channel door, and the
  allow-list file the server package installs for it;
- the server's BrlAPI server, Speech Dispatcher module and settings service.

The security of RDP itself, FreeRDP, GNOME Remote Desktop, NVDA and RDAccess
belongs to those projects.
