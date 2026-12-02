import { useEffect, useRef, useState } from "react";
import { api, subscribeJob } from "../api";
import type { Job, JobLog } from "../types";

const JOB_LABEL: Record<string, string> = {
  replay_import: "리플레이 가져오기",
  replaystudio_extract: "리플레이 추출",
  video_import: "분석 영상 가져오기",
  ffmpeg_extract_frames: "프레임 뽑기",
  analysis_replay: "분석용 리플레이",
  demo: "데모 작업",
};

const STATUS_LABEL: Record<string, string> = {
  queued: "대기",
  running: "진행 중",
  cancel_requested: "취소 중",
  succeeded: "완료",
  failed: "실패",
  cancelled: "취소됨",
  interrupted: "멈춤",
};

export function JobPanel({ jobId, onActivity }: { jobId: string; onActivity: () => void }) {
  const [job, setJob] = useState<Job | null>(null);
  const [blip, setBlip] = useState(false);
  const [generation, setGeneration] = useState(0);
  const [actionError, setActionError] = useState<string | null>(null);
  const onActivityRef = useRef(onActivity);
  onActivityRef.current = onActivity;
  const logEnd = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setBlip(false);
    return subscribeJob(jobId, {
      snapshot: (next) => {
        setJob(next);
        setBlip(false);
      },
      log: (row) => {
        setJob((current) => {
          if (!current) return current;
          if (current.logs.some((item) => item.id === row.id)) return current;
          return { ...current, logs: [...current.logs, row] };
        });
      },
      checkpoint: (row) => {
        setJob((current) => {
          if (!current) return current;
          if (current.checkpoints.some((item) => item.step_index === row.step_index)) return current;
          return { ...current, checkpoints: [...current.checkpoints, row] };
        });
      },
      status: (row) => {
        setJob((current) => (current ? { ...current, ...row } : current));
      },
      done: (row) => {
        setJob((current) =>
          current ? { ...current, status: row.status, error: row.error, result: row.result } : current,
        );
        onActivityRef.current();
      },
      error: () => setBlip(true),
    });
  }, [jobId, generation]);

  useEffect(() => {
    logEnd.current?.scrollIntoView({ block: "nearest" });
  }, [job?.logs.length]);

  async function act(path: string) {
    setActionError(null);
    try {
      await api(path, { method: "POST" });
      setGeneration((value) => value + 1);
    } catch (exc) {
      setActionError(exc instanceof Error ? exc.message : "작업을 바꾸지 못했습니다.");
    }
  }

  if (!job) {
    return <p className="muted">작업 기록을 불러오는 중…</p>;
  }

  const done = new Set(job.checkpoints.map((item) => item.step_name));
  const ratio = job.progress_total > 0 ? Math.min(1, job.progress_current / job.progress_total) : 0;
  const active = job.status === "queued" || job.status === "running" || job.status === "cancel_requested";
  const resumable = job.status === "failed" || job.status === "interrupted" || job.status === "cancelled";

  return (
    <article className="job">
      <header className="job-head">
        <div>
          <p className="eyebrow">{JOB_LABEL[job.type] || job.type}</p>
          <h3>
            <span className={`status status-${job.status}`}>{STATUS_LABEL[job.status] || job.status}</span>
          </h3>
        </div>
        <div className="row">
          {active ? (
            <button type="button" onClick={() => act(`/api/jobs/${job.id}/cancel`)}>
              취소
            </button>
          ) : null}
          {resumable ? (
            <>
              <button type="button" className="primary" onClick={() => act(`/api/jobs/${job.id}/resume`)}>
                이어서 실행
              </button>
              <button type="button" onClick={() => act(`/api/jobs/${job.id}/retry`)}>
                처음부터 다시
              </button>
            </>
          ) : null}
        </div>
      </header>
      <div className="bar" aria-hidden="true">
        <span style={{ width: `${Math.round(ratio * 100)}%` }} />
      </div>
      {job.progress_detail ? <p className="muted small">{job.progress_detail}</p> : null}
      <ol className="steps">
        {job.steps.map((step) => {
          const state = done.has(step.name) ? "done" : job.current_step === step.name ? "now" : "wait";
          return (
            <li key={step.name} className={`step-${state}`}>
              {step.label}
            </li>
          );
        })}
      </ol>
      {job.error ? <p className="banner bad">{job.error}</p> : null}
      {actionError ? <p className="banner bad">{actionError}</p> : null}
      {blip ? <p className="muted">진행 소식 연결이 잠시 끊겼습니다. 서버 창이 켜져 있으면 자동으로 다시 붙습니다.</p> : null}
      <div className="log">
        {job.logs.map((row) => (
          <LogLine key={row.id} row={row} />
        ))}
        <div ref={logEnd} />
      </div>
    </article>
  );
}

function LogLine({ row }: { row: JobLog }) {
  return (
    <p className={`log-${row.level}`}>
      <span>{row.created_at.slice(11, 19)}</span>
      {row.message}
    </p>
  );
}
