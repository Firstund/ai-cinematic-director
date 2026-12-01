#!/usr/bin/env bash
# Developer build. Users do not run this: extractor/dist is already in the repo.
# ReplayStudio stays unmodified. JDK 8 is only needed to compile ReplayStudio.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
PROBE="$ROOT/phase0/replaystudio-probe"
WORK="${WORK:-$PROBE/.work}"
bash "$PROBE/build.sh"
CP="$(cat "$WORK/cp.txt")"
mkdir -p "$HERE/build/classes" "$HERE/dist/libs"
javac -nowarn -encoding UTF-8 -cp "$CP" -d "$HERE/build/classes" "$HERE/src/extract/Extract.java"
jar cfe "$HERE/dist/cinematic-extract.jar" extract.Extract -C "$HERE/build/classes" .
rm -rf "$HERE/dist/libs"
mkdir -p "$HERE/dist/libs"
IFS=':' read -r -a JARS <<<"$CP"
for jar in "${JARS[@]}"; do
  [ -f "$jar" ] || continue
  cp "$jar" "$HERE/dist/libs/$(basename "$jar")"
done
echo "extractor/dist ready"
