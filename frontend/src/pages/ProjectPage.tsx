import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, listJobs, listReplays } from "../api";
import { FileBrowser } from "../components/FileBrowser";
import { JobPanel } from "../components/JobPanel";
import { PlayersPanel } from "../components/PlayersPanel";
import { TimelinePanel } from "../components/TimelinePanel";
import { AnalysisPanel } from "../components/AnalysisPanel";
import { AnalysisReplayPanel } from "../components/AnalysisReplayPanel";
import { VideoSyncPanel } from "../components/VideoSyncPanel";
import type { Job, Project, Replay } from "../types";

const META_LABELS: Record<string, string> = {
  singleplayer: "싱글플레이",
  serverName: "서버 또는 월드 이름",
  customServerName: "사용자가 적은 서버 이름",
  duration: "길이 (밀리초)",
  date: "녹화 시작 (유닉스 밀리초)",
  mcversion: "마인크래프트 버전",
  fileFormat: "파일 형식",
  fileFormatVersion: "파일 형식 버전",
  protocol: "프로토콜",
  generator: "만든 프로그램",
  selfId: "selfId",
  players: "플레이어 UUID",
};

export function ProjectPage({ projectId }: { projectId: string }) {
  const [project, setProject] = useState<Project | null>(null);
  const [name, setName] = useState("");
  const [replays, setReplays] = useState<Replay[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [selectedJob, setSelectedJob] = useState<string | null>(null);
  const [sourcePath, setSourcePath] = useState("");
  const [browsing, setBrowsing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [selectedReplay, setSelectedReplay] = useState<string | null>(null);
  const [boardKey, setBoardKey] = useState(0);
  const [seekTo, setSeekTo] = useState<{ videoMs: number; nonce: number } | null>(null);

  const reload = useCallback(async () => {
    const [nextProject, nextReplays, nextJobs] = await Promise.all([
      api<Project>(`/api/projects/${projectId}`),
      listReplays(projectId),
      listJobs(projectId),
    ]);
    setProject(nextProject);
    setName(nextProject.name);
    setReplays(nextReplays);
    setJobs(nextJobs);
    setSelectedReplay((current) => current ?? nextReplays[0]?.id ?? null);
    setSelectedJob((current) => current ?? nextJobs[0]?.id ?? null);
  }, [projectId]);

  useEffect(() => {
    reload().catch((exc: unknown) => setError(messageOf(exc)));
  }, [reload]);

  async function onRename(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      const next = await api<Project>(`/api/projects/${projectId}`, {
        method: "PATCH",
        body: JSON.stringify({ name }),
      });
      setProject(next);
    } catch (exc) {
      setError(messageOf(exc));
    }
  }

  async function onImport(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const job = await api<Job>(`/api/projects/${projectId}/replays`, {
        method: "POST",
        body: JSON.stringify({ source_path: sourcePath }),
      });
      setSelectedJob(job.id);
      await reload();
      setSelectedJob(job.id);
    } catch (exc) {
      setError(messageOf(exc));
    } finally {
      setBusy(false);
    }
  }

  async function onDemo() {
    setError(null);
    try {
      const job = await api<Job>(`/api/projects/${projectId}/jobs`, {
        method: "POST",
        body: JSON.stringify({ type: "demo", payload: {} }),
      });
      setSelectedJob(job.id);
      await reload();
      setSelectedJob(job.id);
    } catch (exc) {
      setError(messageOf(exc));
    }
  }

  async function onDelete() {
    const ok = window.confirm(
      "프로젝트를 삭제하면 이 프로그램이 만든 복사본과 작업 기록이 지워집니다. 원래 리플레이 파일은 그대로 둡니다.",
    );
    if (!ok) return;
    try {
      await api(`/api/projects/${projectId}`, { method: "DELETE" });
      window.location.hash = "#/";
    } catch (exc) {
      setError(messageOf(exc));
    }
  }

  if (!project && !error) {
    return <p className="muted">프로젝트를 불러오는 중…</p>;
  }

  return (
    <section className="stack">
      <div className="panel">
        <p className="eyebrow">
          <a href="#/">프로젝트 목록</a>
        </p>
        <form className="row" onSubmit={onRename}>
          <label className="grow">
            프로젝트 이름
            <input value={name} onChange={(event) => setName(event.target.value)} maxLength={200} />
          </label>
          <button type="submit">이름 저장</button>
        </form>
        {project ? <p className="muted small">복사본 폴더: {project.workspace_dir}</p> : null}
      </div>

      <div className="panel">
        <h2>리플레이 가져오기</h2>
        <p className="lead">
          원본 파일은 열어서 읽기만 합니다. 프로젝트 폴더에 복사본을 만들고, 그 복사본이 ZIP인지와{" "}
          <code>metaData.json</code> 이 있는지만 확인합니다. 플레이어와 사건은 아래 추출 단계에서 복사본만 읽습니다.
        </p>
        <form className="stack" onSubmit={onImport}>
          <label>
            파일 경로
            <input
              value={sourcePath}
              onChange={(event) => setSourcePath(event.target.value)}
              placeholder="C:\Users\이름\동영상\replay.mcpr"
              spellCheck={false}
            />
          </label>
          <div className="row">
            <button type="button" onClick={() => setBrowsing((value) => !value)}>
              {browsing ? "찾아보기 닫기" : "찾아보기"}
            </button>
            <button className="primary" type="submit" disabled={busy || !sourcePath.trim()}>
              가져오기
            </button>
          </div>
        </form>
        {browsing ? (
          <FileBrowser
            onClose={() => setBrowsing(false)}
            onSelect={(path) => {
              setSourcePath(path);
              setBrowsing(false);
            }}
          />
        ) : null}
        <p className="muted small">
          탐색기에서 파일을 고른 뒤 Shift+오른쪽 클릭 → 경로로 복사를 해서 붙여 넣어도 됩니다. 따옴표는 알아서 뺍니다.
        </p>
      </div>

      {error ? <p className="banner bad">{error}</p> : null}

      {replays.length > 1 ? (
        <div className="panel">
          <label>
            보고 있는 리플레이
            <select value={selectedReplay ?? ""} onChange={(event) => setSelectedReplay(event.target.value)}>
              {replays.map((replay) => (
                <option key={replay.id} value={replay.id}>
                  {replay.original_filename}
                </option>
              ))}
            </select>
          </label>
        </div>
      ) : null}

      <AnalysisReplayPanel
        projectId={projectId}
        replayId={selectedReplay}
        refreshKey={`${boardKey}`}
        onJob={(jobId) => {
          setSelectedJob(jobId);
          reload()
            .then(() => setSelectedJob(jobId))
            .catch((exc: unknown) => setError(messageOf(exc)));
        }}
      />

      <VideoSyncPanel
        projectId={projectId}
        replayId={selectedReplay}
        refreshKey={`${boardKey}`}
        seekTo={seekTo}
        onJob={(jobId) => {
          setSelectedJob(jobId);
          reload()
            .then(() => setSelectedJob(jobId))
            .catch((exc: unknown) => setError(messageOf(exc)));
        }}
      />

      {selectedReplay ? (
        <>
          <PlayersPanel
            projectId={projectId}
            replayId={selectedReplay}
            refreshKey={`${boardKey}`}
            onJob={(jobId) => {
              setSelectedJob(jobId);
              reload()
                .then(() => setSelectedJob(jobId))
                .catch((exc: unknown) => setError(messageOf(exc)));
            }}
            onExtract={async () => {
              setError(null);
              try {
                const job = await api<Job>(`/api/projects/${projectId}/jobs`, {
                  method: "POST",
                  body: JSON.stringify({
                    type: "replaystudio_extract",
                    payload: { replay_id: selectedReplay },
                  }),
                });
                setSelectedJob(job.id);
                await reload();
                setSelectedJob(job.id);
              } catch (exc) {
                setError(messageOf(exc));
              }
            }}
          />
          <TimelinePanel projectId={projectId} replayId={selectedReplay} refreshKey={`${boardKey}`} />
          <AnalysisPanel
            projectId={projectId}
            replayId={selectedReplay}
            refreshKey={`${boardKey}`}
            onSeek={(videoMs) => setSeekTo({ videoMs, nonce: Date.now() })}
            onChanged={() => setBoardKey((value) => value + 1)}
            onJob={(jobId) => {
              setSelectedJob(jobId);
              reload()
                .then(() => setSelectedJob(jobId))
                .catch((exc: unknown) => setError(messageOf(exc)));
            }}
          />
        </>
      ) : null}

      <div className="panel">
        <h2>가져온 파일</h2>
        {replays.length === 0 ? (
          <p className="muted">아직 없습니다.</p>
        ) : (
          <div className="stack">
            {replays.map((replay) => (
              <ReplayCard key={replay.id} replay={replay} />
            ))}
          </div>
        )}
      </div>

      <div className="panel">
        <div className="row spread">
          <h2>작업</h2>
          <button type="button" onClick={onDemo}>
            데모 작업 실행
          </button>
        </div>
        <p className="muted">
          추출과 가져오기는 여기서 진행이 보입니다. 데모 작업은 진행 표시만 확인하는 예시이고 리플레이는 건드리지 않습니다.
        </p>
        {jobs.length === 0 ? <p className="muted">아직 작업이 없습니다.</p> : null}
        {jobs.length > 0 ? (
          <div className="job-switch">
            {jobs.map((job) => (
              <button
                type="button"
                key={job.id}
                className={job.id === selectedJob ? "selected" : ""}
                onClick={() => setSelectedJob(job.id)}
              >
                {JOB_LABEL[job.type] || job.type} · {STATUS_LABEL[job.status] || job.status}
              </button>
            ))}
          </div>
        ) : null}
        {selectedJob ? (
          <JobPanel
            jobId={selectedJob}
            onActivity={() => {
              setBoardKey((value) => value + 1);
              reload().catch(() => undefined);
            }}
          />
        ) : null}
      </div>

      <div className="panel danger-zone">
        <h2>프로젝트 삭제</h2>
        <p className="muted">복사본과 이 화면의 기록만 지웁니다. 원래 둔 리플레이 파일은 지우지 않습니다.</p>
        <button type="button" className="danger" onClick={onDelete}>
          이 프로젝트 삭제
        </button>
      </div>
    </section>
  );
}

function ReplayCard({ replay }: { replay: Replay }) {
  const [copied, setCopied] = useState(false);
  const summaryEntries = Object.entries(replay.summary);
  return (
    <article className="replay">
      <header className="row spread">
        <strong>{replay.original_filename}</strong>
        <span className={replay.zip_valid ? "status status-succeeded" : "status status-failed"}>
          {replay.zip_valid ? "ZIP 확인" : "ZIP 아님"}
        </span>
      </header>
      <p className="path-line">{replay.original_path}</p>
      <p className="hash">
        <span>sha256 {replay.sha256}</span>
        <button
          type="button"
          onClick={() => {
            navigator.clipboard?.writeText(replay.sha256).then(
              () => setCopied(true),
              () => setCopied(false),
            );
          }}
        >
          {copied ? "복사함" : "해시 복사"}
        </button>
      </p>
      <p className="muted small">
        {formatBytes(replay.size_bytes)}
        {replay.zip_entry_count != null ? ` · ZIP 항목 ${replay.zip_entry_count}개` : ""}
        {replay.metadata_present ? " · metaData.json 있음" : " · metaData.json 없음"}
      </p>
      {replay.metadata_error ? <p className="banner bad">{replay.metadata_error}</p> : null}
      {summaryEntries.length > 0 ? (
        <dl className="meta">
          {summaryEntries.map(([key, value]) => (
            <div key={key}>
              <dt>{META_LABELS[key] || key}</dt>
              <dd>{formatMeta(key, value)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {replay.summary.selfId === -1 ? (
        <p className="muted small">
          selfId 가 -1 입니다. ReplayStudio는 이 값을, 따로 지정한 녹화 플레이어 엔티티가 없다는 기본값으로 둡니다.
        </p>
      ) : null}
      {Array.isArray(replay.summary.players) && replay.summary.players.length === 0 ? (
        <p className="muted small">
          players 목록이 비어 있습니다. Phase 0 리플레이에서도 이 목록은 비어 있었고, 플레이어 이름은 패킷에 있었습니다.
          패킷은 이 단계에서 읽지 않습니다.
        </p>
      ) : null}
      {replay.warnings
        .filter((warning) => warning !== replay.metadata_error)
        .map((warning) => (
          <p key={warning} className="banner warn">
            {warning}
          </p>
        ))}
      {replay.metadata ? (
        <details>
          <summary>metaData.json 원문</summary>
          <pre>{JSON.stringify(replay.metadata, null, 2)}</pre>
        </details>
      ) : null}
    </article>
  );
}

const JOB_LABEL: Record<string, string> = {
  replay_import: "가져오기",
  replaystudio_extract: "추출",
  video_import: "영상",
  ffmpeg_extract_frames: "프레임",
  analysis_replay: "분석 렌더",
  qwen_analyze_frames: "AI 분석",
  segment_fused: "구간 나누기",
  event_refine: "사건 다듬기",
  demo: "데모",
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

function formatMeta(key: string, value: unknown): string {
  if (key === "duration" && typeof value === "number") {
    const seconds = value / 1000;
    return `${seconds.toLocaleString("ko-KR", { maximumFractionDigits: 1 })}초 (${value.toLocaleString("ko-KR")}밀리초)`;
  }
  if (key === "date" && typeof value === "number") {
    const date = new Date(value);
    const rendered = Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString("ko-KR");
    return `${rendered} (${value})`;
  }
  if (typeof value === "boolean") {
    return value ? "예" : "아니오";
  }
  if (Array.isArray(value)) {
    return value.length ? value.join(", ") : "없음";
  }
  return String(value);
}

function formatBytes(size: number): string {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function messageOf(exc: unknown): string {
  return exc instanceof Error ? exc.message : "요청이 실패했습니다.";
}
