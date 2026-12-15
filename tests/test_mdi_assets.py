"""The vendored Material Design Icons files are exactly upstream v7.4.47."""

import hashlib
from pathlib import Path

import pytest

ASSETS = Path(__file__).parents[1] / "src" / "hapanel" / "assets" / "mdi"

# https://github.com/Templarian/MaterialDesign-Webfont, tag v7.4.47. The downloaded files
# matched the git blob hashes of that tag on 2026-12-14.
SHA256 = {
    "LICENSE": "3bae6305bcaa6d10219b999f65c342034c2d40b1c0e8567fa08605e73ccba829",
    "_variables.scss": "f0c474262836a8975ee5342e25b50a160f31be71281705ea4f4ac1cfc3bc555c",
    "materialdesignicons-webfont.ttf":
        "61e8aba5a4e981fe22cf7c8e8bcdbea00476e75c62c37f01bf7ee33361d68428",
}


@pytest.mark.parametrize("name", sorted(SHA256))
def test_vendored_file_is_unchanged(name: str) -> None:
    assert hashlib.sha256((ASSETS / name).read_bytes()).hexdigest() == SHA256[name]


def test_no_other_files_are_vendored() -> None:
    assert {path.name for path in ASSETS.iterdir()} == set(SHA256)
