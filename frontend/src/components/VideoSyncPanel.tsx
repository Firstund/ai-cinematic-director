import { FormEvent, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { FileBrowser } from "./FileBrowser";
import type { AnalysisVideo, Job, SyncLookup, TimeMapping } from "../types";

type Point = { videoMs: number; replayMs: number };

export function VideoSyncPanel({
  projectId,
  replayId,
  refreshKey,
  onJob,
  seekTo,
}: {
  projectId: string;
  replayId: string | null;
  refreshKey: string;
  onJob: (jobId: string) => void;
  seekTo?: { videoMs: number; nonce: number } | null;
}) {
  const [videos, setVideos] = useState<AnalysisVideo[]>([]);
  const [videoId, setVideoId] = useState<string | null>(null);
  const [sourcePath, setSourcePath] = useState("");
  const [browsing, setBrowsing] = useState(false);
  const [intervalSec, setIntervalSec] = useState("0.5");
  const [maxWidth, setMaxWidth] = useState("640");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sync, setSync] = useState<SyncLookup | null>(null);
  const [videoMs, setVideoMs] = useState(0);
  const [replaySeconds, setReplaySeconds] = useState("0");
  const [offsetSeconds, setOffsetSeconds] = useState("0");
  const [speed, setSpeed] = useState("1");
  const [pointA, setPointA] = useState<Point | null>(null);
  const [pointB, setPointB] = useState<Point | null>(null);
  const [mapVersion, setMapVersion] = useState(0);
  const videoRef = useRef<HTMLVideoElement>(null);
  const video = videos.find((item) => item.id === videoId) ?? null;

  useEffect(() => {
    let cancelled = false;
    api<AnalysisVideo[]>(`/api/projects/${projectId}/videos`)
      .then((next) => {
        if (cancelled) return;
        setVideos(next);
        setVideoId((current) => current ?? next[0]?.id ?? null);
      })
      .catch((exc: unknown) => {
        if (!cancelled) setError(exc instanceof Error ? exc.message : "영상 목록을 읽지 못했습니다.");
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, refreshKey]);

  useEffect(() => {
    if (!videoId) {
      setSync(null);
      return;
    }
    const handle = window.setTimeout(() => {
      const params = new URLSearchParams({ video_id: videoId, video_time_ms: String(videoMs) });
      if (replayId) params.set("replay_id", replayId);
      api<SyncLookup>(`/api/projects/${projectId}/sync?${params.toString()}`)
        .then((next) => {
          setSync(next);
          setError(null);
        })
        .catch((exc: unknown) => setError(exc instanceof Error ? exc.message : "같은 시각을 찾지 못했습니다."));
    }, 180);
    return () => window.clearTimeout(handle);
  }, [projectId, replayId, videoId, videoMs, mapVersion]);

  useEffect(() => {
    if (!seekTo) return;
    setVideoMs(Math.round(seekTo.videoMs));
    if (videoRef.current) videoRef.current.currentTime = seekTo.videoMs / 1000;
  }, [seekTo]);

  useEffect(() => {
    if (!video?.mapping) return;
    setOffsetSeconds(String(video.mapping.offsetMs / 1000));
    setSpeed(String(video.mapping.speed));
  }, [video?.id, video?.mapping?.offsetMs, video?.mapping?.speed]);

  async function onImport(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const body: { source_path: string; replay_id?: string } = { source_path: sourcePath };
      if (replayId) body.replay_id = replayId;
      const job = await api<Job>(`/api/projects/${projectId}/videos`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      onJob(job.id);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "영상을 가져오지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  async function onSample() {
    if (!videoId) return;
    const seconds = Number(intervalSec);
    const width = Number(maxWidth);
    if (!Number.isFinite(seconds) || seconds < 0.1 || seconds > 10) {
      setError("프레임 간격은 0.1초에서 10초 사이로 해 주세요.");
      return;
    }
    if (!Number.isFinite(width) || width < 160 || width > 1280) {
      setError("최대 가로는 160에서 1280 사이로 해 주세요.");
      return;
    }
    setError(null);
    try {
      const job = await api<Job>(`/api/projects/${projectId}/videos/${videoId}/frames`, {
        method: "POST",
        body: JSON.stringify({
          interval_ms: Math.round(seconds * 1000),
          max_width: Math.round(width),
          max_height: Math.min(1280, Math.max(160, Math.round((width * 9) / 16))),
        }),
      });
      onJob(job.id);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "프레임 뽑기를 시작하지 못했습니다.");
    }
  }

  async function saveMapping(body: unknown) {
    if (!videoId) return;
    setError(null);
    try {
      const mapping = await api<TimeMapping>(`/api/projects/${projectId}/videos/${videoId}/mapping`, {
        method: "PUT",
        body: JSON.stringify(body),
      });
      setVideos((current) => current.map((item) => (item.id === videoId ? { ...item, mapping } : item)));
      setMapVersion((value) => value + 1);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "시간 맞추기를 저장하지 못했습니다.");
    }
  }

  function mark(which: "a" | "b") {
    const replayMs = Math.round(Number(replaySeconds) * 1000);
    if (!Number.isFinite(replayMs)) {
      setError("리플레이 시각을 초로 입력해 주세요.");
      return;
    }
    const point = { videoMs, replayMs };
    if (which === "a") setPointA(point);
    else setPointB(point);
    setError(null);
  }

  async function jumpToSection(startMs: number) {
    if (!videoId) return;
    const params = new URLSearchParams({ video_id: videoId, replay_time_ms: String(startMs) });
    if (replayId) params.set("replay_id", replayId);
    try {
      const next = await api<SyncLookup>(`/api/projects/${projectId}/sync?${params.toString()}`);
      setSync(next);
      setVideoMs(Math.round(next.videoTimeMs));
      if (videoRef.current) videoRef.current.currentTime = next.videoTimeMs / 1000;
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "그 구간으로 이동하지 못했습니다.");
    }
  }

  return (
    <div className="panel">
      <h2>분석 영상과 같은 시각</h2>
      <p className="lead">
        Replay Mod에서 미리 만들어 둔 MP4를 넣습니다. 프로그램이 영상을 대신 렌더링하지는 않습니다. 원본 파일은
        복사만 하고 고치지 않습니다. 영상 시작이 리플레이 0초라는 보장은 없어서, 기본은 같이 흐른다고 두고 아래에서
        맞출 수 있습니다.
      </p>
      <form className="stack" onSubmit={onImport}>
        <label>
          영상 파일 경로
          <input
            value={sourcePath}
            onChange={(event) => setSourcePath(event.target.value)}
            placeholder="C:\Users\이름\동영상\analysis.mp4"
            spellCheck={false}
          />
        </label>
        <div className="row">
          <button type="button" onClick={() => setBrowsing((value) => !value)}>
            {browsing ? "찾아보기 닫기" : "영상 찾아보기"}
          </button>
          <button className="primary" type="submit" disabled={busy || !sourcePath.trim()}>
            영상 가져오기
          </button>
        </div>
      </form>
      {browsing ? (
        <FileBrowser
          accept="mp4"
          onClose={() => setBrowsing(false)}
          onSelect={(path) => {
            setSourcePath(path);
            setBrowsing(false);
          }}
        />
      ) : null}

      {videos.length > 1 ? (
        <label>
          보고 있는 영상
          <select value={videoId ?? ""} onChange={(event) => setVideoId(event.target.value)}>
            {videos.map((item) => (
              <option key={item.id} value={item.id}>
                {item.originalFilename}
              </option>
            ))}
          </select>
        </label>
      ) : null}

      {video ? (
        <>
          <dl className="meta">
            <div>
              <dt>길이</dt>
              <dd>{secondsText(video.probe.durationMs)}</dd>
            </div>
            <div>
              <dt>초당 프레임</dt>
              <dd>{video.probe.fps == null ? "알 수 없음" : video.probe.fps}</dd>
            </div>
            <div>
              <dt>해상도</dt>
              <dd>
                {video.probe.width}×{video.probe.height}
                {video.probe.codec ? ` · ${video.probe.codec}` : ""}
              </dd>
            </div>
          </dl>
          <p className="muted small">{video.probe.renderMetadataNote}</p>

          <div className="row">
            <label>
              프레임 간격 (초)
              <input value={intervalSec} onChange={(event) => setIntervalSec(event.target.value)} inputMode="decimal" />
            </label>
            <label>
              최대 가로 (픽셀)
              <input value={maxWidth} onChange={(event) => setMaxWidth(event.target.value)} inputMode="numeric" />
            </label>
            <button type="button" className="primary" onClick={onSample}>
              프레임 뽑기
            </button>
          </div>
          <p className="muted small">
            기본은 0.5초마다 한 장입니다. 뽑은 프레임은 8장씩 묶입니다. 나중에 AI는 이 묶음과 시각을 받고, 영상 파일
            자체는 받지 않습니다.
          </p>

          <div className="sync-grid">
            <div className="stack">
              <video
                ref={videoRef}
                className="sync-video"
                src={`/api/projects/${projectId}/videos/${video.id}/media`}
                controls
                preload="metadata"
                onTimeUpdate={(event) => setVideoMs(Math.round(event.currentTarget.currentTime * 1000))}
                onSeeked={(event) => setVideoMs(Math.round(event.currentTarget.currentTime * 1000))}
              />
              <label>
                영상 시각으로 이동 (초)
                <input
                  type="range"
                  min={0}
                  max={video.probe.durationMs}
                  value={Math.min(videoMs, video.probe.durationMs)}
                  onChange={(event) => {
                    const next = Number(event.target.value);
                    setVideoMs(next);
                    if (videoRef.current) videoRef.current.currentTime = next / 1000;
                  }}
                />
              </label>
              {sync?.frame?.url ? (
                <figure className="frame-still">
                  <img src={sync.frame.url} alt={`${secondsText(sync.frame.videoTimeMs)} 프레임`} />
                  <figcaption className="muted small">
                    뽑은 프레임 {secondsText(sync.frame.videoTimeMs)} · 리플레이 {secondsText(sync.frame.replayTimeMs)}
                  </figcaption>
                </figure>
              ) : (
                <p className="muted">프레임을 뽑으면 이 시각의 정지 화면도 옆에 나옵니다.</p>
              )}
            </div>
            <div className="stack">
              <p>
                <strong>영상 {sync ? secondsText(sync.videoTimeMs) : secondsText(videoMs)}</strong>
                {" → "}
                <strong>리플레이 {sync ? secondsText(sync.replayTimeMs) : "…"}</strong>
              </p>
              {sync && !sync.replayInRange ? (
                <p className="banner warn">이 리플레이 시각은 녹화 길이 밖입니다.</p>
              ) : null}
              <div>
                <h3>리드 플레이어</h3>
                {sync?.lead ? (
                  <p>
                    {sync.lead.name || "이름 없음"}
                    {sync.lead.isRecorder ? " · 녹화한 사람" : ""}
                    {sync.lead.entityId != null ? ` · 엔티티 ${sync.lead.entityId}` : ""}
                  </p>
                ) : (
                  <p className="muted">추출이 끝나면 리드 플레이어가 나옵니다.</p>
                )}
                {sync?.position ? (
                  <p className="mono">
                    t={sync.position.t}ms · x={round3(sync.position.x)} y={round3(sync.position.y)} z=
                    {round3(sync.position.z)}
                    {sync.position.yaw != null ? ` · yaw ${round3(sync.position.yaw)}` : ""}
                  </p>
                ) : null}
                {sync ? <p className="muted small">{sync.positionNote}</p> : null}
              </div>
              <div>
                <h3>근처 사건</h3>
                {sync && sync.events.length === 0 ? (
                  <p className="muted">
                    {sync.eventsRefined
                      ? "이 시각 근처의 다듬은 사건이 없습니다."
                      : "이 시각 근처의 체력, 피격, 사망이 없습니다."}
                  </p>
                ) : null}
                <ul className="event-list">
                  {(sync?.events ?? []).map((item) => (
                    <li key={`${item.kind}-${item.t}-${item.entityId ?? "x"}-${item.reason ?? ""}`}>
                      <span>{item.label}</span>
                      <span className="muted">{secondsText(item.t)}</span>
                      {item.source ? <span>{item.source}</span> : item.matchesLead ? <span>리드</span> : <span className="muted">다른 대상</span>}
                      {item.confidence != null ? <span className="muted">{item.confidence.toFixed(2)}</span> : null}
                      {item.health != null ? (
                        <span>
                          {item.health}
                          {item.food != null ? ` · 허기 ${item.food}` : ""}
                        </span>
                      ) : null}
                      {item.reason ? <span className="muted small">{item.reason}</span> : null}
                    </li>
                  ))}
                </ul>
                {sync?.section ? (
                  <p className="muted small">
                    이 구간({sync.section.label})의 체력 {sync.sectionEventCounts.health ?? 0}건, 피격{" "}
                    {(sync.sectionEventCounts.hurt_animation ?? 0) + (sync.sectionEventCounts.damage_event ?? 0)}건, 사망{" "}
                    {sync.sectionEventCounts.death ?? 0}건
                  </p>
                ) : null}
              </div>
            </div>
          </div>

          <div>
            <h3>구간</h3>
            {sync && sync.sections.length === 0 ? <p className="muted">아직 구간이 없습니다.</p> : null}
            <div className="row wrap">
              {(sync?.sections ?? []).map((section) => (
                <button
                  type="button"
                  key={section.id}
                  className={sync?.section?.id === section.id ? "selected" : ""}
                  onClick={() => jumpToSection(section.startMs)}
                >
                  {section.label} · {secondsText(section.startMs)}
                </button>
              ))}
            </div>
          </div>

          <div className="stack section-editor">
            <h3>시간 맞추기</h3>
            <p className="muted small">
              지금 화면이 리플레이의 몇 초인지 적고 점을 찍으세요. 한 점이면 배속은 1로 두고 시작만 밀립니다. 두 점이면
              배속도 맞춥니다. 직접 숫자를 적어도 됩니다.
            </p>
            <div className="row">
              <label>
                이 화면이 리플레이에서 (초)
                <input value={replaySeconds} onChange={(event) => setReplaySeconds(event.target.value)} inputMode="decimal" />
              </label>
              <button type="button" onClick={() => mark("a")}>
                1번 점으로
              </button>
              <button type="button" onClick={() => mark("b")}>
                2번 점으로
              </button>
            </div>
            <p className="muted small">
              1번 {pointA ? `${secondsText(pointA.videoMs)} → ${secondsText(pointA.replayMs)}` : "아직"}
              {" · "}
              2번 {pointB ? `${secondsText(pointB.videoMs)} → ${secondsText(pointB.replayMs)}` : "아직"}
            </p>
            <div className="row wrap">
              <button
                type="button"
                onClick={() =>
                  saveMapping({
                    points: [{ video_ms: videoMs, replay_ms: Math.round(Number(replaySeconds) * 1000) }],
                    speed: 1,
                  })
                }
              >
                이 화면만 맞추기
              </button>
              <button
                type="button"
                className="primary"
                disabled={!pointA || !pointB}
                onClick={() =>
                  pointA &&
                  pointB &&
                  saveMapping({
                    points: [
                      { video_ms: pointA.videoMs, replay_ms: pointA.replayMs },
                      { video_ms: pointB.videoMs, replay_ms: pointB.replayMs },
                    ],
                  })
                }
              >
                두 점으로 맞추기
              </button>
              <button type="button" onClick={() => saveMapping({ reset: true })}>
                기본값 (차이 0, 배속 1)
              </button>
            </div>
            <div className="row">
              <label>
                시작 차이 (초)
                <input value={offsetSeconds} onChange={(event) => setOffsetSeconds(event.target.value)} inputMode="decimal" />
              </label>
              <label>
                배속
                <input value={speed} onChange={(event) => setSpeed(event.target.value)} inputMode="decimal" />
              </label>
              <button
                type="button"
                onClick={() =>
                  saveMapping({
                    offset_ms: Math.round(Number(offsetSeconds) * 1000),
                    speed: Number(speed),
                  })
                }
              >
                숫자로 저장
              </button>
            </div>
            {video.mapping ? (
              <p className="muted small">
                지금 값: 시작 차이 {video.mapping.offsetMs.toLocaleString("ko-KR")}밀리초, 배속 {video.mapping.speed}.
              </p>
            ) : null}
          </div>
        </>
      ) : (
        <p className="muted">아직 분석 영상이 없습니다.</p>
      )}
      {error ? <p className="banner bad">{error}</p> : null}
    </div>
  );
}

function secondsText(ms: number): string {
  const sign = ms < 0 ? "-" : "";
  const abs = Math.abs(ms) / 1000;
  return `${sign}${abs.toLocaleString("ko-KR", { maximumFractionDigits: 2, minimumFractionDigits: 0 })}초`;
}

function round3(value: number): string {
  return Number(value).toLocaleString("ko-KR", { maximumFractionDigits: 3 });
}
