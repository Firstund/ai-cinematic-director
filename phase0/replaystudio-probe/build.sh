#!/usr/bin/env bash
# ReplayStudio(고정 커밋) + minecraft-data(고정 커밋) 를 받아 빌드하고 Probe.java 를 컴파일합니다.
# 필요: git, curl, JDK 17+ (javac). ReplayStudio 빌드에는 JDK 8 툴체인이 필요해서 없으면 Temurin 8 을 받습니다.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="${WORK:-$HERE/.work}"
RS_COMMIT=a2e312635cd305d0dd57218b810c6088b59c18b0      # 2026-10-11 "Add support for MC 26.3"
MCD_COMMIT=00cce56d0312a2d2d667a1a276e0a445fadc382c     # PrismarineJS/minecraft-data
mkdir -p "$WORK"; cd "$WORK"
if [ ! -d ReplayStudio ]; then git clone -q https://github.com/ReplayMod/ReplayStudio.git; fi
git -C ReplayStudio checkout -q "$RS_COMMIT"
if [ ! -d minecraft-data ]; then
  git clone -q --filter=blob:none --sparse https://github.com/PrismarineJS/minecraft-data.git
  git -C minecraft-data sparse-checkout set --no-cone /data/dataPaths.json /data/pc/1.21.1/ /data/pc/1.20.5/
fi
git -C minecraft-data checkout -q "$MCD_COMMIT"
JDK8="${JDK8:-$(ls -d "$WORK"/jdk8*/ 2>/dev/null | head -1 || true)}"
if [ -z "$JDK8" ]; then
  curl -sSL -o jdk8.tgz "https://api.adoptium.net/v3/binary/latest/8/ga/linux/x64/jdk/hotspot/normal/eclipse"
  tar xzf jdk8.tgz && rm jdk8.tgz; JDK8="$(ls -d "$WORK"/jdk8*/ | head -1)"
fi
(cd ReplayStudio && ./gradlew --no-daemon -q -Porg.gradle.java.installations.paths="$JDK8" jar -x test)
cat > cp.gradle <<'G'
allprojects { tasks.register('printCp') { doLast { println "CP=" + configurations.runtimeClasspath.files.join(':') } } }
G
CP="$(cd ReplayStudio && ./gradlew --no-daemon -q -Porg.gradle.java.installations.paths="$JDK8" -I ../cp.gradle printCp | grep '^CP=' | cut -c4-)"
GUAVA="$(find ~/.gradle/caches/modules-2 -name guava-17.0.jar | head -1)"   # 런타임에 relocate 안 된 guava 가 필요
echo "$WORK/ReplayStudio/build/libs/ReplayStudio-master-SNAPSHOT.jar:$CP:$GUAVA" > "$WORK/cp.txt"
mkdir -p "$WORK/classes"
javac -nowarn -cp "$(cat "$WORK/cp.txt")" -d "$WORK/classes" "$HERE/src/probe/Probe.java"
echo "built. classpath: $WORK/cp.txt"
