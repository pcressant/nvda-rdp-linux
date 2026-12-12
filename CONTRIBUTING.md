# Contributing

Thank you for your interest in NVDA RDP Linux. Bug reports, tests in real
sessions and pull requests are welcome. The French translation of this page is
[CONTRIBUTING.fr.md](CONTRIBUTING.fr.md).

## Reporting a bug

Open an issue with the bug report form. It asks for what is needed to
reproduce: the side (client or server), the distribution and how the packages
were installed, the versions (`nvda-rdp-client --version`, FreeRDP or Remmina,
NVDA and RDAccess, GNOME for the server), and the logs at DEBUG level
([run.md](run.md#reading-the-logs),
[docs/server.md](docs/server.md#diagnostics)).

The logs at DEBUG level contain what was spoken and shown in braille: read
them before attaching them, and remove anything private.

A security problem is not reported in an issue: see [SECURITY.md](SECURITY.md).

## Development environment

Everything comes from the Nix flake:

```bash
nix develop
pytest -q          # unit, contract and golden tests
scripts/lint       # ruff, mypy, clang-format, clang-tidy, mandoc
nix flake check    # also the NixOS system test in VMs (KVM)
pre-commit install # optional: ruff and clang-format before each commit
```

[run.md](run.md) describes the architecture and the manual tests;
[docs/packaging.md](docs/packaging.md) the packages and their tests in VMs of
Arch Linux and Debian.

## Pull requests

- One change per pull request, with tests: unit tests for the logic, and a
  golden scenario (`tests/golden/`) for a behaviour visible from outside.
- CI must pass: `scripts/lint` and `pytest` before pushing save a round trip.
- Golden transcripts are the reference. Re-recording one is a change of
  behaviour that the pull request explains; review every changed line of the
  transcript.
- Code, comments, logs, tests and commit messages are in English. User
  documentation (`README.md`, `run.md`, `docs/*.md`, `CHANGELOG.md`) and man
  pages have a French translation (`*.fr.md`, `man/fr/`), kept in sync: update
  both, or say in the pull request that the translation is missing.
- Commit messages: a short subject in the imperative ("Mute remote speech
  while…"), then why the change is made.
- Add a line to the Unreleased section of `CHANGELOG.md` for any change a
  user can notice.
- Changes of the RDAccess protocol follow RDAccess's behaviour; cite the
  RDAccess source or a captured session.

## Releases

See [docs/packaging.md](docs/packaging.md#debian-deb-files): a tag `vX.Y.Z`
publishes the release.

## License

Contributions are accepted under the project's license,
GPL-2.0-or-later ([LICENSE](LICENSE)).
