import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api";
import type { Job } from "../types";

type AnalysisExport = {
  id: string;
  filename: string;
  sizeBytes: number;
  options: { distance: number; height: number; intervalMs: number };
  summary: {
    cameraKeyframes: number;
    cuts: number;
    durationMs: number;
    occlusionNote: string;
    timeMapping: { offsetMs: number; speed: number };
  };
  downloadUrl: string;
};

export function AnalysisReplayPanel({
  projectId,
  replayId,
  refreshKey,
  onJob,
}: {
  projectId: string;
  replayId: string | null;
  refreshKey: string;
  onJob: (jobId: string) => void;
}) {
  const [exports, setExports] = useState<AnalysisExport[]>([]);
  const [distance, setDistance] = useState("5");
  const [height, setHeight] = useState("2.5");
  const [intervalSec, setIntervalSec] = useState("1");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    setExports(await api<AnalysisExport[]>(`/api/projects/${projectId}/analysis-replays`));
  }, [projectId]);

  useEffect(() => {
    reload().catch((exc: unknown) => setError(exc instanceof Error ? exc.message : "목록을 읽지 못했습니다."));
  }, [reload, refreshKey]);

  async function onCreate() {
    const dist = Number(distance);
    const high = Number(height);
    const seconds = Number(intervalSec);
    if (!Number.isFinite(dist) || dist < 2 || dist > 16) {
      setError("거리는 2칸에서 16칸 사이로 해 주세요.");
      return;
    }
    if (!Number.isFinite(high) || high < 0 || high > 8) {
      setError("높이는 0칸에서 8칸 사이로 해 주세요.");
      return;
    }
    if (!Number.isFinite(seconds) || seconds < 0.2 || seconds > 5) {
      setError("키프레임 간격은 0.2초에서 5초 사이로 해 주세요.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const body: { replay_id?: string; distance: number; height: number; interval_ms: number } = {
        distance: dist,
        height: high,
        interval_ms: Math.round(seconds * 1000),
      };
      if (replayId) body.replay_id = replayId;
      const job = await api<Job>(`/api/projects/${projectId}/analysis-replays`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      onJob(job.id);
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "분석용 리플레이를 만들지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  const latest = exports[0] ?? null;

  return (
    <div className="panel">
      <h2>분석용 렌더 리플레이</h2>
      <p className="lead">
        녹화한 사람을 뒤에서 따라가는 카메라가 들어간 리플레이를 만듭니다. 원본 파일과 이 프로젝트의 복사본은 바꾸지
        않습니다. 받은 파일을 Replay Mod에서 열고, 720p, 초당 10~15장, 배속 1로 렌더한 뒤 그 MP4를 아래에 넣으세요.
        그러면 영상 시각과 리플레이 시각이 같습니다(시작 차이 0, 배속 1).
      </p>
      <p className="muted small">
        거리가 멀어지면 사이의 블록에 플레이어가 가려질 수 있습니다. 블록은 검사하지 않습니다. 기본 5칸, 높이 2.5칸은
        가깝게 둔 값입니다.
      </p>
      <div className="row">
        <label>
          뒤쪽 거리 (칸)
          <input value={distance} onChange={(event) => setDistance(event.target.value)} inputMode="decimal" />
        </label>
        <label>
          발 위 높이 (칸)
          <input value={height} onChange={(event) => setHeight(event.target.value)} inputMode="decimal" />
        </label>
        <label>
          키프레임 간격 (초)
          <input value={intervalSec} onChange={(event) => setIntervalSec(event.target.value)} inputMode="decimal" />
        </label>
        <button type="button" className="primary" disabled={busy || !replayId} onClick={onCreate}>
          분석용 렌더 리플레이 만들기
        </button>
      </div>
      {!replayId ? <p className="muted">먼저 리플레이를 가져와 주세요.</p> : null}
      {latest ? (
        <p>
          <a href={latest.downloadUrl} download={latest.filename}>
            {latest.filename} 받기
          </a>
          <span className="muted small">
            {" "}
            · 키프레임 {latest.summary.cameraKeyframes.toLocaleString("ko-KR")}개 · 끊김 {latest.summary.cuts}곳 ·{" "}
            {formatBytes(latest.sizeBytes)}
          </span>
        </p>
      ) : (
        <p className="muted">아직 만든 파일이 없습니다. 추출이 끝난 뒤에 만들 수 있습니다.</p>
      )}
      {error ? <p className="banner bad">{error}</p> : null}
    </div>
  );
}

function formatBytes(size: number): string {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}
