# Phase 0 — 기술 검증

가장 먼저 실제 PC와 리플레이 파일에서, 쓸 도구가 서로 맞는지 확인합니다.

- [LM Studio + Qwen3-VL 확인 키트](lmstudio/README.md) — 로컬 비전 모델, 이미지/프레임 입력, JSON 출력
- [ReplayStudio 리플레이 데이터 검증](replaystudio-probe/README.md) — 1.21.1 리플레이에서 엔티티·사건·지형 추출, 기존 Python 파서와 비교, 기록/추론/불가 항목 표
  - [`replaystudio-probe/`](replaystudio-probe/) — Java 추출 도구 (`build.sh`, `run.sh`, `src/probe/Probe.java`)
  - [`analysis/clip_summary.py`](analysis/clip_summary.py) — 클립 구간(0 < t ≤ 길이) 사건만 요약
  - [`python-compare/compare_tracks.py`](python-compare/compare_tracks.py) — ReplayStudio와 기존 Python 파서의 플레이어 트랙 비교
  - [`results/2026_11_29_01_59_12_1/`](results/2026_11_29_01_59_12_1/) — 검증 결과 (summary, clip_summary, compare_tracks)

## ReplayStudio 검증 요약
- ReplayStudio는 MC 1.21.1(프로토콜 767) 리플레이를 오류 없이 읽습니다. 패킷 1,105,100개를 읽었고, 청크 3,544개를 모두 해독했으며, 플레이어 트랙은 기존 Python 파서와 0.001블록 안에서 일치합니다.
- 패킷의 약 99%가 t=0에 찍혀 있어, t=0 묶음은 사건이 아니라 초기 상태로 다뤄야 합니다.
- Phase 2 추출 엔진은 ReplayStudio(Java CLI → JSON)를 권장합니다. 자세한 내용은 [replaystudio-probe/README.md](replaystudio-probe/README.md)에 있습니다.
