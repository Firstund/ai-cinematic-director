# Phase 0 — 리플레이 데이터 검증 (ReplayStudio vs 기존 Python 파서)

[← Phase 0 목차](../README.md)

검증일: 2026-12-01 (KST). 대상: `2026_11_29_01_59_12_1.mcpr`
(MC 1.21.1, 프로토콜 767, ReplayMod v1.21-2.6.28, 9,809 ms, 싱글 월드 "새로운 세계", 플레이어 sune5 / entity 157, 모드 91개).
원본은 열지 않고 복사본만 읽었으며, 작업 전후 원본 sha256 `664e6e06…7dac77` 이 같은 것을 확인했습니다.

## 결론

**ReplayStudio는 1.21.1 리플레이를 문제없이 읽습니다.**
- 메타데이터, 마커, 모드 목록을 읽었고, 패킷 1,105,100개를 오류 0건으로 끝까지 읽었습니다. 처리에는 약 6.5초가 걸렸습니다.
- 모든 패킷 ID가 ViaVersion 매핑으로 이름까지 확인됩니다.
- 청크 3,544개를 모두 블록 단위까지 디코드했습니다(실패 0건, 섹션 24개 = Y -64~320).
- ReplayMod가 엔티티 따라가기 미리보기에 쓰는 `EntityPositionTracker`도 그대로 동작합니다.
- sune5의 위치와 머리 방향은 기존 Python 파서와 사실상 같습니다. 위치 차이는 최대 0.0007블록, 머리 yaw 차이는 최대 0.0005°입니다.

한계도 있습니다.
- ReplayStudio의 `PacketType` 목록은 일부러 빠짐없이 만들지 않았습니다(소스 주석에 명시). 그래서 `DAMAGE_EVENT`와 `HURT_ANIMATION` 등은 `UnknownPlay`로 나옵니다.
- 엔티티 상태, 애니메이션, 사운드, 폭발, 엔티티 메타데이터는 패킷 종류만 알려 주고 필드를 읽는 함수는 없습니다.
- 그래서 이 필드들은 [minecraft-data `pc/1.21.1/protocol.json`](https://github.com/PrismarineJS/minecraft-data/blob/00cce56d0312a2d2d667a1a276e0a445fadc382c/data/pc/1.21.1/protocol.json)의 필드 정의대로 몇 줄씩 직접 읽었습니다.
- 패킷 ID는 ReplayStudio에 포함된 ViaVersion의 `ClientboundPackets1_21` enum에서 가져왔고, minecraft-data의 ID와 일치하는 것도 확인했습니다. 추측한 ID는 없습니다.

**Phase 2 권장**: 추출 엔진은 ReplayStudio(Java CLI → JSON)로 합니다. FastAPI는 이 CLI를 서브프로세스로 부릅니다.
기존 Python 파서는 녹화한 플레이어 한 명의 위치와 머리 방향만 읽습니다. 이 범위에서는 정확하고 이미 Codex 스킬에서 검증됐으므로 STEP 05 이후에는 그대로 둡니다. 다만 다른 엔티티, 사건, 지형으로 넓히는 일은 ReplayStudio 쪽에서 합니다.

## 이 리플레이에서 나온 것

- 엔티티 5,214개를 추적했습니다(같은 ID 재사용 포함).
- 타입별로는 zombie 989, skeleton 910, item 655, bat 581, spider 403, glow_squid 303, squid 207, falling_block 144, experience_orb 76, enderman 67, sheep 31, villager 22, wolf 17, witch 14, zombie_villager 13, item_frame 13, cat 11, chicken 11, cow 10, pig 10 등이 나왔고, 플레이어는 1입니다.
- **모드 엔티티 타입 ID 18종**(#196~#374, 696개)은 이름을 알 수 없습니다. 싱글플레이라 레지스트리 동기화 패킷이 녹화되지 않았습니다.
- 사건 종류별 개수입니다.
  - entity_status 6,263
  - animation 2,569
  - damage_event 338
  - hurt_animation 8
  - 아이템 줍기 586
  - 전투 시작과 종료 각 2
  - 플레이어 사망 1
  - 블록 변경 1,379
  - 블록 부수기 진행 7,510
  - 사운드 3,569
  - 체력 갱신 154
  - 폭발 0
- **주의: 패킷의 약 99%(1,093,690개)가 t=0에 찍혀 있습니다.** 실제로 0 < t ≤ 9,809 구간에 있는 패킷은 11,410개뿐입니다.
  - t=0에는 초기 청크와 엔티티 상태 말고도 damage_event 338, 사망 1 같은 사건이 몰려 있습니다. 녹화 이전 기록이 시작 시점에 한꺼번에 들어간 것으로 보입니다. 원인은 확인하지 못했습니다.
  - Phase 2에서는 **t=0 묶음을 "초기 상태"로만 취급하고 사건으로 세지 않아야** 합니다. 새로 녹화한 리플레이에서도 같은지 확인이 필요합니다.
- 클립 구간(0 < t ≤ 9.8초)에서 실제로 일어난 것은 다음과 같습니다.
  - entity_status 33
  - 아이템 줍기 4
  - 위치가 있는 사운드 20(대부분 block.grass.step)
  - 블록 변경 22
  - 체력 갱신 2
  - 새로 나타난 엔티티 35, 사라진 엔티티 36
- 플레이어 32블록 안에는 villager 4, item 4, iron_golem 1, cat 1, pig 1이 있었습니다([`results/2026_11_29_01_59_12_1/clip_summary.json`](../results/2026_11_29_01_59_12_1/clip_summary.json)). 전투 장면은 없는 클립입니다.

## 데이터 항목 분류

| 항목 | 분류 | 근거 / 비고 |
|---|---|---|
| 파일명, 길이, MC 버전, 프로토콜, 날짜, 생성기, 모드 목록, 마커 | **직접 기록** | `metaData.json`, `mods.json`, `markers.json` (ReplayStudio `ZipReplayFile`) |
| 플레이어 이름, UUID | **직접 기록** | Login Success, Player Info. `metaData.players`는 비어 있음 |
| 기존 카메라 타임라인 | **직접 기록** | `timelines.json` |
| 차원, 높이 범위, 시야 거리 | **직접 기록** | Join Game + config 레지스트리 (`minecraft:overworld`, minY -64, 높이 384) |
| 엔티티 생성(ID, UUID, 타입 번호, 위치) | **직접 기록** | ADD_ENTITY / ADD_EXPERIENCE_ORB |
| 엔티티 타입 이름 (바닐라) | **추론 가능** | 타입 번호를 minecraft-data `pc/1.20.5/entities.json`(1.21.1이 참조)으로 변환. player=128 확인 |
| 엔티티 타입 이름 (모드) | **없음** | 싱글플레이에서는 레지스트리 동기화가 녹화되지 않음. 같은 모드팩에서 레지스트리를 따로 덤프해야 함 |
| 엔티티별 위치, 회전 트랙 | **직접 기록** | 상대 이동(1/4096), 텔레포트, 회전, 머리 회전. 패킷 사이는 보간해야 함(추론) |
| 몸통 yaw | **없음** | 머리 yaw와 이동 회전만 있음. 게임의 따라가기는 몸통 기준이라 급회전에서 차이가 남 |
| 등장, 퇴장 시각 | **직접 기록** | ADD_ENTITY / REMOVE_ENTITIES. 단, 퇴장 이유(사망, 시야 밖, 언로드)는 없음. 사망은 entity_status나 damage에서 추론 |
| 휘두르기 등 애니메이션 | **직접 기록** | ANIMATE (entity, animation 번호) |
| 피격 | **직접 기록** | DAMAGE_EVENT(대상, 피해 종류 ID, 원인 엔티티, 직접 엔티티), HURT_ANIMATION, ENTITY_EVENT. 피해량은 없음 |
| 다른 엔티티의 체력 | **기록됨, 아직 미해독** | SET_ENTITY_DATA(메타데이터) 안에 있음. ReplayStudio에 읽는 함수가 없어 직접 해독해야 함 |
| 녹화한 플레이어의 체력, 허기 | **직접 기록** | SET_HEALTH |
| 전투 시작/종료, 플레이어 사망 | **직접 기록** | PLAYER_COMBAT_* (녹화한 플레이어만) |
| 사운드 (서버가 보낸 것) | **직접 기록** | SOUND / SOUND_ENTITY. 바닐라 이름은 minecraft-data `sounds.json`으로 변환(전송 값 = id). 모드 사운드 번호(>1611)는 이름 없음 |
| 녹화한 플레이어 자신의 발소리, 공격음 등 | **없음** | 클라이언트가 직접 내는 소리라 서버가 보내지 않음. 움직임에서 추론만 가능 |
| 블록 변경 | **직접 기록** | BLOCK_UPDATE, SECTION_BLOCKS_UPDATE (ReplayStudio `PacketBlockChange`). 블록 상태 ID를 이름으로 바꾸려면 blocks.json 상태 범위가 필요하고, 모드 블록 상태는 이름 없음 |
| 블록 부수기 진행 | **직접 기록** | BLOCK_DESTRUCTION |
| 폭발 | **직접 기록 (이 파일엔 0건)** | EXPLODE (위치, 반경, 영향받은 블록 수) |
| 청크/지형 | **직접 기록, 완전 해독** | `PacketChunkData.read` 3,544/3,544 성공. 블록 엔티티 1,797. 가림, 충돌 검사의 재료 |
| 시간, 날씨 | **직접 기록** | SET_TIME, GAME_EVENT |
| 장비, 손에 든 아이템 | **직접 기록** | SET_EQUIPMENT (해독은 아직 안 함) |
| 모드 전용 사건 | **기록됨, 형식 불명** | CUSTOM_PAYLOAD 채널(예: `bettercombat:attack_animation`, `spell_engine:spell_animation`, `dummmmmmy:s2c_damage_number`). 모드마다 형식이 달라 미해독 |
| 누가 누구를 노리는지(AI 타깃), 장면의 의미 | **없음 → 추론** | 사건, 거리, 방향 데이터와 영상 AI(Qwen3-VL)를 결합해야 함 |

## 실행 방법

```bash
cd phase0/replaystudio-probe
./build.sh                       # ReplayStudio(a2e3126)와 minecraft-data(00cce56)를 받아 빌드. JDK 8 툴체인 자동 다운로드
./run.sh <원본.mcpr> <출력폴더>    # 복사본만 읽음. summary.json, entities.json, tracks.json, events.json
python3 ../analysis/clip_summary.py <출력폴더> 157 32             # 클립 구간 사건만 요약
python3 ../python-compare/compare_tracks.py <출력폴더>/input-copy.mcpr <출력폴더> <replay-cinematic-director/scripts>
```

`tracks.json`의 각 점은 `[t, x, y, z, yaw, pitch, headYaw, 출처]` 형식입니다.

## ReplayStudio 기본 정보
- 라이선스: **LGPL-3.0 이상**(일부 옛 코드는 LGPL 호환 legacy 라이선스). 라이브러리로 링크해 쓰는 우리 코드는 라이선스 제약이 적습니다. ReplayStudio 자체를 고치면 그 수정분은 LGPL로 공개해야 합니다.
- 지원 버전: 최신 커밋(2026-10-11)이 MC 26.3까지 지원합니다. 1.21~1.21.1(767)은 `ProtocolVersion.v1_21`입니다.
- 빌드: Gradle 8.8 래퍼, **JDK 8 툴체인 필수**(Java 21만 있으면 실패). 의존성은 jitpack, ViaVersion 저장소, Essential 저장소에서 받습니다.
- 런타임 주의 1: relocate되지 않은 `guava 17`이 클래스패스에 필요합니다(없으면 `NoClassDefFoundError`).
- 런타임 주의 2: 시작할 때 ViaVersion이 `Protocol1_12_2To1_13` 로딩 오류를 SEVERE 로그로 남깁니다. 1.21.1 읽기에는 영향이 없습니다.
- `ZipReplayFile`은 출력 경로 옆에 `.cache`와 `.tmp` 폴더를 만들 수 있습니다. 그래서 출력 파일을 입력과 다른 경로(`scratch-never-saved.mcpr`)로 주고 `save()`는 절대 부르지 않습니다.
