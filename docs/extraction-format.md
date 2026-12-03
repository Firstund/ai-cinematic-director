# 추출 JSON과 촬영 구간 JSON

이 형식은 **이 프로그램의 형식**입니다. ReplayMod의 `timelines.json`이나 `.mcpr` 안 형식이 아닙니다. 추출은 원본을 바꾸지 않고, 프로젝트 폴더의 복사본만 읽습니다.

ReplayStudio 커밋 `a2e312635cd305d0dd57218b810c6088b59c18b0`. 엔티티 이름표는 minecraft-data `pc/1.20.5/entities.json`(1.21.1이 이 표를 가리킴), 소리 이름표는 `pc/1.21.1/sounds.json`, 커밋 `00cce56d0312a2d2d667a1a276e0a445fadc382c`.

수동으로 필드를 읽는 패킷은 프로토콜 767(1.21–1.21.1)에서만 읽습니다. Phase 0에서 이 리플레이를 오류 0건으로 읽은 배치와 같습니다. 다른 프로토콜이면 그 항목은 빠지고, 빠진 이유를 적습니다.

## 파일이 있는 곳

`data/projects/<프로젝트>/extractions/<sha256>-1/`

| 파일 | 내용 |
| --- | --- |
| `manifest.json` | 형식 이름, 해시, 길이, t=0 개수, 녹화한 사람, 사건 개수 |
| `players.json` | 플레이어 이름, UUID, 엔티티 번호, 재생 중 위치·머리 샘플 |
| `entities.jsonl` | 엔티티 생성/삭제, 타입 번호, 바닐라 이름 또는 이름 없음 |
| `tracks.jsonl` | t>0 위치 샘플. 머리 각도는 플레이어만 |
| `events.jsonl` | t>0 사건만. t=0 사건은 개수만 `manifest.json`에 있습니다 |

같은 복사본을 다시 추출하면 이 폴더를 그대로 씁니다. 추출기 버전이 바뀌면 폴더 이름이 바뀌어 다시 읽습니다.

## 플레이어

- 녹화한 사람: Login Success의 이름과 UUID. 엔티티 번호는 Play 로그인(Join Game)의 `entityId`. 스폰 패킷 UUID가 같으면 `join_game+spawn_uuid`로 적습니다.
- 다른 플레이어: Player Info에 이름이 있는 항목. 엔티티 번호는 같은 UUID의 스폰 패킷. 스폰이 없으면 엔티티 번호는 비어 있고, 위치 구간도 없습니다.
- 이름은 패킷에 있는 그대로입니다. 없으면 `null`이고 지어내지 않습니다.
- 모드 엔티티 타입 번호는 `typeName: null`, `typeNameSource: "unnamed"`입니다. 싱글플레이에는 레지스트리 동기화가 없어 이름을 알 수 없습니다.

## 시간

`t=0` 패킷은 초기 상태입니다. 재생 중 사건으로 세지 않고, 위치 구간에도 넣지 않습니다. 개수와 마지막 좌표만 남깁니다. 이 묶음이 새로 녹화한 전투 리플레이에도 있는지는 **아직 확인하지 않았습니다.**

위치 구간은 t>0 위치 샘플만 씁니다. 샘플 간격이 2초를 넘으면 줄을 나눕니다. 이 2초는 화면에 묶기 위한 기준이고 리플레이 필드가 아닙니다 (`grouping: "inferred_gap"`).

## 사건

재생 중(t>0)만 `events.jsonl`에 본문을 둡니다.

| 종류 | 기록 | 이름 |
| --- | --- | --- |
| 체력 | `set_health`. 녹화한 사람의 체력, 허기, 포화도 | 패킷 값 그대로 |
| 사망 | `player_combat_kill`의 플레이어 번호 | 사망 메시지 NBT는 읽지 않음 |
| 애니메이션 | `animate`의 엔티티 번호와 애니메이션 번호 | 번호를 공격으로 바꿔 부르지 않음 |
| 피격 | `hurt_animation`(엔티티, yaw), `damage_event`(대상, 피해 종류 번호, 원인 번호) | 원인 엔티티는 `0`이면 없음, 그 외에는 번호+1이라는 프로토콜 규칙으로 한 번 뺀 값을 같이 적음 |
| 소리 | 패킷에 문자열이 있으면 그 문자열. 번호면 sounds.json | 번호는 전송된 varint 그대로가 sounds.json id (Phase 0). 표에 없으면 `unnamed` |
| 블록 | 좌표와 블록 상태 번호 | 블록 이름은 만들지 않음 (`blockName: "not_decoded"`) |

## 영상으로 다듬은 사건

`events.jsonl` 은 기록만으로 뽑은 첫 결과이고 다시 쓰지 않습니다. 프레임이 생긴 뒤의 다듬기는 `event-refinements/<replay_id>/vNNN.json` 에 버전으로 쌓이고, `current.json` 이 지금 쓰는 버전을 가리킵니다. 되돌리면 `current.json` 의 version 만 비웁니다.

각 사건의 `provenance` 는 `record`, `visual`, `ai` 조합입니다. `confidence` 와 `reason` 이 있고, 화면으로 시각을 옮겼으면 `t` 가 기록 시각 `tRecord` 와 다를 수 있습니다. 이 판단은 64x36 색·밝기·프레임 차이와, 애매한 항목에 대한 모델 응답입니다. 장면의 의미를 맞췄다는 뜻은 아닙니다.

## 촬영 구간

`GET /api/projects/{id}/timeline` 이 돌려주는 JSON입니다.

- `format`은 `ai-cinematic-director.directing`
- `notReplayModFormat`은 true
- `sections[]`는 시작·끝 밀리초, 이름, 리드 플레이어 UUID, `leadCoverage`(`full` / `partial` / `none`)
- `kind`는 규칙이 정한 종류(`combat`, `chase`, `flee`, `encounter`, `build`, `explore`, `rest`, `unknown`)이거나 비어 있습니다. `source`는 `default`, `rule`, `user`입니다. `locked`가 참이면 다시 나눠도 그 구간을 바꾸지 않습니다. `evidence.items`는 추출 파일의 줄 번호나 위치 기록입니다. 없는 사건은 넣지 않습니다. `leadWhy`는 리드 점수의 이유입니다.
- 기본 리드는 녹화한 사람입니다. 그 구간에 위치 샘플이 하나도 없으면 API가 리드 변경을 거절합니다 (`code: no_position`). 일부만 있으면 저장은 되고 `leadWarning`이 붙습니다.

CLI:

```text
cinematic directing export <project_id> --replay <replay_id> --json
cinematic timeline list <project_id>
cinematic timeline add <project_id> --replay <id> --start-ms 500 --end-ms 1500 --lead <uuid>
cinematic players <project_id>
```
