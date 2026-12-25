#!/usr/bin/env python3
"""Decode assets.tar.gz.b64 and extract the PNG assets into the repo root.

Also decodes the roster-sync contact sheet (assets/roster_sync/
contact_sheet.png.b64) when present, so QA can view the identity-gate
comparison without manual base64 work. The Red Metal source avatar stays
as assets/mech_avatar/avatar_source.webp.b64 (provenance, Issue #141);
its derived frames ship inside assets.tar.gz.b64 under assets/red_metal/.
"""

import base64
import io
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_B64 = ROOT / "assets.tar.gz.b64"
CONTACT_SHEET_B64 = ROOT / "assets" / "roster_sync" / "contact_sheet.png.b64"


def main() -> None:
    data = base64.b64decode(ARCHIVE_B64.read_bytes())
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        archive.extractall(ROOT, filter="data")
    if CONTACT_SHEET_B64.is_file():
        CONTACT_SHEET_B64.with_suffix("").write_bytes(
            base64.b64decode(CONTACT_SHEET_B64.read_bytes())
        )
        print("Contact sheet decoded: assets/roster_sync/contact_sheet.png")
    print("Assets extracted. Open project.godot with Godot 4.3+.")


if __name__ == "__main__":
    main()
