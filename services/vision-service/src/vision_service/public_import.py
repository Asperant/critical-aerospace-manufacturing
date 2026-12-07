"""Reproducible import of licence-verified public Vision datasets (WP-VDATA-002).

Reads an extracted archive from a local directory outside the repository and returns
the DatasetVersion sample manifest. Archive content is untrusted input: only PNG
files are read, through the bounded decoder, and nothing in the archive is
executed or unpickled. The upstream ``.pyb`` split files of KolektorSDD2 are
pickles, so they are deliberately ignored; the official train/test directories are
the upstream split that the SplitManifest preserves.

KolektorSDD2 (CC BY-NC-SA 4.0, VERIFIED in the rights register):
- the sample name is ``<upstream split>/<image id>``, e.g. ``train/10000``;
- the label is ``defect`` when the ``_GT`` mask has any non-zero pixel, else ``no_defect``;
- the sample sha256 covers image and mask bytes, so a label change is detected;
- an exact byte duplicate of an earlier image is dropped at import and reported.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from vision_service.png import ImageDecodeError, decode_png

UPSTREAM_SPLITS = ("train", "test")
_IMAGE = re.compile(r"^(\d+)( \(copy\))?\.png$")


class PublicImportError(ValueError):
    """The extracted archive does not have the expected, well-formed layout."""


@dataclass(frozen=True)
class ImportResult:
    samples: tuple[dict[str, str], ...]
    dropped_duplicates: tuple[tuple[str, str], ...]  # (dropped file, kept sample)


def pair_digest(image: bytes, mask: bytes) -> str:
    h = hashlib.sha256()
    for part in (image, mask):
        h.update(hashlib.sha256(part).digest())
    return h.hexdigest()


def kolektorsdd2_samples(root: Path) -> ImportResult:
    samples: list[dict[str, str]] = []
    seen: dict[str, str] = {}
    dropped: list[tuple[str, str]] = []
    for split in UPSTREAM_SPLITS:
        folder = root / split
        if not folder.is_dir():
            raise PublicImportError(
                "KolektorSDD2: train/ and test/ directories required"
            )
        # Originals sort before their " (copy)" twins, so the original is kept.
        for path in sorted(folder.iterdir(), key=lambda p: (len(p.name), p.name)):
            match = _IMAGE.match(path.name)
            if match is None:
                continue
            stem = path.name[: -len(".png")]
            mask_path = folder / f"{match.group(1)}_GT{match.group(2) or ''}.png"
            if not mask_path.is_file():
                raise PublicImportError("KolektorSDD2: image without its _GT mask")
            image, mask = path.read_bytes(), mask_path.read_bytes()
            try:
                defect = bool(decode_png(mask).any())
                decode_png(image)
            except ImageDecodeError:
                raise PublicImportError("KolektorSDD2: undecodable PNG") from None
            image_hash = hashlib.sha256(image).hexdigest()
            if image_hash in seen:
                dropped.append((f"{split}/{stem}", seen[image_hash]))
                continue
            if match.group(2):
                raise PublicImportError(
                    "KolektorSDD2: copy without an identical original"
                )
            name = f"{split}/{stem}"
            seen[image_hash] = name
            samples.append(
                {
                    "name": name,
                    "sha256": pair_digest(image, mask),
                    "label": "defect" if defect else "no_defect",
                }
            )
    if not samples:
        raise PublicImportError("KolektorSDD2: no images found")
    return ImportResult(tuple(samples), tuple(dropped))


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print(
            "usage: python -m vision_service.public_import <extracted-kolektorsdd2-dir>"
        )
        return 2
    try:
        result = kolektorsdd2_samples(Path(args[0]))
    except PublicImportError as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}))
        return 1
    print(
        json.dumps(
            {
                "status": "OK",
                "samples": list(result.samples),
                "dropped_duplicates": [list(d) for d in result.dropped_duplicates],
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
