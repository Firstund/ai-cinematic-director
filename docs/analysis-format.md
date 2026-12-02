# 사건 분석 JSON

이 형식은 **이 프로그램의 형식**입니다. ReplayMod 형식이 아닙니다. 원본 `.mcpr`에는 쓰지 않습니다.

스키마 파일:

- `backend/cinematic_director/schemas/scene_analysis.schema.json` — 구간 종합
- `backend/cinematic_director/schemas/chunk_observation.schema.json` — 프레임 묶음 관찰

응답은 `jsonschema`로 검사합니다. 틀리면 같은 입력을 한 번 더 보내고, 그래도 틀리면 `status: failed`로 남깁니다. 필드를 골라 고치지 않습니다.

저장 위치:

- SQLite `scene_analyses` (버전, 모델 id, 프롬프트 버전 `phase3-v1`, 입력 해시, 시각)
- `data/projects/<프로젝트>/analysis/<구간>/v001.json`

입력 해시가 같으면 그 버전을 다시 씁니다. 해시에는 구간 시각, 리드, 프레임 파일 크기와 시각, 이웃 구간 요약, 모델 id, 프롬프트 버전, 스키마 내용이 들어갑니다.

모델에 보내는 것:

- JPEG 프레임. 각 이미지 앞에 `영상 시각 = 리플레이 시각` 문장
- 리드, 근처 엔티티, 피격·사망, 이동, 이전·다음 구간을 짧게 적은 글
- MP4는 보내지 않습니다. Phase 0에서 거절되었습니다.

컨텍스트는 서버가 `loaded_instances[].config.context_length`를 알려주면 그 값, 없으면 Phase 0의 8192입니다. 8프레임은 그때 약 970 입력 토큰이었습니다. 한 요청의 프레임은 최대 8장이고, 긴 구간은 여러 번으로 나눕니다.

`event_type`은 `combat`, `chase`, `flee`, `encounter`, `build`, `explore`, `rest`, `interaction`, `pickup`, `unknown`입니다. 규칙 분할은 앞의 여섯 가지와 `unknown`만 만듭니다. `interaction`과 `pickup`은 추출 데이터로 확정할 수 없어, 모델이 말하면 경고만 붙입니다.

경계 제안 `split`, `merge_next`, `trim`은 제안으로 저장됩니다. 시각이 리플레이 안이고 순서가 맞으며 다른 구간과 겹치지 않을 때만 적용할 수 있습니다. 잠긴 구간은 적용되지 않습니다.
