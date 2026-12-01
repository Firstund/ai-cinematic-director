"""Stand-in for the Java extractor. Tests use this so they do not need a replay."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    source = Path(args.input)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    fail = os.environ.get("CINEMATIC_EXTRACT_FAIL_FILE")
    if fail and Path(fail).exists():
        print("forced failure", file=sys.stderr)
        return 1
    trace = os.environ.get("CINEMATIC_EXTRACT_TRACE")
    if trace:
        path = Path(trace)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(str(source.resolve()) + "\n")
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    print(json.dumps({"event": "progress", "packets": 30, "packetTimeMs": 0}), flush=True)
    print(json.dumps({"event": "progress", "packets": 40, "packetTimeMs": 1500}), flush=True)
    recorder = "68f1d16f-498b-493a-9611-fb4e04d223b2"
    other = "11111111-1111-1111-1111-111111111111"
    manifest = {
        "format": "ai-cinematic-director.extraction",
        "formatVersion": 1,
        "notReplayModFormat": True,
        "extractorVersion": "1",
        "inputSha256": sha,
        "errorCount": 0,
        "meta": {"durationMs": 9809, "mcVersion": "1.21.1", "rawProtocol": 767, "viewDistance": 30},
        "timeModel": {
            "durationMs": 9809,
            "packetsTotal": 40,
            "packetsAtT0": 30,
            "packetsAfterT0": 10,
            "lastPacketTimeMs": 9809,
            "t0IsInitialState": True,
            "note": "시각 0(t=0)에 찍힌 패킷은 재생 중 사건이 아닙니다.",
            "unverified": "이 t=0 묶음이 새로 녹화한 전투 리플레이에도 있는지는 아직 확인하지 않았습니다.",
        },
        "counts": {
            "entities": 2,
            "moddedEntitiesUnnamed": 1,
            "gameplay": {
                "health": 2,
                "death": 0,
                "combat": 0,
                "animation": 0,
                "hurtAnimation": 0,
                "damageEvent": 0,
                "sound": 1,
                "blockChange": 1,
            },
            "initialState": {
                "health": 4,
                "death": 1,
                "combat": 2,
                "animation": 3,
                "hurtAnimation": 1,
                "damageEvent": 2,
                "sound": 5,
                "blockChange": 6,
            },
        },
        "recorder": {"name": "sune5", "uuid": recorder, "entityId": 157, "entityIdSource": "join_game"},
    }
    players = {
        "format": "ai-cinematic-director.players",
        "formatVersion": 1,
        "notReplayModFormat": True,
        "players": [
            {
                "role": "recorder",
                "name": "sune5",
                "uuid": recorder,
                "entityId": 157,
                "entityIdSource": "join_game",
                "nameRecorded": True,
                "positionSamples": [
                    {"t": 500, "x": 1, "y": 70, "z": 2, "yaw": 0, "pitch": 0, "headYaw": 1, "source": "EntityPosition"},
                    {"t": 1500, "x": 2, "y": 70, "z": 2, "yaw": 10, "pitch": 0, "headYaw": 12, "source": "EntityPosition"},
                    {"t": 4000, "x": 3, "y": 70, "z": 4, "yaw": 20, "pitch": 1, "headYaw": 20, "source": "EntityTeleport"},
                    {"t": 8000, "x": 4, "y": 70, "z": 5, "yaw": 30, "pitch": 0, "headYaw": 30, "source": "PlayerPositionRotation"},
                ],
                "headSamples": [{"t": 1500, "headYaw": 12, "source": "EntityHeadLook"}],
                "initialState": {
                    "positionSampleCount": 4,
                    "headSampleCount": 2,
                    "lastPosition": {"t": 0, "x": 0, "y": 70, "z": 0, "yaw": 0, "pitch": 0, "headYaw": 0},
                },
            },
            {
                "role": "other",
                "name": "afar",
                "uuid": other,
                "entityId": None,
                "entityIdSource": None,
                "nameRecorded": True,
                "positionSamples": [],
                "headSamples": [],
                "initialState": {"positionSampleCount": 0, "headSampleCount": 0, "lastPosition": None},
            },
        ],
    }
    (output / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (output / "players.json").write_text(json.dumps(players), encoding="utf-8")
    (output / "entities.jsonl").write_text("", encoding="utf-8")
    (output / "tracks.jsonl").write_text("", encoding="utf-8")
    (output / "events.jsonl").write_text("", encoding="utf-8")
    print(json.dumps({"event": "done", "packets": 40, "errors": 0, "players": 2}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
