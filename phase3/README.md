# Phase 3 — 이 PC에서 LM Studio로 확인하기

이 폴더의 스크립트는 앱과 **같은 분석 JSON 스키마**로 LM Studio에 이미지를 한 번 보냅니다. MP4는 보내지 않습니다. Phase 0에서 MP4 입력은 거절되었습니다.

스키마를 통과해도, 그 문장이 실제 장면을 맞게 설명한다는 뜻은 **아닙니다.** 그 판단은 화면을 본 사람이 합니다.

## 준비

1. LM Studio를 켭니다. 런타임은 Vulkan, 모델은 `qwen/qwen3-vl-8b` (GGUF, Q4_K_M), 컨텍스트 길이는 8192입니다.
2. 왼쪽 Developer 탭에서 서버를 시작합니다. 주소는 `http://localhost:1234` 입니다.
3. 이 저장소에서 한 번만, 백엔드를 설치합니다.

```powershell
python -m pip install -e "./backend[dev]"
```

## 스크립트만 실행

저장소 폴더에서:

```powershell
python phase3\manual_analyze.py
```

- 연결되면 작은 시험 그림 두 장과 짧은 게임 요약을 보냅니다.
- 끝나면 `phase3\results` 안에 JSON이 생깁니다. `schemaOk`가 true이면 형식이 맞은 것입니다.
- 화면에 나온 한국어 문장이 시험 그림과 맞는지는 직접 보세요. 스크립트는 맞다/틀리다를 말하지 않습니다.
- 서버가 꺼져 있으면 "연결하지 못했습니다"라고 나오고 끝납니다. LM Studio를 켠 뒤 다시 실행하세요.

경계만 물어보려면 같은 명령에 `--boundary`를 붙입니다. 앱의 **사건으로 나누기**가 애매한 경계에 보내는 것과 같은 스키마입니다. 통과해도 그 경계가 맞다는 뜻은 아닙니다.

```powershell
python phase3\manual_analyze.py --boundary
```

이미 뽑아 둔 프레임으로 시험하려면:

```powershell
python phase3\manual_analyze.py --frames-dir data\projects\프로젝트ID\videos\영상ID\frames
```

모델 id가 다르면 `--model`에 LM Studio 목록의 id를 그대로 적습니다.

## 앱 화면에서 실행

1. `start.bat`으로 앱을 켭니다. 주소는 `http://127.0.0.1:8765` 입니다.
2. **주소와 모델**에서 주소 `http://localhost:1234/v1`, 모델 `qwen/qwen3-vl-8b`를 확인합니다. 다르면 **이 모델 쓰기**를 누른 뒤 **모델 시험**을 누릅니다.
3. 리플레이를 넣고 추출한 뒤, 분석 MP4를 넣고 프레임을 뽑습니다.
4. **나누기 설정**에서 가중치와 최소 길이, AI 확인 여부를 본 뒤 **사건으로 나누기**를 누릅니다. 진행과 취소는 아래 작업 칸에 있습니다. 영상이 없으면 게임 기록만 쓰고, LM Studio가 꺼져 있으면 화면 변화까지만 합칩니다. 그 이유가 구간 위에 한글로 나옵니다. 이어서 **선택한 구간 AI 분석**을 누릅니다.
5. 설명과 중요도, 긴장이 보이고, 핵심 순간의 초를 누르면 영상이 그 시각으로 이동하면 동작한 것입니다.

마인크래프트 렌더와 LM Studio는 같은 그래픽 카드를 씁니다. 분석 전에는 게임 창을 닫아 두는 편이 안전합니다.
