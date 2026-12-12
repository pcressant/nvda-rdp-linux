"""Every file that repeats the version agrees with nvda_rdp_linux.__version__.

Some files cannot read the version from Python: CMake projects, packaging
metadata, man pages, the changelog. This test makes a release bump that forgets
one of them fail.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from nvda_rdp_linux import __version__

ROOT = Path(__file__).resolve().parent.parent

# (file, pattern whose group 1 is the version); each pattern must match.
OCCURRENCES = [
    ("freerdp-plugin/CMakeLists.txt", r"project\(nvda-rdp-dvc VERSION (\S+) "),
    ("grd-preload/CMakeLists.txt", r"project\(nvda-rdp-grd-preload VERSION (\S+) "),
    ("packaging/arch/PKGBUILD", r"^pkgver=(\S+)$"),
    ("packaging/arch/PKGBUILD", r"printf '(\d+\.\d+\.\d+)\.r%s"),
    ("packaging/arch/.SRCINFO", r"^\tpkgver = (\S+)$"),
    ("packaging/debian/changelog", r"\Anvda-rdp-linux \(([^)]+)\)"),
    ("CHANGELOG.md", r"^## \[(\d+\.\d+\.\d+)\]"),
    ("CHANGELOG.fr.md", r"^## \[(\d+\.\d+\.\d+)\]"),
    *(
        (f"man/{page}", r'^\.TH \S+ \d \S+ "nvda-rdp-linux (\S+)"')
        for page in ("nvda-rdp-client.1", "nvda-rdp-settings.1", "nvda-rdp-server.7")
    ),
    *(
        (f"man/fr/{page}", r'^\.TH \S+ \d \S+ "nvda-rdp-linux (\S+)"')
        for page in ("nvda-rdp-client.1", "nvda-rdp-settings.1", "nvda-rdp-server.7")
    ),
]


def test_version_is_semantic() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)


@pytest.mark.parametrize(("path", "pattern"), OCCURRENCES, ids=lambda value: value)
def test_file_repeats_the_version(path: str, pattern: str) -> None:
    match = re.search(pattern, (ROOT / path).read_text(encoding="utf-8"), re.MULTILINE)
    assert match, f"{path}: no version found by {pattern!r}"
    assert match.group(1) == __version__, f"{path} says {match.group(1)}"


def test_arch_dependencies_pin_the_version() -> None:
    srcinfo = (ROOT / "packaging/arch/.SRCINFO").read_text(encoding="utf-8")
    pins = re.findall(r"nvda-rdp-common-git=(\S+)-\d+$", srcinfo, re.MULTILINE)
    assert pins
    assert set(pins) == {__version__}
