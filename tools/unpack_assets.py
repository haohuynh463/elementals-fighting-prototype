#!/usr/bin/env python3
"""Decode assets.tar.gz.b64 and extract the PNG assets into the repo root."""

import base64
import io
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_B64 = ROOT / "assets.tar.gz.b64"


def main() -> None:
    data = base64.b64decode(ARCHIVE_B64.read_bytes())
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        archive.extractall(ROOT, filter="data")
    print("Assets extracted. Open project.godot with Godot 4.3+.")


if __name__ == "__main__":
    main()
