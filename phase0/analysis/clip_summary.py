"""ReplayStudio probe 출력(entities/tracks/events.json)에서 '클립 구간(0<t<=duration)'에 실제로 일어난 것만 요약합니다.

t=0 에 찍힌 패킷은 녹화 시작 시점의 초기 상태(청크, 엔티티, 그리고 이 파일에선 그 이전 기록까지)라서
'이 구간에서 일어난 사건'과 구분해야 합니다.
usage: python3 clip_summary.py <probe_out_dir> <player_entity_id> [radius]
"""
import json, sys, math, bisect, collections
d, pid = sys.argv[1], sys.argv[2]
radius = float(sys.argv[3]) if len(sys.argv) > 3 else 32.0
summary = json.load(open(f"{d}/summary.json"))
dur = summary["metaData"]["durationMs"]
ents = {str(e["id"]): e for e in json.load(open(f"{d}/entities.json"))}
tracks = json.load(open(f"{d}/tracks.json"))
ev = json.load(open(f"{d}/events.json"))

def pos_at(tr, t):
    pts = [p for p in tr if p[7] != "headlook"]
    if not pts or pts[0][0] > t:
        return None
    k = bisect.bisect_right([p[0] for p in pts], t) - 1
    return pts[k][1:4]

ptr = tracks[pid]
def alive(e, t):
    return e["spawnT"] >= 0 and e["spawnT"] <= t and (e["despawnT"] < 0 or e["despawnT"] < e["spawnT"] or e["despawnT"] > t)

near = collections.Counter(); near_ids = {}
for eid, e in ents.items():
    if eid == pid or e["typeName"] == "NO_SPAWN_SEEN":
        continue
    best = None
    for t in range(0, dur + 1, 250):
        if not alive(e, t):
            continue
        a, b = pos_at(tracks[eid], t), pos_at(ptr, t)
        if a and b:
            dd = math.dist(a, b)
            best = dd if best is None else min(best, dd)
    if best is not None and best <= radius:
        near[e["typeName"]] += 1
        near_ids[eid] = {"type": e["typeName"], "minDist": round(best, 1),
                         "movingInClip": sum(1 for p in tracks[eid] if 0 < p[0] <= dur and p[7] != "headlook")}

in_clip = lambda xs, key=lambda x: x["t"]: [x for x in xs if 0 < key(x) <= dur]
out = {
    "durationMs": dur,
    "radiusBlocks": radius,
    "entitiesWithin_radius_of_player_during_clip_byType": dict(near.most_common()),
    "nearEntities": dict(sorted(near_ids.items(), key=lambda kv: kv[1]["minDist"])),
    "spawnsInClip": collections.Counter(e["typeName"] for e in ents.values() if 0 < e["spawnT"] <= dur),
    "despawnsInClip": sum(1 for e in ents.values() if 0 < e["despawnT"] <= dur),
    "eventsInClip": collections.Counter(x["kind"] for x in in_clip(ev["events"])),
    "eventsAtT0": collections.Counter(x["kind"] for x in ev["events"] if x["t"] == 0),
    "soundsInClip": len(in_clip(ev["sounds"])),
    "blockChangesInClip": len(in_clip(ev["blockChanges"], key=lambda b: b[0])),
    "healthInClip": [h for h in ev["health"] if 0 < h[0] <= dur],
    "explosions": len(ev["explosions"]),
}
print(json.dumps(out, ensure_ascii=False, indent=1, default=dict))
