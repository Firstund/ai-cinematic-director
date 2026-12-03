import { useCallback, useEffect, useState } from "react";
import { api, getSettings } from "../api";
import type { AnalysisBundle, BoundaryProposal, Job, SceneAnalysis, Settings, TimelineDocument } from "../types";

const KIND_KO: Record<string, string> = {
  combat: "전투",
  chase: "추격",
  flee: "도주",
  encounter: "몬스터 조우",
  build: "건축",
  explore: "탐험",
  rest: "휴식",
  interaction: "플레이어 상호작용",
  pickup: "아이템 획득",
  unknown: "불확실",
};

const SOURCE_KO: Record<string, string> = {
  event: "기록",
  visual: "화면",
  ai: "AI 확인",
};

const ACTION_KO: Record<string, string> = {
  split: "나누기",
  merge_next: "다음 구간과 합치기",
  trim: "경계 다듬기",
  keep: "유지",
};

export function AnalysisPanel({
  projectId,
  replayId,
  refreshKey,
  onJob,
  onSeek,
  onChanged,
}: {
  projectId: string;
  replayId: string;
  refreshKey: string;
  onJob: (jobId: string) => void;
  onSeek: (videoMs: number) => void;
  onChanged: () => void;
}) {
  const [timeline, setTimeline] = useState<TimelineDocument | null>(null);
  const [bundle, setBundle] = useState<AnalysisBundle | null>(null);
  const [backupCount, setBackupCount] = useState(0);
  const [eventWeight, setEventWeight] = useState("1");
  const [visualWeight, setVisualWeight] = useState("1");
  const [minSeconds, setMinSeconds] = useState("3");
  const [toleranceSeconds, setToleranceSeconds] = useState("2");
  const [useAi, setUseAi] = useState(true);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [missing, setMissing] = useState(false);

  const reload = useCallback(async () => {
    try {
      const next = await api<TimelineDocument>(
        `/api/projects/${projectId}/timeline?replay_id=${encodeURIComponent(replayId)}`,
      );
      setTimeline(next);
      setMissing(false);
      const analyses = await api<AnalysisBundle>(
        `/api/projects/${projectId}/analyses?replay_id=${encodeURIComponent(replayId)}`,
      );
      setBundle(analyses);
      const resets = await api<{ backups: { version: number }[] }>(
        `/api/projects/${projectId}/timeline/resets?replay_id=${encodeURIComponent(replayId)}`,
      );
      setBackupCount(resets.backups.length);
      const settings = await getSettings();
      if (settings.segment_event_weight != null) setEventWeight(String(settings.segment_event_weight));
      if (settings.segment_visual_weight != null) setVisualWeight(String(settings.segment_visual_weight));
      if (settings.segment_min_ms != null) setMinSeconds(String(settings.segment_min_ms / 1000));
      if (settings.segment_tolerance_ms != null) setToleranceSeconds(String(settings.segment_tolerance_ms / 1000));
      if (settings.segment_use_ai != null) setUseAi(settings.segment_use_ai);
      setSelected((current) =>
        next.sections.some((item) => item.id === current) ? current : (next.sections[0]?.id ?? null),
      );
      setError(null);
    } catch (exc) {
      const message = exc instanceof Error ? exc.message : "분석을 읽지 못했습니다.";
      if (message.includes("추출")) {
        setMissing(true);
        setTimeline(null);
        setError(null);
        return;
      }
      setError(message);
    }
  }, [projectId, replayId]);

  useEffect(() => {
    reload().catch(() => undefined);
  }, [reload, refreshKey]);

  async function resetSections() {
    if (!timeline) return;
    const total = timeline.sections.length;
    const locked = timeline.sections.filter((item) => item.locked || item.source === "user").length;
    const ok = window.confirm(
      `구간 ${total}개를 지웁니다. 이 중 잠긴 구간은 ${locked}개입니다.\n` +
        "AI 분석 결과와 경계 제안도 함께 지우고, 분석 캐시도 비웁니다.\n" +
        "지우기 전에 백업을 남깁니다. 이후 '최근 백업으로 되돌리기'로 복구할 수 있습니다.\n" +
        "원본 리플레이, 추출된 게임 데이터, 가져온 영상, 뽑은 프레임은 지우지 않습니다.\n" +
        "계속할까요?",
    );
    if (!ok) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api<{ timeline: TimelineDocument; backupVersion: number; deletedSections: number }>(
        `/api/projects/${projectId}/timeline/reset`,
        { method: "POST", body: JSON.stringify({ replay_id: replayId }) },
      );
      setTimeline(result.timeline);
      setSelected(result.timeline.sections[0]?.id ?? null);
      onChanged();
      await reload();
      setError(null);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "구간을 초기화하지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  async function restoreLatest() {
    const ok = window.confirm(
      "최근 백업의 구간, AI 분석, 경계 제안을 되돌립니다. 지금 화면에 있는 구간은 그 백업으로 바뀝니다.",
    );
    if (!ok) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api<{ timeline: TimelineDocument }>(`/api/projects/${projectId}/timeline/restore`, {
        method: "POST",
        body: JSON.stringify({ replay_id: replayId }),
      });
      setTimeline(result.timeline);
      setSelected(result.timeline.sections[0]?.id ?? null);
      onChanged();
      await reload();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "백업을 되돌리지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  async function saveSegmentSettings() {
    const current = await getSettings();
    await api<Settings>("/api/settings", {
      method: "PUT",
      body: JSON.stringify({
        lm_studio_base_url: current.lm_studio_base_url,
        segment_event_weight: Number(eventWeight),
        segment_visual_weight: Number(visualWeight),
        segment_min_ms: Math.round(Number(minSeconds) * 1000),
        segment_tolerance_ms: Math.round(Number(toleranceSeconds) * 1000),
        segment_use_ai: useAi,
      }),
    });
  }

  async function segment() {
    setBusy(true);
    setError(null);
    try {
      await saveSegmentSettings();
      const job = await api<Job>(`/api/projects/${projectId}/timeline/segment-job`, {
        method: "POST",
        body: JSON.stringify({ replay_id: replayId }),
      });
      onJob(job.id);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "구간을 나누지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  async function analyze(sectionIds: string[] | "all") {
    setBusy(true);
    setError(null);
    try {
      const body: { replay_id: string; section_ids?: string[] } = { replay_id: replayId };
      if (sectionIds !== "all") body.section_ids = sectionIds;
      const job = await api<Job>(`/api/projects/${projectId}/analyze`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      onJob(job.id);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "AI 분석을 시작하지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  async function decide(proposal: BoundaryProposal, accept: boolean) {
    setBusy(true);
    setError(null);
    try {
      await api(accept ? `/api/boundary-proposals/${proposal.id}/accept` : `/api/boundary-proposals/${proposal.id}/reject`, {
        method: "POST",
      });
      onChanged();
      await reload();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "제안을 처리하지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  if (missing) {
    return (
      <div className="panel">
        <h2>AI 분석</h2>
        <p className="muted">추출이 끝나면 여기서 사건 구간을 나누고, 프레임을 모델에 보낼 수 있습니다.</p>
      </div>
    );
  }

  const section = timeline?.sections.find((item) => item.id === selected) ?? null;
  const boundaryLines =
    timeline?.sections.flatMap((item) =>
      (item.boundaries ?? []).map((boundary) => ({ ...boundary, sectionLabel: item.label })),
    ) ?? [];
  const analysis = bundle?.analyses.find((item) => item.sectionId === section?.id) ?? null;
  const proposals = (bundle?.proposals ?? []).filter((item) => item.sectionId === section?.id);

  return (
    <div className="panel">
      <div className="row spread">
        <h2>AI 분석</h2>
        <div className="row wrap">
          <button type="button" onClick={segment} disabled={busy}>
            사건으로 나누기
          </button>
          <button type="button" onClick={resetSections} disabled={busy || !timeline?.sections.length}>
            구간 초기화
          </button>
          <button type="button" onClick={restoreLatest} disabled={busy || backupCount === 0}>
            최근 백업으로 되돌리기
          </button>
          <button type="button" onClick={() => analyze("all")} disabled={busy || !timeline?.sections.length}>
            모든 구간 AI 분석
          </button>
          <button type="button" className="primary" onClick={() => section && analyze([section.id])} disabled={busy || !section}>
            선택한 구간 AI 분석
          </button>
        </div>
      </div>
      <p className="lead">
        사건으로 나누기는 게임 기록과 화면 변화를 함께 보고, 애매한 경계만 모델에 확인합니다. 영상 파일 자체는 보내지 않습니다.
        직접 고친 구간은 잠겨 있어서 다시 나눠도 덮어쓰지 않습니다. 장면 분석이 제안한 경계는 적용을 눌러야 바뀝니다.
      </p>
      <p className="muted small">
        구간 나누기는 게임 기록과 화면 변화를 같이 보고, 애매한 경계만 모델에 확인합니다. 프레임이 있는데 다듬은
        사건이 없으면 나누기 전에 영상과 함께 사건을 먼저 다듬습니다. 진행과 취소는 아래 작업
        칸에 있습니다. 영상이 길면 몇 분 걸릴 수 있습니다.
      </p>
      <details>
        <summary>나누기 설정</summary>
        <div className="row wrap">
          <label>
            기록 가중치
            <input value={eventWeight} onChange={(event) => setEventWeight(event.target.value)} inputMode="decimal" />
          </label>
          <label>
            화면 가중치
            <input value={visualWeight} onChange={(event) => setVisualWeight(event.target.value)} inputMode="decimal" />
          </label>
          <label>
            최소 길이 (초)
            <input value={minSeconds} onChange={(event) => setMinSeconds(event.target.value)} inputMode="decimal" />
          </label>
          <label>
            같은 경계로 볼 간격 (초)
            <input value={toleranceSeconds} onChange={(event) => setToleranceSeconds(event.target.value)} inputMode="decimal" />
          </label>
          <label className="check">
            <input type="checkbox" checked={useAi} onChange={(event) => setUseAi(event.target.checked)} />
            애매한 경계는 AI가 확인
          </label>
          <button type="button" disabled={busy} onClick={() => saveSegmentSettings().catch((exc: unknown) => setError(exc instanceof Error ? exc.message : "저장하지 못했습니다."))}>
            설정 저장
          </button>
        </div>
      </details>
      {timeline?.sections.find((item) => item.fusionNotice)?.fusionNotice ? (
        <p className="banner warn">{timeline.sections.find((item) => item.fusionNotice)?.fusionNotice}</p>
      ) : null}
      {error ? <p className="banner bad">{error}</p> : null}
      {timeline ? (
        <div className="row wrap">
          {timeline.sections.map((item) => (
            <button
              type="button"
              key={item.id}
              className={item.id === section?.id ? "selected" : ""}
              onClick={() => setSelected(item.id)}
            >
              {item.label}
              {item.locked ? " · 잠김" : ""}
            </button>
          ))}
        </div>
      ) : null}
      {boundaryLines.length ? (
        <ul className="notes">
          {boundaryLines.map((item) => (
            <li key={`${item.sectionLabel}-${item.replay_ms}-${item.reason}`}>
              {item.sectionLabel} 시작 {(item.replay_ms / 1000).toFixed(1)}초 ·{" "}
              {item.sources.map((source) => SOURCE_KO[source] ?? source).join("+")} · {item.reason}
              {item.fallback ? ` (${item.fallback})` : ""}
            </li>
          ))}
        </ul>
      ) : null}
      {section ? (
        <SectionResult sectionLabel={section.label} locked={section.locked} analysis={analysis} proposals={proposals} busy={busy} onSeek={onSeek} onDecide={decide} />
      ) : (
        <p className="muted">구간이 없습니다. 사건으로 나누기를 누르세요.</p>
      )}
    </div>
  );
}

function SectionResult({
  sectionLabel,
  locked,
  analysis,
  proposals,
  busy,
  onSeek,
  onDecide,
}: {
  sectionLabel: string;
  locked: boolean;
  analysis: SceneAnalysis | null;
  proposals: BoundaryProposal[];
  busy: boolean;
  onSeek: (videoMs: number) => void;
  onDecide: (proposal: BoundaryProposal, accept: boolean) => void;
}) {
  if (!analysis) {
    return <p className="muted">{sectionLabel}의 분석이 아직 없습니다.</p>;
  }
  const doc = analysis.document;
  if (analysis.status !== "ok") {
    return (
      <div className="stack">
        <p className="banner bad">{analysis.error || "이 구간 분석은 실패했습니다. 응답을 고쳐서 저장하지 않았습니다."}</p>
        {doc.validation_errors?.length ? (
          <ul className="notes">
            {doc.validation_errors.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        ) : null}
        <p className="muted small">
          {analysis.model} · 프롬프트 {analysis.promptVersion} · 버전 {analysis.version}
        </p>
      </div>
    );
  }
  return (
    <div className="stack">
      <p>
        <strong>{KIND_KO[doc.event_type || ""] || doc.event_type}</strong>
        {locked ? " · 잠긴 구간" : ""}
      </p>
      <p>{doc.summary_ko}</p>
      <div className="meter-row">
        <Meter label="중요도" value={doc.importance ?? 0} reason={doc.importance_reason} />
        <Meter label="긴장" value={doc.tension ?? 0} reason={doc.tension_reason} />
      </div>
      <div>
        <h3>핵심 순간</h3>
        {(doc.key_moments ?? []).length === 0 ? <p className="muted">없습니다.</p> : null}
        <ul className="event-list">
          {(doc.key_moments ?? []).map((moment) => (
            <li key={`${moment.replay_ms}-${moment.what}`}>
              <button
                type="button"
                disabled={moment.videoTimeMs == null}
                onClick={() => moment.videoTimeMs != null && onSeek(moment.videoTimeMs)}
              >
                {(moment.replay_ms / 1000).toFixed(1)}초
              </button>
              <span>{moment.what}</span>
            </li>
          ))}
        </ul>
      </div>
      {(doc.cinematic_moments ?? []).length ? (
        <div>
          <h3>연출로 볼 만한 순간</h3>
          <ul className="notes">
            {(doc.cinematic_moments ?? []).map((moment) => (
              <li key={`${moment.replay_ms}-${moment.why}`}>
                {(moment.replay_ms / 1000).toFixed(1)}초 · {moment.why}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {(doc.uncertainties ?? []).length ? (
        <div>
          <h3>불확실한 점</h3>
          <ul className="notes">
            {(doc.uncertainties ?? []).map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {(doc.code_warnings ?? []).length ? (
        <div>
          {doc.code_warnings?.map((item) => (
            <p key={item} className="banner warn">
              {item}
            </p>
          ))}
        </div>
      ) : null}
      <div>
        <h3>경계 제안</h3>
        {proposals.length === 0 ? <p className="muted">대기 중인 제안이 없습니다.</p> : null}
        {proposals.map((proposal) => (
          <article key={proposal.id} className="stack section-editor">
            <p>
              <strong>{ACTION_KO[proposal.action] || proposal.action}</strong> · {statusKo(proposal.status)}
            </p>
            <p>{proposal.payload.reason}</p>
            <p className="muted small">{proposal.validation.supportNote}</p>
            {proposal.validation.reasons.map((reason) => (
              <p key={reason} className="banner warn">
                {reason}
              </p>
            ))}
            {proposal.status === "pending" ? (
              <div className="row">
                <button type="button" className="primary" disabled={busy || !proposal.validation.acceptable} onClick={() => onDecide(proposal, true)}>
                  적용
                </button>
                <button type="button" disabled={busy} onClick={() => onDecide(proposal, false)}>
                  거절
                </button>
              </div>
            ) : null}
          </article>
        ))}
      </div>
      <p className="muted small">
        {analysis.model} · 프롬프트 {analysis.promptVersion} · 버전 {analysis.version} · {analysis.createdAt}
        . 이 환경에서 실제 모델 품질을 확인하지는 않았습니다.
      </p>
    </div>
  );
}

function Meter({ label, value, reason }: { label: string; value: number; reason?: string }) {
  const width = Math.max(0, Math.min(100, Math.round(value * 100)));
  return (
    <div>
      <p>
        {label} {value.toFixed(2)}
      </p>
      <div className="coverage" aria-hidden="true">
        <span className="coverage-fill" style={{ left: 0, width: `${width}%` }} />
      </div>
      {reason ? <p className="muted small">{reason}</p> : null}
    </div>
  );
}

function statusKo(status: string): string {
  if (status === "pending") return "대기";
  if (status === "accepted") return "적용함";
  if (status === "rejected") return "거절함";
  if (status === "blocked") return "잠긴 구간이라 적용 불가";
  if (status === "invalid") return "검사에서 거절됨";
  if (status === "superseded") return "새 제안으로 대체됨";
  return status;
}
