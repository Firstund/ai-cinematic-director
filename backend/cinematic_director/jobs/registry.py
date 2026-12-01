"""Job types.

How to add a later-phase job
----------------------------
1. Write steps that each finish in one checkpoint. The runner skips a step that
   already has a checkpoint, and runs a step again when the process died in the
   middle of it. A re-run must be safe.
2. After import, read the copy inside the project workspace. Do not open the
   original .mcpr for writing, and do not need it at all.
3. Register the class in JOBS and remove that name from PLANNED_JOBS.
4. Do not invent ReplayMod packet layouts or LM Studio fields. Comment the
   Phase 0 note or the official doc next to any new parser.

Phase 1 ships two jobs: ``demo`` and ``replay_import``.
The names below are reserved so a client cannot pretend those steps ran.
"""

from __future__ import annotations

from cinematic_director.errors import UserFacingError
from cinematic_director.jobs.demo import DemoJob
from cinematic_director.jobs.replay_import import ReplayImportJob

JOBS: dict[str, object] = {
    "demo": DemoJob(),
    "replay_import": ReplayImportJob(),
}

# Not callable. Descriptions are for the UI and for Codex, not a claim that
# the work has been verified again in this phase.
PLANNED_JOBS = [
    {
        "type": "ffmpeg_extract_frames",
        "label": "FFmpeg 프레임 추출",
        "summary": (
            "분석용 프레임을 뽑는 단계입니다. Phase 0에서 MP4를 LM Studio에 직접 넣는 경로는 "
            "모두 거절되었습니다. 이 Phase에서는 실행하지 않습니다."
        ),
    },
    {
        "type": "replaystudio_extract",
        "label": "ReplayStudio 추출",
        "summary": (
            "ReplayStudio Java CLI로 엔티티와 사건을 뽑는 단계입니다. Phase 0에서 1.21.1 리플레이를 "
            "읽는 것까지 확인했습니다. 이 Phase에서는 CLI를 호출하지 않습니다."
        ),
    },
    {
        "type": "qwen_analyze_frames",
        "label": "Qwen3-VL 프레임 분석",
        "summary": (
            "프레임 이미지를 Qwen3-VL에 보내는 단계입니다. Phase 0에서 이미지 입력과 JSON 출력은 "
            "확인했습니다. 이 Phase에서는 모델을 호출하지 않습니다."
        ),
    },
]


def get_job(job_type: str):
    job = JOBS.get(job_type)
    if job is None:
        planned = next((item for item in PLANNED_JOBS if item["type"] == job_type), None)
        if planned is not None:
            raise UserFacingError(
                f"'{planned['label']}' 은 이후 단계 작업입니다. 이 Phase에서는 실행하지 않습니다.",
                code="not_in_this_phase",
            )
        raise UserFacingError(f"알 수 없는 작업입니다: {job_type}", code="unknown_job")
    return job


def list_capabilities() -> list[dict]:
    available = []
    for name, job in JOBS.items():
        available.append(
            {
                "type": name,
                "available": True,
                "label": job.label,  # type: ignore[attr-defined]
                "summary": job.summary,  # type: ignore[attr-defined]
            }
        )
    for item in PLANNED_JOBS:
        available.append(
            {
                "type": item["type"],
                "available": False,
                "label": item["label"],
                "summary": item["summary"],
            }
        )
    return available
