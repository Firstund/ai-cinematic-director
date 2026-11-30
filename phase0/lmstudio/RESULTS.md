# Phase 0 LM Studio + Qwen3-VL 결과지

테스트가 끝나면 이 파일을 채워 보내 주세요. 각 칸은 `통과` / `실패` / `해당 없음` 중 하나와, 메모를 적으면 됩니다.

스크립트가 남긴 JSON은 `phase0/lmstudio/results/` 안에 있습니다. 숫자(토큰/초, HTTP 상태, 컨텍스트 길이)는 그 파일을 보고 옮겨 적어도 됩니다.

VRAM은 API가 알려주지 않습니다. **작업 관리자 → 성능 → GPU(RX 7900 GRE) → 전용 GPU 메모리** 값을 직접 적어 주세요.

---

## 환경

| 항목 | 값 |
| --- | --- |
| 날짜 (Asia/Seoul) | |
| Windows 버전 | |
| LM Studio 버전 (Help 또는 Settings에서) | |
| 고른 런타임 이름 (예: Vulkan / ROCm / 기타. `lms runtime ls` 목록을 그대로) | |
| 목록에 보인 런타임 전부 | |
| 모델 이름 (`lms ls` 또는 01번 출력) | |
| 파일 형식 (GGUF / MLX / 기타) | |
| 양자화 (예: Q4_K_M) | |
| mmproj를 같이 받았는지 | 예 / 아니오 / 모름 |
| 로드 시 GPU Offload | |
| 로드 시 Flash Attention | On / Off / 모름 |
| 로드한 컨텍스트 길이 (01번 `loaded_context_length` 또는 로드 화면) | |
| 모델 카드의 최대 컨텍스트 (01번 `max_context_length`) | |
| 서버 주소 (기본 `http://localhost:1234/v1`) | |
| 인증을 켰는지 | 예 / 아니오 |
| Python 버전 (`python --version`) | |
| FFmpeg 버전 (`ffmpeg -version` 첫 줄) | |

### GPU가 일했는지

모델을 로드한 뒤, 이미지 테스트를 돌리는 동안:

- 작업 관리자 GPU 사용률 (대략):
- 전용 GPU 메모리, 모델 로드 전:
- 전용 GPU 메모리, 모델 로드 직후:
- 전용 GPU 메모리, 테스트 중 가장 높았을 때:
- GPU가 거의 안 움직이면 어떤 런타임으로 다시 시도했는지:

---

## 검사 항목

### 1. 서버 연결 및 모델 목록 (`01_list_models.py`)

- 결과: 통과 / 실패
- `GET /v1/models` HTTP 상태:
- `GET /api/v1/models` HTTP 상태:
- 비전(`capabilities.vision`)이 true인 모델이 보였는지:
- 메모:

### 2. 이미지 한 장 (`02_single_image.py`)

- 결과: 통과 / 실패
- OpenAI 호환 `/v1/chat/completions` (`image_url`): 통과 / 실패, HTTP 상태, 소요 시간(초):
- REST `/api/v1/chat` (`type=image`): 통과 / 실패, HTTP 상태, 소요 시간(초):
- `stats.tokens_per_second` (REST 응답에 있으면):
- `stats.time_to_first_token_seconds` (있으면):
- 모델이 색깔을 대충이라도 맞췄는지:
- 이때 VRAM:
- 메모:

### 3. 한 요청에 이미지 여러 장 (`03_multi_image.py`)

- 결과: 통과 / 실패
- OpenAI 호환: 통과 / 실패, HTTP 상태, 소요 시간:
- REST: 통과 / 실패, HTTP 상태, 소요 시간, `tokens_per_second`:
- 두 이미지의 색깔 차이를 알아봤는지:
- 이때 VRAM:
- 메모:

### 4. MP4 직접 입력 (`04_mp4_direct.py`) — 문서상 실패가 기본 예상

LM Studio 공식 API 문서에는 video/MP4 입력 필드가 없습니다. **거절되면 정상(문서와 일치)** 입니다.

- 검사 자체는 끝났는지: 예 / 아니오
- MP4가 실제로 받아들여져 영상 설명이 나왔는지: 예 / 아니오 (예라면 예상 밖이니 응답을 붙여 주세요)
- [A] `type=video_url` HTTP 상태와 짧은 결과:
- [B] `image_url`에 MP4 HTTP 상태와 짧은 결과:
- [C] REST `type=video` HTTP 상태와 짧은 결과:
- 메모:

### 5. 구조화 JSON (`05_structured_json.py`)

- 결과: 통과 / 실패
- `response_format.json_schema` 를 서버가 받아들였는지 (HTTP 200인지):
- `choices[0].message.content` 가 JSON으로 파싱됐는지:
- `events` 배열 스키마를 지켰는지:
- 사용한 모델이 4B이면, 공식 문서에 “7B 미만은 안 될 수 있다”고 적혀 있습니다. 그 경우인지:
- 소요 시간:
- 메모 (실패했다면 원문 일부):

### 6. 타임스탬프 프레임 시퀀스 (`06_frames_timeline.py`)

- 결과: 통과 / 실패
- 쓴 영상 파일 (샘플 MP4 / 직접 넣은 파일):
- 추출 fps:
- 보낸 프레임 수:
- OpenAI 호환 + (선택) `response_format` : JSON 파싱 성공 여부, HTTP 상태, 소요 시간:
- REST `/api/v1/chat`: JSON 파싱 성공 여부, `tokens_per_second`, `input_tokens`, 소요 시간:
- 나온 사건 목록이 시간 순서와 맞는지 (샘플이면 빨강→초록→파랑→노랑):
- 이때 VRAM:
- 메모:

---

## 한줄 정리

- 8B 4비트 GGUF를 이 PC에서 쓸 수 있었는지:
- 못 썼다면 4B로 내려갔는지, 그 이유는:
- GPU 가속이 실제로 됐는지 (Vulkan / ROCm / 모르겠음):
- MP4 직접 입력: 안 됨 (예상대로) / 됨 (예상 밖)
- 프레임 시퀀스로 사건 JSON을 받을 수 있었는지:
- 다음에 막힌 지점, 또는 더 확인하고 싶은 것:

에러 창이나 터미널 출력이 있으면 이 아래에 붙여 주세요.

```
(여기에 붙여 넣기)
```
