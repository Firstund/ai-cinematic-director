# 프레임 목록과 시간 맞추기

이 형식은 **이 프로그램의 형식**입니다. ReplayMod 렌더 메타데이터가 아닙니다. 확인된 ReplayMod 렌더 시간 형식이 없어서, 파일에 붙은 태그는 읽더라도 시간으로 해석하지 않습니다.

Phase 0에서 LM Studio(0.4.29, `qwen/qwen3-vl` Q4_K_M, 컨텍스트 8192)는 MP4 입력을 거절했습니다. 이미지 8장과 시각을 한 요청으로 보내면 입력 토큰이 약 970이었고 JSON 사건 목록이 나왔습니다. Phase 3는 이 묶음을 보내고, MP4는 보내지 않습니다. 이 단계에서는 모델을 호출하지 않습니다.

## 시간 식

```text
replay_time_ms = round(video_time_ms * speed + offset_ms)
```

기본값은 `offsetMs = 0`, `speed = 1` 입니다. 영상이 리플레이 0초에 시작하거나 1배속이라고 가정하지 않습니다.

- `method: "default"` 기본값
- `method: "offset"` 점 하나. 배속은 1이고 시작만 밀립니다. `offsetMs = replayMs - videoMs`
- `method: "two_point"` 점 둘. `speed = (replayB - replayA) / (videoB - videoA)`, `offsetMs = replayA - videoA * speed`
- `method: "manual"` 시작 차이와 배속을 숫자로 넣은 경우

배속은 0.05배에서 20배입니다. 시작 차이는 하루(86,400,000밀리초)를 넘지 않습니다.

파일: `data/projects/<프로젝트>/videos/<video_id>/time_mapping.json`

`format` 은 `ai-cinematic-director.time-mapping` 이고 `notReplayModFormat` 은 true입니다.

## 파일이 있는 곳

`data/projects/<프로젝트>/videos/<video_id>/`

| 파일 | 내용 |
| --- | --- |
| `source.mp4` | 원본을 그대로 복사한 분석 영상. 원본은 수정하지 않습니다. |
| `time_mapping.json` | 위의 시간 식 |
| `frames/manifest.json` | 프레임 목록 |
| `frames/f_000000.jpg` | 0번 프레임. 번호는 샘플 순서입니다. |

## 프레임 목록

`format` 은 `ai-cinematic-director.frames` 입니다.

- `sampling.intervalMs` 기본 500. `videoTimeMs` 는 0, 500, 1000처럼 간격마다 더한 샘플 시각입니다. 영상 길이보다 작은 시각만 있습니다.
- `sampling.timestampSource` 는 `sample_clock` 입니다. 이 시각은 요청한 샘플 시각이고, 디코더 PTS를 ReplayMod 시간으로 읽은 값이 아닙니다.
- `sampling.maxWidth` / `maxHeight` 기본 640×360. 원본보다 키우지 않습니다.
- `chunking.framesPerChunk` 기본 8. `overlapFrames` 는 0입니다. Phase 3가 겹침이 필요하면 프레임 목록으로 다시 묶으면 됩니다.
- `chunking.phase0` 은 위에서 적은 970토큰 측정입니다.
- `frames[].replayTimeMs` 는 지금 저장된 시간 맞추기로 다시 계산합니다. 시간 맞추기를 바꾸면 그림 파일은 그대로 두고 이 숫자만 바꿉니다.
- `complete` 가 false이면 아직 뽑는 중입니다. 이미 있는 프레임은 작업을 이어서 실행할 때 다시 뽑지 않습니다.

한 묶음(`chunks[]`)은 Phase 3가 한 번 요청에 넣을 단위입니다.

## 같은 시각 조회

`GET /api/projects/<id>/sync?video_id=&video_time_ms=` 또는 `replay_time_ms=`

응답 `format` 은 `ai-cinematic-director.sync-lookup` 입니다.

- `videoTimeMs`, `replayTimeMs` 는 위 식으로 맞춘 같은 순간입니다.
- `frame` 은 그 영상 시각과 가장 가까운 샘플입니다.
- `position` 은 리드 플레이어의, 그 리플레이 시각 이전 마지막 위치 샘플입니다. 사이를 보간하지 않습니다. t=0 초기 위치는 재생 중 위치로 쓰지 않습니다.
- `events` 는 그 시각 앞뒤 `eventWindowMs`(기본 1500) 안의 체력, 사망, 피격 애니메이션, 피해, 전투 상태입니다. 체력 패킷은 녹화한 사람의 값입니다.
- `section` 은 그 리플레이 시각이 들어 있는 촬영 구간입니다.
