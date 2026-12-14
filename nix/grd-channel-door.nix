# SPDX-License-Identifier: GPL-2.0-or-later
#
# GNOME Remote Desktop with its channel door: the code commits of
# gnome-remote-desktop!475 (Javier, branch rdp-channel-door, not merged yet),
# which apply onto 51.0. The documentation commit is left out: it does not
# apply onto 51.0 (README.md) and changes nothing built.
#
# Only for the system test checks.server-door; remove once a release of
# GNOME Remote Desktop in nixpkgs has the door.
final: prev:
let
  commit =
    rev: hash:
    final.fetchpatch {
      url = "https://gitlab.gnome.org/jsastrem/gnome-remote-desktop/-/commit/${rev}.patch";
      inherit hash;
    };
in
{
  gnome-remote-desktop = prev.gnome-remote-desktop.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [
      # rdp: Add a frame format for channel messages relayed over a socket
      (commit "f67256e11a1d5d9c10c6ffc88ae7308224688d50" "sha256-vEtzl71mXba1G4gtpa/1kZs7qoZY2Z1RYpCXfxw/NCQ=")
      # rdp: Add an allow-list for channels opened by programs in the session
      (commit "48e6c71e539b3d170d596019b8950d7d1441cc2d" "sha256-mgatvnlksgmWWZbzJPPAQk4Ca8kECamosctN6gU/4W8=")
      # rdp: Let programs in the session open dynamic virtual channels
      (commit "0405f0618cc7de49aa83d886350cbdd7456e05d5" "sha256-/VNbQJ04UE6t6VJQvnmuxjvytzuhBZ8LljaIAGEE+58=")
      # tests: Test channels opened by programs in the session
      (commit "b6636509d6d5d4daffa62d16b613a0086faee137" "sha256-VycjLtkU9YkxDW1mB276PgReDTLmWf6Vd0lyWaSfYEA=")
    ];
  });
}
