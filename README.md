# AI Minecraft Cinematic Director

마인크래프트 Replay Mod 리플레이를 분석해, 장면마다 영화적인 카메라 연출을 설계하는 로컬 프로그램입니다.

지금은 **Phase 1**입니다. 이 PC에서 웹 화면을 열고, 프로젝트를 만들고, 리플레이 파일을 복사해 넣고, LM Studio가 연결되어 있는지 확인합니다. 영상을 분석하거나 카메라를 넣는 기능은 아직 없습니다.

리플레이 파일에 카메라 경로를 넣는 일(STEP 05~)은 기존 [replay-cinematic-director](https://github.com/Firstund/replay-cinematic-director) 스킬이 맡습니다.

## Phase 1에서 되는 것

- 프로젝트 만들기, 이름 바꾸기, 삭제
- `.mcpr` 파일을 **복사**해서 프로젝트에 넣기. 원본 파일은 수정하지 않습니다. 원본 경로와 sha256을 기록합니다.
- 복사본이 ZIP인지 확인하고, 안에 `metaData.json`이 있으면 그 내용을 보여 줍니다.
- 오래 걸릴 작업을 백그라운드 작업으로 돌리고, 진행 상황과 로그를 화면에 바로 보여 줍니다. 중간에 프로그램이 꺼지면 끝난 단계 다음부터 이어서 실행할 수 있습니다.
- LM Studio 연결 상태: 서버에 닿는지, 모델 목록, 비전 모델이 로드되어 있는지, 로드된 컨텍스트 길이(서버가 알려줄 때만)

## Phase 1에서 아직 안 되는 것

- FFmpeg로 프레임 뽑기
- ReplayStudio로 엔티티·사건 추출
- Qwen3-VL로 장면 분석
- 카메라 경로 생성과 리플레이 수정

이 작업 이름은 나중에 끼울 수 있게 예약만 되어 있고, 실행하면 "이후 단계"라고 거절합니다.

---

## 1. 미리 깔아 둘 것

개발 도구를 많이 알 필요는 없습니다. 아래 두 가지만 설치하면 됩니다. 이미 Phase 0을 하셨다면 Python은 깔려 있을 수 있습니다.

### Python 3.10 이상

1. [https://www.python.org/downloads/](https://www.python.org/downloads/) 에서 Windows용 Python을 받습니다. 3.12나 3.13이면 충분합니다.
2. 설치 화면 **맨 아래**의 **Add python.exe to PATH** 를 체크한 뒤 Install을 누릅니다.
3. 설치가 끝나면 열려 있던 명령 창은 닫습니다. 예전 창은 새 설치를 모릅니다.

확인:

```powershell
python --version
```

`Python 3.10` 보다 낮은 숫자가 나오거나, 명령을 찾지 못하면 PATH 체크를 빠뜨린 경우가 많습니다. 설치 파일을 다시 실행해 Repair 하거나, 제거 후 다시 설치하면서 체크하세요.

Microsoft Store가 대신 열리는 경우도 있습니다. 그 창은 닫고, Python 공식 설치 파일을 쓰세요.

### Node.js 20 LTS 이상

화면을 만드는 데 필요합니다.

1. [https://nodejs.org/](https://nodejs.org/) 에서 **LTS** 를 받아 설치합니다. 선택 항목은 기본값으로 두면 됩니다.
2. 설치 후 명령 창을 새로 엽니다.

확인:

```powershell
node --version
npm --version
```

`v20` 이상이면 됩니다. `v18`도 동작은 합니다.

### LM Studio

분석을 하려면 LM Studio에서 Qwen3-VL을 로드하고 Developer 서버를 켜 두어야 합니다. 켜는 방법은 [Phase 0 LM Studio 안내](phase0/lmstudio/README.md)와 같습니다.

Phase 1만 먼저 켜 봐도 됩니다. 그때는 화면에 **연결 안 됨**이라고 나옵니다. 서버를 켠 뒤 **다시 확인**을 누르면 상태가 바뀝니다.

이 PC에서 확인된 값은 다음과 같습니다.

- LM Studio 0.4.29, Vulkan 런타임
- 모델 id `qwen/qwen3-vl` (GGUF, Q4_K_M, 8B)
- 서버 주소 `http://localhost:1234/v1`
- 로드한 컨텍스트 길이 8192

주소가 이 값이면 설정을 바꿀 필요가 없습니다.

---

## 2. 한 번에 실행하기

1. 이 폴더를 연 다음 `start.bat` 을 더블클릭합니다.
2. 검은 창이 열립니다. **이 창을 닫지 마세요.** 창을 닫으면 프로그램도 꺼집니다.
3. 처음 한 번은 필요한 조각을 인터넷에서 받습니다. 몇 분 걸릴 수 있습니다. 글자가 계속 올라가면 멈춘 것이 아닙니다.
4. 준비가 끝나면 브라우저가 열립니다. 안 열리면 주소창에 아래를 직접 입력합니다.

```text
http://127.0.0.1:8765
```

검은 창에 오류가 나오면 그 글을 닫지 말고 복사해 두세요. 창이 바로 사라지면 `start.bat` 이 마지막에 잠시 멈춰 있으니, 그 글을 읽은 뒤 키를 누르면 닫힙니다.

Linux에서 같은 일을 하려면 `./start.sh` 입니다. 사용하시는 환경은 Windows입니다.

---

## 3. 화면에서 할 일

### LM Studio 상태 보기

화면 맨 위에 LM Studio 칸이 있습니다.

- **연결됨 · 비전 모델 로드됨** 이면 Phase 0에서 확인한 것처럼 모델을 쓸 준비가 된 것입니다. 괄호 안의 이름이 모델 id입니다. 로드된 컨텍스트 길이는 서버가 숫자를 보내 줬을 때만 표시합니다.
- **연결됨 · 비전 모델은 아직 로드되지 않음** 이면 서버는 켜져 있고, LM Studio에서 Qwen3-VL을 로드한 뒤 **다시 확인**을 누르면 됩니다.
- **연결 안 됨** 이면 LM Studio의 Developer 탭에서 서버를 켜세요. 기본 주소는 `http://localhost:1234/v1` 입니다.

포트를 바꿨다면 **주소와 모델**을 열어 주소를 고치고 **저장하고 다시 확인**을 누릅니다. 인증(Require Authentication)을 켜 둔 경우에만 **토큰 바꾸기**에 LM Studio 토큰을 넣습니다. 켜지 않았다면 토큰은 비워 둡니다.

이 프로그램은 영상을 모델에 직접 보내지 않습니다. Phase 0에서 MP4 입력은 모두 거절되었습니다.

### 프로젝트 만들기

1. **이름**에 예를 들어 `새로운 세계 1화` 를 입력합니다.
2. **프로젝트 만들기**를 누릅니다.
3. 프로젝트 화면으로 이동합니다. 위쪽 LM Studio 상태는 이 화면에도 그대로 있습니다.

### 리플레이 넣기

1. **찾아보기**로 폴더를 이동해 `.mcpr` 파일을 누릅니다. 또는 탐색기에서 파일을 Shift+오른쪽 클릭해 **경로로 복사**한 뒤 칸에 붙여 넣습니다.
2. **가져오기**를 누릅니다.
3. 아래 작업 칸에 단계가 순서대로 표시됩니다. 끝나면 복사본의 sha256과 `metaData.json` 내용이 보입니다.

원본 파일의 수정 시각과 내용은 바뀌지 않습니다. 지우는 것은 이 프로그램이 만든 복사본뿐입니다. 프로젝트를 삭제해도 원래 리플레이 파일은 그대로 둡니다.

### 작업이 중간에 끊기면

검은 창을 닫거나 PC가 꺼지면, 진행 중이던 작업은 **멈춤**이 됩니다. 프로그램을 다시 켠 뒤 그 프로젝트로 들어가 **이어서 실행**을 누르면, 이미 끝난 단계는 건너뛰고 다음 단계부터 합니다. **처음부터 다시**는 단계를 모두 다시 합니다. 어느 쪽이든 원본 파일은 다시 쓰지 않습니다.

데모 작업은 이 진행 표시가 보이는지 확인하는 짧은 예시입니다. 리플레이 내용은 보지 않습니다.

---

## 4. 문제가 생기면

- `Python was not found` : Python 설치 때 PATH 체크를 하지 않은 것입니다. 1번을 다시 하세요.
- `Node.js 를 찾지 못했습니다` : Node.js LTS를 설치하고 창을 새로 연 다음 `start.bat` 을 다시 실행하세요.
- 브라우저가 빈 화면이거나 "화면 파일이 아직 없습니다" : 검은 창의 설치 오류를 확인하세요. `npm` 이 실패했을 수 있습니다.
- `8765번 포트를 이미 쓰고 있습니다` : 이미 프로그램이 켜져 있는 것입니다. 브라우저에서 `http://127.0.0.1:8765` 를 열거나, 예전 검은 창을 닫으세요.
- LM Studio만 안 붙습니다 : Developer 서버가 켜져 있는지, 주소가 `http://localhost:1234/v1` 인지 확인하세요. 모델 목록은 되는데 비전 모델이 없다고 하면, 채팅에 쓰기 전에 모델을 로드해야 합니다.

---

## 5. Codex와 개발자

서버가 켜진 뒤, 같은 폴더의 가상환경에서:

```powershell
.venv\Scripts\cinematic.exe --help
.venv\Scripts\cinematic.exe projects list
.venv\Scripts\cinematic.exe lmstudio
```

Linux에서는 `.venv/bin/cinematic` 입니다.

HTTP API와 작업 시스템을 끼우는 방법은 [docs/http-api.md](docs/http-api.md)에 있습니다. 서버를 켠 상태에서는 `http://127.0.0.1:8765/docs` 에서도 요청 형식을 볼 수 있습니다.

테스트:

```powershell
.venv\Scripts\python -m pip install -e "./backend[dev]"
.venv\Scripts\python -m pytest backend/tests
```

가상환경을 쓰지 않을 때는 `backend` 폴더에서 `pip install -e ".[dev]"` 한 뒤 `python -m pytest` 를 실행합니다.

화면만 다시 빌드:

```powershell
cd frontend
npm install
npm run build
```

---

## 6. 확인하지 않은 것

- 이 저장소를 만든 환경에는 LM Studio가 없습니다. 연결 코드는 Phase 0에서 통과한 응답 모양과 [LM Studio 공식 문서](https://lmstudio.ai/docs/developer/rest/list)로 검사했습니다. 사용자 PC에서 화면의 연결 칸을 한 번 봐 주셔야 실제 서버와 맞는지 최종 확인이 됩니다.
- Phase 0 결과지에는 인증을 켰는지가 비어 있습니다. 스크립트는 기본 자리표시자 `lm-studio` 로 목록 조회에 성공했습니다. Require Authentication 을 켠 토큰은 이 단계에서 다시 호출해 보지 않았습니다.
- VRAM과 GPU 사용률은 API가 알려주지 않습니다. 화면에 나오지 않는 것이 맞습니다.
- `metaData.json` 의 키 이름은 ReplayStudio `ReplayMetaData` 필드명입니다 (Phase 0이 빌드한 커밋 `a2e312635cd305d0dd57218b810c6088b59c18b0`). Phase 0 요약 JSON은 `duration` 을 `durationMs` 처럼 바꿔 적었으므로, 이 프로그램은 파일에 있는 키를 그대로 둡니다. 없는 키는 추측해서 채우지 않습니다.
- 패킷, 마커, 모드 목록, 지형은 읽지 않습니다.
- MP4를 LM Studio에 넣는 기능은 만들지 않았습니다. Phase 0에서 직접 입력은 거절되었습니다.

---

## Phase 0

도구가 이 PC와 맞는지 확인한 기록입니다.

- [Phase 0 목차](phase0/README.md)
- [LM Studio + Qwen3-VL 확인 키트](phase0/lmstudio/README.md)
- [ReplayStudio로 1.21.1 리플레이 읽기 검증](phase0/replaystudio-probe/README.md)

## 라이선스

화면과 서버에 쓰는 라이브러리 라이선스는 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)에 있습니다. Phase 1은 ReplayStudio 코드를 포함하지 않습니다. ReplayStudio는 LGPL-3.0 이상이며, 다음 단계에서 CLI로만 부를 예정입니다. 그 라이브러리를 수정하면 수정분을 LGPL로 공개해야 합니다.
