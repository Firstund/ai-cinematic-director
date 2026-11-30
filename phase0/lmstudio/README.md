# Phase 0 — LM Studio + Qwen3-VL 확인 가이드

이 폴더는 기획서 4.3절에 적힌 항목을 **사용자 PC에서 직접 확인**하기 위한 안내와 작은 Python 스크립트입니다.

대상 PC는 Windows, CPU는 Ryzen 5 7600, GPU는 **AMD Radeon RX 7900 GRE (VRAM 16GB)** 입니다. NVIDIA / CUDA는 쓰지 않습니다.

전문 개발자가 아니어도 따라갈 수 있게 썼습니다. 명령은 복사해서 붙여 넣으면 됩니다. 잘 모르겠거나 에러 창이 뜨면, 그 문구를 그대로 남겨 두면 다음 단계에서 같이 보면 됩니다.

확인이 끝나면 같은 폴더의 [RESULTS.md](RESULTS.md)를 채워 보내 주세요.

---

## 이 키트가 확인하는 것

기획서 4.3과 같습니다.

1. LM Studio 설치, Qwen3-VL 찾기 (먼저 8B 4비트, 안 되면 4B)
2. AMD GPU 오프로드 (Vulkan / ROCm llama.cpp 런타임)
3. 로컬 서버 `http://localhost:1234/v1` 켜기, 모델 목록 읽기
4. 이미지 한 장 입력
5. 한 요청에 이미지 여러 장 입력
6. MP4 직접 입력 (문서상으로는 안 될 가능성이 높습니다. 스크립트가 그대로 시도하고 결과를 기록합니다)
7. 구조화된 JSON 출력 (`response_format` / `json_schema`)
8. 컨텍스트 길이와 VRAM 실측
9. FFmpeg로 프레임을 뽑아 시간과 함께 보내고, JSON 사건 목록이 나오는지 검사

아래 사실과 API 필드명은 공식 문서에서 확인한 것만 적었습니다. 확실하지 않은 부분은 **미확인**으로 표시했습니다.

---

## 0. 미리 알아둘 것

- **Windows에서는 GGUF(llama.cpp)를 씁니다.** LM Studio 문서에 따르면 llama.cpp(GGUF)는 Mac / Windows / Linux에서 되고, **MLX는 Apple Silicon Mac 전용**입니다. ([LM Studio 앱 문서](https://lmstudio.ai/docs/app)) Discover에서 받을 때 MLX 4bit가 보이면 고르지 마세요.
- **기본 서버 주소는 `http://localhost:1234` 입니다.** OpenAI 호환 API의 base URL은 `http://localhost:1234/v1` 입니다. ([OpenAI 호환 문서](https://lmstudio.ai/docs/developer/openai-compat), [서버 문서](https://lmstudio.ai/docs/developer/core/server)) 포트는 [서버 설정](https://lmstudio.ai/docs/developer/core/server/settings)에서 바꿀 수 있습니다. 바꿨으면 아래 `.env`도 맞추세요.
- **기본 설정에서는 API 인증이 필요 없습니다.** 서버 설정에서 “Require Authentication”을 켠 경우에만 토큰이 필요합니다. ([인증 문서](https://lmstudio.ai/docs/developer/core/authentication), LM Studio 0.4.0 이상) 공식 Python 예시는 인증이 꺼져 있을 때 `api_key="lm-studio"` 를 넣습니다. 이 스크립트도 같은 값을 기본으로 씁니다.
- **Qwen3-VL 모델 자체는 영상을 이해하도록 만들어졌습니다.** 공식 README와 모델 카드에 비디오 입력(`type: "video"`)이 있습니다. ([Qwen3-VL GitHub](https://github.com/QwenLM/Qwen3-VL), [Qwen/Qwen3-VL-8B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct)) 다만 **LM Studio의 공개 API 문서에는 영상/MP4 입력 필드가 없습니다.** Chat Completions는 “text and images”로 설명되고, REST `/api/v1/chat` 입력 타입은 `text`와 `image`만 적혀 있습니다. 공식 SDK가 지원한다고 적은 이미지 형식은 JPEG, PNG, WebP입니다. 그래서 **MP4를 파일 그대로 넣는 테스트는 실패하는 쪽이 문서와 맞습니다.** 그때는 프레임을 뽑아 보내는 방식(테스트 06)을 쓰면 됩니다.
- **토큰/초 숫자는 OpenAI 호환 `/v1/chat/completions` 문서에 없습니다.** LM Studio REST `POST /api/v1/chat` 응답의 `stats.tokens_per_second` 가 공식 문서에 있는 값입니다. ([Chat 문서](https://lmstudio.ai/docs/developer/rest/chat)) 스크립트는 이 값을 기록하고, OpenAI 쪽 `usage` 칸이 있으면 있는 그대로만 적습니다. 없는 필드를 만들어 내지 않습니다.
- **VRAM 사용량은 API가 돌려주지 않습니다.** 작업 관리자에서 직접 보고 RESULTS.md에 적어야 합니다.

---

## 1. 설치할 것

### 1) AMD 그래픽 드라이버

[AMD Software: Adrenalin Edition](https://www.amd.com/en/products/software/adrenalin.html)을 최신으로 맞추세요. AMD의 LM Studio 플레이북도 이 순서를 먼저 안내합니다. ([AMD AI Playbooks — Running and Serving LLMs with LM Studio](https://developer.amd.com/playbooks/lmstudio-rocm-llms/))

RX 7900 GRE는 **별도 VRAM 16GB**가 있는 그래픽카드입니다. Adrenalin의 “Variable Graphics Memory” / BIOS UMA 설정은 메모리를 GPU와 나눠 쓰는 APU용 안내입니다. 이 카드에는 적용하지 마세요.

### 2) LM Studio

1. [https://lmstudio.ai/download](https://lmstudio.ai/download) 에서 Windows용 설치 파일을 받아 설치합니다.
2. 설치 후 **LM Studio를 한 번 실행**하세요. 그래야 `lms` 명령이 준비됩니다. (AMD 플레이북, [lms CLI 문서](https://lmstudio.ai/docs/cli))
3. 터미널(PowerShell 또는 명령 프롬프트)을 **새로 연 다음** 아래를 실행합니다.

```powershell
lms --help
```

안 되면 LM Studio를 한 번 더 실행하고, 터미널을 닫았다가 다시 열어 보세요. 그래도 안 되면 공식 안내대로 아래를 한 뒤 터미널을 다시 엽니다.

```powershell
npx lmstudio install-cli
```

([구조화 출력 문서의 CLI 설치 안내](https://lmstudio.ai/docs/developer/openai-compat/structured-output))

### 3) Python 3.10 이상

[https://www.python.org/downloads/](https://www.python.org/downloads/) 에서 Windows용 Python을 설치합니다. 설치 화면에서 **“Add python.exe to PATH”** 를 꼭 체크하세요.

새 터미널에서:

```powershell
python --version
```

3.10보다 낮은 버전이 나오면 알려 주세요. 이 스크립트는 추가로 pip 패키지를 설치하지 않습니다.

### 4) FFmpeg

프레임 추출과 샘플 MP4 만들기에 필요합니다. [https://ffmpeg.org/download.html](https://ffmpeg.org/download.html) 에서 Windows 빌드를 받아 PATH에 넣습니다. (예: `C:\ffmpeg\bin`)

새 터미널에서:

```powershell
ffmpeg -version
```

---

## 2. AMD 런타임 고르기 (Vulkan / ROCm)

LM Studio는 추론 엔진을 **런타임**으로 바꿔 끼울 수 있습니다. Windows / Linux에서는 `Ctrl + Shift + R` 로 런타임 관리 창을 엽니다. ([앱 문서](https://lmstudio.ai/docs/app))

명령으로도 됩니다. ([lms runtime 문서](https://lmstudio.ai/docs/cli/runtime/runtime))

```powershell
lms runtime ls
lms runtime get
lms runtime select
```

AMD의 공식 플레이북은 이렇게 적습니다.

> “LM Studio offers both Vulkan and AMD ROCm software backends (called runtimes) for AMD users.”
>
> 런타임 바꾸기: `Ctrl + Shift + R`, 또는 Discover 탭 → Runtime → Runtime Selections 드롭다운.
>
> ([AMD AI Playbooks](https://developer.amd.com/playbooks/lmstudio-rocm-llms/))

**RX 7900 GRE에서 어떤 런타임이 실제로 목록에 있는지는 PC에서 확인해야 합니다. 여기에서는 단정하지 않습니다.**

알고 있는 것과 미확인인 것:

- AMD의 llama.cpp + ROCm 문서와 호환 목록에는 **RX 7900 GRE (gfx1100)** 가 Windows 11 대상으로 들어 있습니다. 이는 AMD 쪽 스택 이야기이고, **지금 설치한 LM Studio 빌드가 그 카드를 위한 ROCm 런타임을 꼭 넣어 준다는 뜻은 아닙니다.** ([ROCm llama.cpp 문서](https://rocm.docs.amd.com/projects/ai-ecosystem/en/latest/inference/llamacpp.html))
- LM Studio 0.3.17 릴리즈 노트는 Windows ROCm을 **Strix Halo (AMD Ryzen AI PRO 300 시리즈)** 지원으로 적었습니다. ([0.3.17 블로그](https://lmstudio.ai/blog/lmstudio-v0.3.17)) 7900 GRE(RDNA3 외장 카드)가 그 목록에 포함되는지는 **미확인**입니다.
- 그래서 순서는 이렇게 하세요.
  1. `lms runtime ls` 또는 `Ctrl + Shift + R` 에서 목록을 본다.
  2. **ROCm(AMD) 런타임이 있으면** 그걸 고르고, 모델을 로드한 뒤 작업 관리자에서 GPU 사용량과 전용 메모리가 오르는지 본다.
  3. 목록에 없거나, 로드가 실패하거나, GPU가 거의 안 쓰이면 **Vulkan** 런타임으로 바꿔 같은 테스트를 한다.
  4. RESULTS.md에 어떤 런타임이 보였는지, 어떤 것을 골랐는지, GPU가 일했는지 적는다.

CUDA 런타임은 이 PC에 해당하지 않습니다.

---

## 3. Qwen3-VL 모델 받기 (8B 4비트 먼저, 안 되면 4B)

### 받을 것

Windows에서는 **GGUF** 를 받습니다. LM Studio 커뮤니티가 올려 둔 파일이 아래에 있습니다.

| 우선순위 | 저장소 | 4비트 파일 (확인일: 2026-12-01) | 비전용 mmproj |
| --- | --- | --- | --- |
| 1 (먼저) | [lmstudio-community/Qwen3-VL-8B-Instruct-GGUF](https://huggingface.co/lmstudio-community/Qwen3-VL-8B-Instruct-GGUF) | `Qwen3-VL-8B-Instruct-Q4_K_M.gguf` (5.03 GB) | `mmproj-Qwen3-VL-8B-Instruct-F16.gguf` (1.16 GB) |
| 2 (대체) | [lmstudio-community/Qwen3-VL-4B-Instruct-GGUF](https://huggingface.co/lmstudio-community/Qwen3-VL-4B-Instruct-GGUF) | `Qwen3-VL-4B-Instruct-Q4_K_M.gguf` (2.5 GB) | `mmproj-Qwen3-VL-4B-Instruct-F16.gguf` (836 MB) |

LM Studio 모델 페이지에도 Qwen3-VL-8B / 4B가 있고, 능력으로 **Vision Input** 이 적혀 있으며, 소스로 GGUF와 MLX가 같이 나옵니다. ([qwen/qwen3-vl-8b](https://lmstudio.ai/models/qwen/qwen3-vl-8b), [qwen/qwen3-vl](https://www.lmstudio.ai/models/qwen3-vl)) Windows에서는 **GGUF / Q4_K_M** 을 고르세요.

원본 모델 카드(파인튜닝 전 가중치)는 [Qwen/Qwen3-VL-8B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct) 입니다. 여기에는 네이티브 컨텍스트 256K(확장 시 1M), 영상 이해 능력이 적혀 있습니다. **16GB VRAM에 256K를 그대로 넣을 수 있는지는 별개입니다.** 실제로 얼마를 로드하는지는 아래 로드 설정과 `/api/v1/models` 값으로 확인합니다.

### LM Studio에서 받는 방법

1. `Ctrl + Shift + M` 또는 왼쪽 **Discover**(돋보기)를 엽니다. (AMD 플레이북과 동일한 단축키)
2. `Qwen3-VL-8B` 또는 `Qwen3-VL-8B-Instruct-GGUF` 로 검색합니다.
3. **GGUF**, 양자화는 **Q4_K_M** (4비트)을 고릅니다. MLX는 고르지 않습니다.
4. 다운로드가 끝나면 비전 모델에 필요한 **mmproj** 도 함께 받아졌는지 확인합니다. 채팅 창에서 이미지를 첨부할 수 없거나, 스크립트 02가 바로 실패하면 mmproj가 빠진 경우가 많습니다. Discover에서 같은 모델의 mmproj를 받거나, 위 Hugging Face 파일 두 개를 함께 받으면 됩니다.
   - mmproj를 LM Studio가 항상 자동으로 붙여 주는지는 공식 문서에서 단정하지 못했습니다. **미확인**이니, 안 되면 수동으로 같이 받아 주세요.

8B를 로드하다가 메모리 부족이 나면 같은 방식으로 **4B Q4_K_M** 으로 내려가면 됩니다.

명령으로 받으려면, 설치되어 있는 이름 규칙을 먼저 검색해 보세요.

```powershell
lms get --help
```

공식 이미지 입력 문서는 예시로 `lms get qwen2-vl-2b-instruct` 를 씁니다. ([Python 이미지 입력](https://lmstudio.ai/docs/python/llm-prediction/image-input)) Qwen3-VL의 정확한 `lms get` 키는 앱 버전에 따라 다를 수 있으니, Discover에서 받은 뒤 `lms ls` 로 이름을 확인하는 편이 안전합니다.

```powershell
lms ls
```

---

## 4. 모델 로드 (GPU 오프로드, 컨텍스트)

AMD 플레이북 권장값(로드 화면에서 **Show advanced settings** 를 켠 상태):

- **GPU Offload**: 최대 (maximum)
- **Flash Attention**: On
- **Context Length**: 플레이북 예시는 4096 (더 큰 모델 기준). 이 PC에서는 먼저 4096 또는 8192로 시작해 보고, VRAM 여유가 있으면 늘리세요.
- Remember settings 를 체크한 뒤 Load Model

명령으로 할 때: ([lms load 문서](https://lmstudio.ai/docs/cli/local-models/load))

```powershell
lms ls
lms load --estimate-only "<모델키>" --gpu max --context-length 8192
lms load "<모델키>" --gpu max --context-length 8192
lms ps
```

- `--gpu max` : 가능한 레이어를 모두 GPU로 올립니다. 값은 `0`–`1`, `off`, `max` 입니다.
- `--context-length` : 생성할 때 모델이 볼 토큰 수입니다.
- `--estimate-only` : 실제로 로드하지 않고 메모리 추정만 봅니다. 추정값에는 컨텍스트, Flash Attention, 비전 모델 여부가 반영된다고 문서에 적혀 있습니다.

로드가 끝나면 작업 관리자를 엽니다.

1. `Ctrl + Shift + Esc`
2. **성능** 탭 → **GPU** (RX 7900 GRE)
3. **전용 GPU 메모리** (Dedicated GPU memory) 값을 적어 둡니다. 이 값이 VRAM입니다.
4. GPU 사용률이 거의 0이면 런타임이 GPU를 안 타고 있을 수 있습니다. 런타임을 다시 확인하세요.

`lms ps` 는 로드된 모델과 파일 크기 등을 보여 줍니다. 여기서 나오는 Size는 **파일 크기**이고, 작업 관리자의 VRAM과 같다는 보장은 문서에 없습니다. ([lms ps](https://lmstudio.ai/docs/cli/local-models/ps))

---

## 5. 로컬 서버 켜기

1. LM Studio 왼쪽 **Developer** 탭 (또는 `Ctrl + 2`)
2. 위쪽 **Status** 스위치를 켜서 서버를 시작합니다. ([서버 문서](https://lmstudio.ai/docs/developer/core/server))
3. 주소가 `http://localhost:1234` 또는 `http://127.0.0.1:1234` 인지 확인합니다. (AMD 플레이북: “typically at http://127.0.0.1:1234”)
4. 이 확인 작업만 할 때는 “Serve on Local Network”를 켜지 않아도 됩니다.

명령:

```powershell
lms server start
lms server status
```

브라우저나 터미널에서 모델 목록이 오는지 볼 수 있습니다. ([모델 목록](https://lmstudio.ai/docs/developer/openai-compat/models))

```powershell
curl http://localhost:1234/v1/models
```

PowerShell에서는 `curl` 이 다른 명령일 수 있습니다. 안 되면:

```powershell
Invoke-RestMethod http://localhost:1234/v1/models
```

인증을 켰다면 헤더에 토큰이 필요하고, 스크립트 `.env` 의 `LM_STUDIO_API_KEY` 도 같게 맞추세요.

---

## 6. 이 키트 받고 실행하기

GitHub에서 이 저장소를 받은 뒤, `phase0/lmstudio` 폴더로 들어갑니다.

```powershell
cd path\to\ai-cinematic-director\phase0\lmstudio
python scripts\make_samples.py
python scripts\run_all.py
```

한 단계씩 보고 싶으면 아래 **실행 순서**대로 하나씩 돌리세요. 모델 이름을 지정하려면:

```powershell
python scripts\run_all.py --model "여기에 lms ls 에서 본 이름"
```

또는 `env.example` 을 `.env` 로 복사해 `LM_STUDIO_MODEL` 을 적습니다.

이미 가지고 있는 마인크래프트 분석용 MP4가 있으면 06번(그리고 04번)에 넣을 수 있습니다.

```powershell
python scripts\run_all.py --video "C:\경로\분석영상.mp4" --fps 2
```

샘플 영상이 없어도 됩니다. `make_samples.py` 가 색깔이 바뀌는 4초짜리 작은 MP4와 PNG를 만듭니다.

각 스크립트는 `results\` 아래에 JSON을 남깁니다. 그 숫자와 메시지를 [RESULTS.md](RESULTS.md)에 옮겨 적으면 됩니다.

---

## 7. 스크립트 실행 순서

| 순서 | 명령 | 하는 일 | 문서 기준 예상 |
| --- | --- | --- | --- |
| 0 | `python scripts\make_samples.py` | 빨간/초록/파란 PNG와 샘플 MP4 생성 | FFmpeg가 있으면 성공해야 합니다 |
| 1 | `python scripts\01_list_models.py` | 서버 연결, `/v1/models` 와 `/api/v1/models` 목록, 로드된 컨텍스트 길이 | 서버와 모델이 있으면 성공 |
| 2 | `python scripts\02_single_image.py` | 이미지 한 장 설명 (OpenAI 호환 `image_url` + REST `type=image`) | 비전 GGUF + mmproj가 있으면 성공해야 합니다 |
| 3 | `python scripts\03_multi_image.py` | 한 요청에 이미지 두 장 | 되는 쪽이 맞고, 실패하면 그 HTTP 응답을 기록 |
| 4 | `python scripts\04_mp4_direct.py` | 문서에 없는 방식으로 MP4를 직접 넣어 봄 | **실패(거절)가 문서와 일치하는 결과입니다.** 예기치 않게 성공하면 RESULTS에 꼭 적으세요 |
| 5 | `python scripts\05_structured_json.py` | `response_format.type=json_schema` 로 JSON 받기 | 8B는 될 가능성이 있습니다. **4B(7B 미만)는 공식 문서에도 안 될 수 있다고 적혀 있습니다** |
| 6 | `python scripts\06_frames_timeline.py` | FFmpeg로 N fps 프레임 추출 → `Frame 001: 00:00:00.000` 라벨과 함께 순서대로 전송 → JSON 사건 목록 검사 | MP4 직접 입력의 대체 경로. 프레임이 많으면 VRAM이 부족할 수 있어 기본은 최대 8장입니다 |

한 번에:

```powershell
python scripts\run_all.py
```

---

## 8. 결과가 이렇게 나오면 정상입니다

**실패가 예상되는 항목 (문서 기준):**

- **04 MP4 직접 입력**: LM Studio API 문서에 video/MP4 필드가 없습니다. 거절되거나 영상을 설명하지 못하면, 설치가 잘못된 것이 아니라 문서와 같은 결과입니다. 이후에는 06 프레임 방식을 쓰면 됩니다.
- **05 구조화 JSON, 4B 모델**: “Not all models are capable of structured output, particularly LLMs below 7B parameters.” ([구조화 출력 문서](https://lmstudio.ai/docs/developer/openai-compat/structured-output))
- **ROCm 런타임**: 목록에 없거나 7900 GRE에서 로드가 안 될 수 있습니다. 그때는 Vulkan으로 확인합니다.
- **8B + 긴 컨텍스트 + 프레임 여러 장**: 파일 크기만 보면 8B Q4 + mmproj는 약 6.2GB이지만, 컨텍스트와 이미지 토큰이 올라가면 16GB를 넘을 수 있습니다. 실제 사용량은 측정 전제입니다. 부족하면 컨텍스트를 줄이거나, `--max-frames` 를 줄이거나, 4B로 내려가세요.

**성공해야 하는 항목 (모델과 서버가 준비된 뒤):**

- 01 서버 연결 및 모델 목록
- 02 단일 이미지 (적어도 두 경로 중 하나)
- 06 프레임 시퀀스 → JSON (이미지를 여러 장 보낼 수 있고, 응답이 JSON으로 파싱되면 통과)

03 여러 이미지는 공식 SDK/REST가 이미지 배열을 받도록 적혀 있어 되는 쪽이 맞지만, OpenAI 호환 경로에서 몇 장까지 되는지는 실측입니다.

---

## 9. 출처 (확인한 공식 문서)

- LM Studio 앱, GGUF vs MLX, 런타임 단축키: https://lmstudio.ai/docs/app
- 시스템 요구사항: https://lmstudio.ai/docs/app/system-requirements
- 로컬 서버: https://lmstudio.ai/docs/developer/core/server
- 서버 설정(포트, 인증 스위치): https://lmstudio.ai/docs/developer/core/server/settings
- 인증: https://lmstudio.ai/docs/developer/core/authentication
- OpenAI 호환 개요 (Chat Completions: text and images, 예시 포트 1234): https://lmstudio.ai/docs/developer/openai-compat
- Chat Completions 파라미터: https://lmstudio.ai/docs/developer/openai-compat/chat-completions
- 모델 목록 `GET /v1/models`: https://lmstudio.ai/docs/developer/openai-compat/models
- 구조화 출력 `response_format.json_schema`: https://lmstudio.ai/docs/developer/openai-compat/structured-output
- REST 채팅 (이미지 `type=image`, `data_url`, `stats.tokens_per_second`): https://lmstudio.ai/docs/developer/rest/chat
- REST 모델 목록 (vision, context_length, format): https://lmstudio.ai/docs/developer/rest/list
- 모델 로드 API (`context_length`, `flash_attention`, `offload_kv_cache_to_gpu`): https://lmstudio.ai/docs/developer/rest/load
- Python 이미지 입력 (JPEG/PNG/WebP): https://lmstudio.ai/docs/python/llm-prediction/image-input
- `lms` / `lms load` / `lms ps` / `lms runtime`: https://lmstudio.ai/docs/cli , https://lmstudio.ai/docs/cli/local-models/load , https://lmstudio.ai/docs/cli/local-models/ps , https://lmstudio.ai/docs/cli/runtime/runtime
- AMD LM Studio 플레이북 (Vulkan과 ROCm 런타임, GPU Offload, Flash Attention, 서버 주소): https://developer.amd.com/playbooks/lmstudio-rocm-llms/
- Qwen3-VL: https://github.com/QwenLM/Qwen3-VL
- 모델 카드: https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct
- GGUF: https://huggingface.co/lmstudio-community/Qwen3-VL-8B-Instruct-GGUF , https://huggingface.co/lmstudio-community/Qwen3-VL-4B-Instruct-GGUF
- LM Studio 모델 페이지: https://lmstudio.ai/models/qwen/qwen3-vl-8b
- LM Studio 0.3.17 Windows ROCm (Strix Halo): https://lmstudio.ai/blog/lmstudio-v0.3.17
- AMD ROCm llama.cpp + RX 7900 GRE: https://rocm.docs.amd.com/projects/ai-ecosystem/en/latest/inference/llamacpp.html

스크립트는 위에 없는 API 필드 이름을 만들어 쓰지 않습니다. 04번의 `video_url` / `type=video` 는 **문서에 없는 형식을 일부러 보내 보는 확인**이며, 결과 JSON에도 `documented_in_lm_studio: false` 로 표시됩니다.

---

## 10. 문제가 생기면

- `LM Studio 서버에 연결하지 못했습니다` → Developer 탭에서 서버가 켜져 있는지, 포트가 1234인지 확인하세요.
- 모델 목록은 되는데 이미지 테스트가 실패 → GGUF 비전 모델인지, mmproj가 있는지, `capabilities.vision` 이 true인지 01번 출력을 보세요. MLX를 받은 경우는 Windows에서 바꿔야 합니다.
- 메모리 부족 / 중간에 멈춤 → 컨텍스트를 줄이거나, 06번의 `--max-frames 4` 로 줄이거나, 4B로 내려가세요.
- 05만 실패 → 4B라면 문서와 맞는 결과일 수 있습니다. 8B인데도 실패하면 RESULTS에 원문을 붙여 주세요.
- GPU 사용률이 거의 0 → 런타임이 CPU만 쓰고 있을 수 있습니다. `lms runtime ls` 와 GPU Offload=max 를 다시 확인하세요.
