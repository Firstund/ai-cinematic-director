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

Phase 3 runs ``demo``, ``replay_import``, ``replaystudio_extract``,
``video_import``, ``ffmpeg_extract_frames``, ``analysis_replay``, and
``qwen_analyze_frames``. The names below are reserved so a client cannot
pretend a later step ran.
"""

from __future__ import annotations

from cinematic_director.errors import UserFacingError
from cinematic_director.jobs.analysis_replay import AnalysisReplayJob
from cinematic_director.jobs.demo import DemoJob
from cinematic_director.jobs.frame_sample import FrameSampleJob
from cinematic_director.jobs.qwen_analyze import QwenAnalyzeJob
from cinematic_director.jobs.replay_extract import ReplayExtractJob
from cinematic_director.jobs.event_refine import EventRefineJob
from cinematic_director.jobs.segment_fused import SegmentFusedJob
from cinematic_director.jobs.replay_import import ReplayImportJob
from cinematic_director.jobs.video_import import VideoImportJob

JOBS: dict[str, object] = {
    "demo": DemoJob(),
    "replay_import": ReplayImportJob(),
    "replaystudio_extract": ReplayExtractJob(),
    "video_import": VideoImportJob(),
    "ffmpeg_extract_frames": FrameSampleJob(),
    "analysis_replay": AnalysisReplayJob(),
    "qwen_analyze_frames": QwenAnalyzeJob(),
    "segment_fused": SegmentFusedJob(),
    "event_refine": EventRefineJob(),
}

# Not callable. Descriptions are for the UI and for Codex, not a claim that
# the work has been verified again in this phase.
PLANNED_JOBS: list[dict[str, str]] = []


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
