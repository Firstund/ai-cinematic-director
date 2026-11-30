#!/usr/bin/env bash
# usage: run.sh <원본.mcpr> <출력폴더>
# 원본은 절대 열지 않습니다: 먼저 출력폴더에 읽기 전용 복사본을 만들고 그 복사본만 읽습니다. 앞뒤 sha256 을 비교합니다.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; WORK="${WORK:-$HERE/.work}"
SRC="$1"; OUT="$2"; mkdir -p "$OUT"
BEFORE="$(sha256sum "$SRC" | cut -d' ' -f1)"
COPY="$OUT/input-copy.mcpr"; cp "$SRC" "$COPY"; chmod a-w "$COPY"
java -Xmx4g -cp "$WORK/classes:$(cat "$WORK/cp.txt")" probe.Probe "$COPY" "$OUT" \
  "$WORK/minecraft-data/data/pc/1.20.5/entities.json" "$WORK/minecraft-data/data/pc/1.21.1/sounds.json" > "$OUT/stdout.txt" 2> "$OUT/stderr.txt"
AFTER="$(sha256sum "$SRC" | cut -d' ' -f1)"
[ "$BEFORE" = "$AFTER" ] && echo "원본 sha256 변화 없음: $AFTER" || { echo "원본 해시가 바뀌었습니다!"; exit 1; }
echo "출력: $OUT/summary.json entities.json tracks.json events.json"
