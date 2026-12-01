"""Build a tiny zip that only claims to be a .mcpr for import tests.

This is not a real ReplayMod recording. The packet stream is not included.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

# Keys match ReplayStudio ReplayMetaData field names. Values mirror the Phase 0
# summary of one real 1.21.1 file, but this zip is synthetic.
SAMPLE_METADATA = {
    "singleplayer": True,
    "serverName": "새로운 세계",
    "customServerName": "새로운 세계",
    "duration": 9809,
    "date": 1795887006816,
    "mcversion": "1.21.1",
    "fileFormat": "MCPR",
    "fileFormatVersion": 14,
    "protocol": 767,
    "generator": "ReplayMod v1.21-2.6.28",
    "selfId": -1,
    "players": [],
}


def write_mcpr(
    path: Path,
    metadata: dict | None = None,
    raw_metadata: bytes | None = None,
    metadata_name: str = "metaData.json",
    include_metadata: bool = True,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("readme.txt", "synthetic phase 1 fixture, not a recording")
        if include_metadata:
            if raw_metadata is None:
                payload = json.dumps(SAMPLE_METADATA if metadata is None else metadata, ensure_ascii=False).encode()
            else:
                payload = raw_metadata
            archive.writestr(metadata_name, payload)
    return path
