# HTTP API

Phase 3. 아래 Phase 2 경로는 그대로입니다.

로컬 서버 기본 주소는 `http://127.0.0.1:8765` 입니다. 인증은 없습니다. 이 주소는 루프백만 엽니다. 다른 PC에서 열지 않습니다.

서버가 켜져 있으면 `http://127.0.0.1:8765/docs` 에 요청 형식이 있습니다. Codex는 아래 CLI를 써도 되고, HTTP를 직접 써도 됩니다.

```text
.venv\Scripts\cinematic.exe --json <명령>
```

`--json` 이면 표준 출력은 JSON만 나옵니다. 실패하면 종료 코드 1이고, 표준 오류에 `detail` 문장이 나옵니다. `lmstudio` 명령은 서버에는 닿았지만 LM Studio가 꺼져 있으면 종료 코드 2입니다.

환경 변수 `CINEMATIC_API` 가 있으면 그 주소를 씁니다. 없으면 `http://127.0.0.1` 와 `CINEMATIC_PORT`(기본 8765)를 붙입니다.

## 작업 시스템

작업은 이름이 있는 단계의 목록입니다. 각 단계가 끝나면 SQLite `checkpoints` 에 그 단계의 상태가 저장됩니다. 프로세스가 죽으면 다음 시작 때 `running` 이던 작업은 `interrupted` 가 됩니다.

- `POST /api/jobs/{id}/resume` 는 실패한, 취소된, 멈춘 작업을 마지막 성공 단계 다음부터 다시 돌립니다.
- `POST /api/jobs/{id}/retry` 는 체크포인트를 지우고 처음부터 다시 돌립니다.
- `POST /api/jobs/{id}/cancel` 은 대기 중이면 바로 취소하고, 실행 중이면 단계 사이에서 멈춥니다. 프레임 뽑기는 프레임 사이에서도 멈춥니다. 이미 뽑힌 프레임은 남고, 이어서 실행하면 그 프레임은 다시 뽑지 않습니다.

진행은 `GET /api/jobs/{id}/events` (SSE)로 보냅니다. 이벤트 이름은 `snapshot`, `log`, `checkpoint`, `status`, `done` 입니다. 15초마다 `: heartbeat` 주석이 갑니다. 작업이 이미 끝났으면 `snapshot` 과 `done` 을 보내고 스트림을 닫습니다. 화면은 이 스트림만 쓰고, 진행을 위해 반복 요청하지 않습니다.

CLI는 `jobs wait <id>` 또는 `replays import --wait` 로 같은 스트림을 읽습니다.

### 지금 실행되는 작업

| type | 하는 일 |
| --- | --- |
| `demo` | 준비 → 중간 저장 → 마무리. 파일을 건드리지 않습니다. `payload.step_delay_ms` 로 단계 사이 대기(밀리초, 0~10000, 기본 400)를 바꿉니다. |
| `replay_import` | 원본 `.mcpr` 을 읽기 전용으로 복사하고, 복사본이 ZIP인지와 `metaData.json` 만 확인합니다. |
| `replaystudio_extract` | 프로젝트 복사본만 ReplayStudio로 읽어 플레이어, 위치, 확인된 사건을 JSON으로 저장합니다. 같은 sha256이면 저장된 결과를 씁니다. `payload.replay_id` 로 복사본을 고릅니다. 복사본이 하나뿐이면 생략할 수 있습니다. `payload.ignore_cache: true` 면 패킷을 다시 읽습니다. |
| `video_import` | 원본 MP4를 읽기 전용으로 복사하고 ffprobe로 길이, 초당 프레임, 해상도를 읽습니다. 시간 맞추기는 시작 차이 0, 배속 1로 만듭니다. 자동 렌더링은 하지 않습니다. |
| `ffmpeg_extract_frames` | 복사본에서 일정 간격으로 JPEG를 뽑고, 영상 시각과 리플레이 시각을 목록에 적습니다. 기본 간격 500밀리초, 최대 640×360, 8장씩 묶습니다. |
| `qwen_analyze_frames` | 그 JPEG와 구간 게임 요약을 LM Studio에 보냅니다. MP4는 보내지 않습니다. `payload.replay_id`가 필요하고, `section_ids`를 생략하면 모든 구간입니다. |

`replay_import` 단계: `stat_source`, `copy_and_hash`, `validate_zip`, `save_record`.

`replaystudio_extract` 단계: `resolve_copy`, `run_extract`, `save_index`. 원본 경로는 명령에 넣지 않습니다. 추출 JSON 설명은 [extraction-format.md](extraction-format.md)에 있습니다.

`video_import` 단계: `stat_source`, `copy_and_hash`, `probe`, `save_record`.

`ffmpeg_extract_frames` 단계: `resolve_video`, `prepare_samples`, `sample_frames`, `save_index`. `prepare_samples` 가 다시 실행되면(처음부터 다시) 뽑힌 프레임을 지웁니다. 이어서 실행하면 `prepare_samples` 는 건너뛰고, `sample_frames` 는 목록에 이미 있는 프레임을 건너뜁니다.

원본 `.mcpr` 과 원본 MP4는 `rb` 로만 엽니다. 복사본은 `data/projects/<프로젝트>/replays/<replay_id>.mcpr` 와 `data/projects/<프로젝트>/videos/<video_id>/source.mp4` 입니다. 실패하면 만들다 만 복사본만 지웁니다.

### AI 분석

- `PUT /api/settings` 에 `lm_studio_model` 을 넣을 수 있습니다. 생략하면 기존 모델 id를 유지합니다. 기본은 `qwen/qwen3-vl-8b` 입니다. 예전 기본값 `qwen/qwen3-vl` 은 다음 시작 때 새 기본값으로 바꿉니다. 분석 작업은 체크포인트에 적힌 id가 아니라, 실행 순간에 저장된 id를 읽습니다.
- `GET /api/lmstudio/status` 는 연결 상태에 `configured_model`, `model_listed`, `model_loaded` 를 더합니다.
- `POST /api/lmstudio/test` 는 저장한 모델에 짧은 문장만 보냅니다. 장면 품질을 재지 않습니다. `{ok, detail, reply}` 를 돌려줍니다.
- `POST /api/projects/{id}/events/refine-job` 는 프레임이 있을 때 기록 사건을 화면과 맞춰 다듬는 작업을 시작합니다. `GET /api/projects/{id}/events/refinement?replay_id=` 가 현재 버전을 보여주고, `POST .../events/refinement/revert` 는 다듬기를 끄고 기록 사건으로 돌아갑니다. `events.jsonl` 은 바꾸지 않습니다. 다듬은 사건이 없으면 `POST .../timeline/segment-job` 이 프레임이 있을 때 나누기 전에 같은 다듬기를 먼저 실행합니다.
- `POST /api/projects/{id}/timeline/segment` body `{"replay_id": "..."}` 는 규칙으로 구간을 나눕니다. 잠긴 구간은 유지합니다. 화면에서 누르는 **사건으로 나누기**는 `POST /api/projects/{id}/timeline/segment-job` 입니다. 이 작업은 게임 기록 후보와 프레임의 화면 변화를 합치고, 애매한 경계만 LM Studio에 확인합니다. 영상이 없거나 모델을 쓸 수 없으면 그 이유를 결과에 적고 가능한 범위만 나눕니다. 가중치는 `GET/PUT /api/settings`의 `segment_event_weight`, `segment_visual_weight`, `segment_min_ms`, `segment_tolerance_ms`, `segment_use_ai`입니다.
- `POST /api/projects/{id}/timeline/reset` 는 그 리플레이의 구간, AI 분석, 경계 제안을 모두 지우고 처음의 `전체` 구간만 다시 만듭니다. 지우기 전에 `section-resets/<replay_id>/vNNN.json` 백업을 남깁니다. 원본 `.mcpr`, 추출 폴더, 영상, 프레임은 건드리지 않습니다. `POST .../timeline/restore` 가 최근 백업을 되돌립니다.
- `POST /api/projects/{id}/analyze` body `{"replay_id", "video_id"?, "section_ids"?}` 는 `qwen_analyze_frames` 작업을 시작합니다.
- `GET /api/projects/{id}/analyses?replay_id=` 는 구간별 최신 분석과 경계 제안입니다.
- `POST /api/boundary-proposals/{id}/accept` 와 `/reject`. 잠긴 구간이나 시간이 어긋난 제안은 적용되지 않습니다.

분석 JSON 스키마는 `backend/cinematic_director/schemas/scene_analysis.schema.json` 입니다. 설명은 [analysis-format.md](analysis-format.md)에 있습니다.

CLI:

```text
cinematic settings set --base-url http://localhost:1234/v1 --model qwen/qwen3-vl-8b
cinematic lm-test
cinematic segment <project> --replay <id>
cinematic analyze <project> --replay <id> --sections all|<id,id> --wait
cinematic proposals list <project> --replay <id>
cinematic proposals accept <proposal_id>
cinematic proposals reject <proposal_id>
```

규칙을 지키려면, 가져오기가 끝난 뒤에는 프로젝트 폴더의 복사본만 읽고 원본은 열지 않는 것이 맞습니다. ReplayMod 패킷 구조, ReplayMod 렌더 메타데이터, LM Studio 필드를 새로 가정하지 않습니다. 프레임 목록 설명은 [frames-format.md](frames-format.md)에 있습니다.

## 엔드포인트

공통 오류 모양:

```json
{"detail": "한국어 문장", "code": "bad_request"}
```

### 서버

- `GET /api/health` → `{"ok": true, "version": "0.4.0", "phase": 3}`
- `GET /api/capabilities` → 실행 가능한 작업과 예약된 작업

### 설정과 LM Studio

- `GET /api/settings`
- `PUT /api/settings` body: `{"lm_studio_base_url": "http://localhost:1234/v1", "lm_studio_api_key": null, "lm_studio_model": "qwen/qwen3-vl-8b"}`

`lm_studio_api_key` 를 생략하면 기존 토큰을 유지합니다. 빈 문자열이면 기본 자리표시자로 되돌립니다. 응답에는 토큰 값이 없고 `api_key_mode` 만 있습니다. `default_placeholder` 는 공식 예시와 같이 `Authorization: Bearer lm-studio` 를 보냅니다. `custom` 은 저장한 토큰을 보냅니다.

- `GET /api/lmstudio/status`

응답에 넣는 LM Studio 필드는 다음뿐입니다.

- `GET {base}/models` 의 `data[].id` ([문서](https://lmstudio.ai/docs/developer/openai-compat/models))
- `GET {root}/api/v1/models` 의 `models[].key`, `display_name`, `type`, `format`, `quantization.name`, `capabilities.vision`, `max_context_length`, `loaded_instances`, `loaded_instances[].config.context_length` ([문서](https://lmstudio.ai/docs/developer/rest/list))

`vision_model_loaded` 는 `capabilities.vision == true` 이고 `loaded_instances` 가 비어 있지 않은 모델이 있을 때만 true입니다. `loaded_context_length` 는 그 모델의 `config.context_length` 가 정수일 때만 채웁니다. 키가 없으면 `context_length_exposed` 는 false이고 숫자를 만들지 않습니다. 연결 실패와 HTTP 오류는 `reachable` 과 `notes` 로 구분합니다. VRAM은 없습니다.

CLI: `cinematic lmstudio`, `cinematic settings get`, `cinematic settings set --base-url http://localhost:1234/v1`

### 폴더 목록

- `GET /api/fs/list?path=C:\Users`

`kind=mcpr`(기본)이면 폴더와 `.mcpr` 만, `kind=mp4` 이면 폴더와 `.mp4` 만 돌려줍니다. 파일 내용은 읽지 않습니다. 쓰기도 하지 않습니다. `path` 를 생략하면 사용자 홈 폴더입니다.

### 프로젝트

- `GET /api/projects`
- `POST /api/projects` body `{"name": "새로운 세계"}` → 201
- `GET /api/projects/{id}`
- `PATCH /api/projects/{id}` body `{"name": "다른 이름"}`
- `DELETE /api/projects/{id}`

삭제는 `data/projects/<id>` 만 지웁니다. 진행 중인 작업이 있으면 거절합니다. 원본 리플레이 경로는 지우지 않습니다.

CLI: `projects list|create|get|rename|delete`

### 리플레이

- `GET /api/projects/{id}/replays`
- `POST /api/projects/{id}/replays` body `{"source_path": "C:\\clips\\take.mcpr"}` → 202, 작업 객체

경로는 서버가 읽습니다. 브라우저 파일 선택기는 전체 경로를 주지 않으므로, 화면의 찾아보기는 이 서버가 폴더를 읽어 절대 경로를 고릅니다. 앞뒤 따옴표는 제거합니다. 확장자는 `.mcpr` 만 받습니다.

저장하는 메타데이터 요약의 키는 파일에 있는 이름 그대로입니다. `mcversion`, `duration`(밀리초), `date`(유닉스 밀리초), `protocol`, `fileFormat`, `fileFormatVersion`, `generator`, `serverName`, `customServerName`, `singleplayer`, `selfId`, `players`. 모르는 키는 `uninterpreted_keys` 에만 적고 `metadata` 원문에 남깁니다. `fileFormatVersion >= 13` 인데 `protocol` 이 없어도 번호를 추측하지 않고 경고만 남깁니다.

CLI:

```text
cinematic replays import <project_id> --file C:\clips\take.mcpr --wait
cinematic replays list <project_id>
```

### 작업

- `GET /api/projects/{id}/jobs`
- `POST /api/projects/{id}/jobs` body `{"type": "demo", "payload": {"step_delay_ms": 0}}` → 202
- `GET /api/jobs/{id}` 로그와 체크포인트 포함. 체크포인트의 내부 state는 응답에 넣지 않습니다.
- `GET /api/jobs/{id}/logs`
- `POST /api/jobs/{id}/resume`
- `POST /api/jobs/{id}/retry`
- `POST /api/jobs/{id}/cancel`
- `GET /api/jobs/{id}/events`

상태 값: `queued`, `running`, `cancel_requested`, `succeeded`, `failed`, `cancelled`, `interrupted`.

CLI: `jobs list|get|logs|resume|retry|cancel|wait|demo`

### 플레이어, 추출, 촬영 구간

촬영 구간 JSON의 `format`은 `ai-cinematic-director.directing`입니다. ReplayMod `timelines.json`이 아닙니다. `notReplayModFormat`은 true입니다.

- `POST /api/projects/{id}/jobs` body `{"type": "replaystudio_extract", "payload": {"replay_id": "<가져오기 id>"}}`
- `GET /api/projects/{id}/players?replay_id=`
- `GET /api/projects/{id}/timeline?replay_id=` 플레이어, t=0 설명, 구간, 리드, 구간별 선택 가능 여부
- `POST /api/projects/{id}/timeline/sections` body `{"replay_id", "start_ms", "end_ms", "label", "lead_player_uuid"}`. 리드를 생략하면, 그 구간에 위치가 있는 경우 녹화한 사람을 넣습니다. 위치가 없는 플레이어를 지정하면 400, `code`는 `no_position`입니다. 일부만 있으면 200이고 `leadWarning`이 있습니다.
- `PATCH /api/timeline/sections/{section_id}` body `{"start_ms", "end_ms", "label", "lead_player_uuid", "clear_lead"}`
- `DELETE /api/timeline/sections/{section_id}`
- `POST /api/timeline/sections/{section_id}/split` body `{"at_ms": null}` 이면 반으로 나눕니다.

CLI:

```text
cinematic extract <project_id> --replay <replay_id> --wait
cinematic players <project_id>
cinematic timeline list <project_id>
cinematic timeline add <project_id> --replay <replay_id> --start-ms 500 --end-ms 1500 --lead <uuid>
cinematic timeline update <section_id> --label 가까운 길
cinematic timeline split <section_id>
cinematic directing export <project_id> --json
```

### 분석 영상, 프레임, 시간 맞추기

영상 파일에 붙은 태그는 `probe.formatTags` 에 그대로 둡니다. 시간 맞추기로 바꾸지 않습니다. `probe.renderMetadata` 는 항상 null입니다.

- `GET /api/projects/{id}/videos`
- `POST /api/projects/{id}/videos` body `{"source_path": "C:\\clips\\analysis.mp4", "replay_id": null}` → 202, 작업
- `GET /api/projects/{id}/videos/{video_id}` 길이, 초당 프레임, 해상도, 시간 맞추기
- `GET /api/projects/{id}/videos/{video_id}/media` 복사본 MP4. 브라우저 재생용입니다.
- `POST /api/projects/{id}/videos/{video_id}/frames` body `{"interval_ms": 500, "max_width": 640, "max_height": 360, "frames_per_chunk": 8}` → 202. `fps` 만 주면 간격으로 바꿉니다. 둘 다 있으면 간격을 씁니다.
- `GET /api/projects/{id}/videos/{video_id}/frames` 프레임 목록. 시간 맞추기를 반영한 `replayTimeMs` 가 들어 있습니다.
- `GET /api/projects/{id}/videos/{video_id}/frames/f_000000.jpg`
- `PUT /api/projects/{id}/videos/{video_id}/mapping`
  - `{"reset": true}` 기본값
  - `{"offset_ms": 1500, "speed": 1}` 숫자
  - `{"points": [{"video_ms": 1000, "replay_ms": 2500}], "speed": 1}` 한 점
  - `{"points": [{"video_ms": 0, "replay_ms": 1000}, {"video_ms": 2000, "replay_ms": 5000}]}` 두 점
- `GET /api/projects/{id}/sync?video_id=&replay_id=&video_time_ms=` 또는 `replay_time_ms=`. 둘 다 주면 400. `window_ms` 기본 1500.

`sync` 응답에는 그 시각의 프레임, 리드 위치, 근처 체력·피격·사망, 그 시각의 구간이 있습니다. 위치는 보간하지 않습니다.

CLI:

```text
cinematic videos import <project_id> --file C:\clips\analysis.mp4 --replay <replay_id> --wait
cinematic videos list <project_id>
cinematic videos probe <project_id> --video <video_id>
cinematic frames extract <project_id> --video <video_id> --interval-ms 500 --wait
cinematic frames manifest <project_id> --video <video_id>
cinematic sync show <project_id> --video <video_id> --video-ms 1500
cinematic sync mark <project_id> --video <video_id> --video-ms 1000 --replay-ms 2500
cinematic sync align <project_id> --video <video_id> --video-a 0 --replay-a 1000 --video-b 2000 --replay-b 5000
cinematic sync set <project_id> --video <video_id> --offset-ms 0 --speed 1
cinematic sync reset <project_id> --video <video_id>
```

FFmpeg가 PATH에 없으면 Windows x64 LGPL 정적 빌드를 `tools/ffmpeg` 에 받습니다. 받는 주소가 거절되면 고정해 둔 2026-07-31 빌드로 다시 받습니다. 둘 다 실패하면 수동 설치 주소가 오류 문장에 있습니다. `tools/` 는 git에 넣지 않습니다.

### 분석용 렌더 리플레이

`timelines.json` 의 `""` 타임라인만 바꿉니다. 모양은 [replay-cinematic-director](https://github.com/Firstund/replay-cinematic-director) 가 게임에서 확인한 시간 경로(linear `timestamp`)와 카메라 경로(catmull-rom, `camera:rotation` / `camera:position`)와 같습니다. 다른 키는 만들지 않습니다. 시간 경로의 `timestamp` 는 경로 시각과 같습니다(1:1).

원본 `.mcpr` 과 `replays/<replay_id>.mcpr` 복사본은 열어서 읽기만 합니다. 새 파일은 `exports/<원래이름>_analysis_follow.mcpr` 입니다.

- `POST /api/projects/{id}/analysis-replays` body `{"replay_id", "distance": 5, "height": 2.5, "interval_ms": 1000}` → 202, 작업 `analysis_replay`
- `GET /api/projects/{id}/analysis-replays`
- `GET /api/projects/{id}/analysis-replays/{export_id}/file` 다운로드

기본은 뒤 5칸, 발 위 2.5칸, 1초마다 키프레임입니다. 위치 기록이 2초 넘게 비거나, 한 번에 멀리 움직이거나, 녹화한 사람의 사망이 있으면 그 구간은 날아가지 않고 1밀리초 안에 다음 위치로 옮깁니다.

CLI:

```text
cinematic analysis-replay create <project_id> --distance 5 --height 2.5 --interval-ms 1000 --wait
cinematic analysis-replay list <project_id>
cinematic analysis-replay download <project_id> --out C:\clips\analysis_follow.mcpr
```

## 데이터 위치

기본 데이터 폴더는 저장소의 `data/` 입니다. `CINEMATIC_DATA_DIR` 로 바꿀 수 있습니다.

- `data/app.sqlite` 프로젝트, 리플레이 기록, 작업, 체크포인트, 로그, LM Studio 설정, 추출 요약, 촬영 구간, 영상, 시간 맞추기
- `data/projects/<id>/replays/<replay_id>.mcpr` 복사본
- `data/projects/<id>/extractions/<sha256>-<추출기버전>/` 추출 JSON. 원본 `.mcpr` 은 여기 없습니다.
- `data/projects/<id>/videos/<video_id>/source.mp4` 분석 영상 복사본
- `data/projects/<id>/videos/<video_id>/time_mapping.json` 시간 맞추기
- `data/projects/<id>/videos/<video_id>/frames/` 프레임과 `manifest.json`. 원본 MP4는 여기 없습니다.
- `data/projects/<id>/exports/<이름>_analysis_follow.mcpr` 카메라만 넣은 분석용 리플레이. 원본과 소스 복사본은 여기 없습니다.

SQLite 파일과 복사본은 git에 넣지 않습니다.
