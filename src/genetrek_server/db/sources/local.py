"""Read a downloaded source file line by line, gzip or not.

The ``Fetcher`` streams from the network; a file already downloaded (and
checked against its publisher's checksum) is read through this instead, with
the same line contract: text, no trailing newline.
"""

from __future__ import annotations

import gzip
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_GZIP_MAGIC = b"\x1f\x8b"


def lines(path: Path) -> Iterator[str]:
    """Yield the lines of ``path`` without their newline, decompressing gzip/bgzip."""
    with path.open("rb") as probe:
        compressed = probe.read(2) == _GZIP_MAGIC
    opener = gzip.open if compressed else open
    with opener(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            yield line.rstrip("\n")
