"""ReplayStudio probe 결과(tracks.json)와 기존 Python 파서(rmc.mcpr.extract_player_track)를 같은 복사본에서 비교합니다.

usage: python3 compare_tracks.py <copy.mcpr> <replaystudio_out_dir> <path/to/replay-cinematic-director/scripts>
원본은 열지 않습니다. 복사본 zip에서 recording.tmcpr 을 메모리로만 읽습니다.
"""
import json, sys, time, zipfile, bisect
sys.path.insert(0, sys.argv[3])
from rmc import mcpr  # noqa: E402

copy, rs_dir = sys.argv[1], sys.argv[2]
t0 = time.time()
with zipfile.ZipFile(copy) as zf:
    data = zf.read("recording.tmcpr")
    meta = json.loads(zf.read("metaData.json"))
track = mcpr.extract_player_track(data)
py_s = time.time() - t0

rs_tracks = json.load(open(f"{rs_dir}/tracks.json"))
eid = track.entity_ids[0]
rs = rs_tracks[str(eid)]
rs_pos = [p for p in rs if p[7] != "headlook"]
rs_head = [p for p in rs if p[7] in ("headlook", "spawn")]

def at(seq, t, key):
    ts = [s[0] for s in seq]
    k = bisect.bisect_right(ts, t) - 1
    return key(seq[max(k, 0)])

maxd = 0.0
for tt in range(0, meta["duration"] + 1, 50):
    a = at(track.positions, tt, lambda p: p[1:4])
    b = at(rs_pos, tt, lambda p: p[1:4])
    d = sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5
    maxd = max(maxd, d)
maxyaw = 0.0
for tt in range(0, meta["duration"] + 1, 50):
    a = at(track.head_yaw, tt, lambda p: p[1])
    b = at(rs_head, tt, lambda p: p[6])
    d = abs(((a - b) + 180) % 360 - 180)
    maxyaw = max(maxyaw, d)
out = {
    "python_seconds": round(py_s, 2),
    "player": track.summary(),
    "python_position_events": len(track.positions),
    "replaystudio_position_events": len(rs_pos),
    "python_head_yaw_events": len(track.head_yaw),
    "replaystudio_head_yaw_events": len(rs_head),
    "max_position_diff_blocks_0_to_duration_step50ms": round(maxd, 6),
    "max_head_yaw_diff_deg": round(maxyaw, 6),
}
print(json.dumps(out, ensure_ascii=False, indent=1))
