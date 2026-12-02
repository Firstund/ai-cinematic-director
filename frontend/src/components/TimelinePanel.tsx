import { FormEvent, useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api";
import { formatMs } from "./PlayersPanel";
import type { Player, PlayerChoice, TimelineDocument, TimelineSection } from "../types";

export function TimelinePanel({
  projectId,
  replayId,
  refreshKey,
}: {
  projectId: string;
  replayId: string;
  refreshKey: string;
}) {
  const [data, setData] = useState<TimelineDocument | null>(null);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      const next = await api<TimelineDocument>(
        `/api/projects/${projectId}/timeline?replay_id=${encodeURIComponent(replayId)}`,
      );
      setData(next);
      setMissing(false);
      setError(null);
      setSelected((current) => current ?? next.sections[0]?.id ?? null);
    } catch (exc) {
      if (exc instanceof ApiError && (exc.code === "no_extraction" || exc.status === 404)) {
        setData(null);
        setMissing(true);
        setError(null);
        return;
      }
      setError(exc instanceof Error ? exc.message : "타임라인을 읽지 못했습니다.");
    }
  }, [projectId, replayId]);

  useEffect(() => {
    reload().catch((exc: unknown) => setError(exc instanceof Error ? exc.message : "타임라인을 읽지 못했습니다."));
  }, [reload, refreshKey]);

  async function apply(path: string, body: unknown, method = "POST") {
    setError(null);
    try {
      const next = await api<TimelineDocument>(path, { method, body: JSON.stringify(body) });
      setData(next);
      return next;
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "구간을 저장하지 못했습니다.");
      return null;
    }
  }

  if (missing) {
    return (
      <div className="panel">
        <h2>타임라인</h2>
        <p className="muted">추출이 끝나면 여기에서 구간마다 리드 플레이어를 고릅니다.</p>
      </div>
    );
  }

  const duration = data?.durationMs || 1;
  const section = data?.sections.find((item) => item.id === selected) ?? data?.sections[0] ?? null;
  const initial = data?.counts.initialState;
  const gameplay = data?.counts.gameplay;

  return (
    <div className="panel">
      <div className="row spread">
        <h2>타임라인과 리드</h2>
        {data ? (
          <button
            type="button"
            onClick={async () => {
              const start = Math.floor(duration / 2);
              const next = await apply(`/api/projects/${projectId}/timeline/sections`, {
                replay_id: replayId,
                start_ms: start,
                end_ms: duration,
              });
              const created = next?.sections[next.sections.length - 1];
              if (created) setSelected(created.id);
            }}
          >
            구간 추가
          </button>
        ) : null}
      </div>
      <p className="lead">
        구간마다 카메라를 따라갈 리드 플레이어를 고릅니다. 기본은 녹화한 사람입니다. 그 구간에 위치 기록이 없는
        플레이어는 고를 수 없습니다. 이름을 고치거나 시간을 바꾸면 그 구간은 잠겨서, 사건으로 다시 나눠도 덮어쓰지
        않습니다.
      </p>
      {data ? <p className="muted small">{data.note}</p> : null}
      {error ? <p className="banner bad">{error}</p> : null}
      {data ? (
        <>
          <div className="t0-note">
            <strong>t=0 초기 상태</strong>
            <p>{data.timeModel.note}</p>
            <p className="small">{data.timeModel.unverified}</p>
            <p className="small">
              패킷 {data.timeModel.packetsAtT0.toLocaleString("ko-KR")}개가 시각 0이고, 재생 중 패킷은{" "}
              {data.timeModel.packetsAfterT0.toLocaleString("ko-KR")}개입니다. 시각 0의 체력·사망·피격·소리·블록 변경은
              아래 구간의 사건이 아닙니다.
            </p>
            {initial && gameplay ? (
              <p className="small">
                시각 0: 체력 {initial.health}, 사망 {initial.death}, 애니메이션 {initial.animation}, 피격{" "}
                {initial.hurtAnimation + initial.damageEvent}, 소리 {initial.sound}, 블록 {initial.blockChange}. 재생 중: 체력{" "}
                {gameplay.health}, 사망 {gameplay.death}, 애니메이션 {gameplay.animation}, 피격{" "}
                {gameplay.hurtAnimation + gameplay.damageEvent}, 소리 {gameplay.sound}, 블록 {gameplay.blockChange}.
              </p>
            ) : null}
          </div>
          <div className="timeline" aria-label="촬영 구간">
            {data.sections.map((item) => (
              <button
                key={item.id}
                type="button"
                className={
                  "section-block" +
                  (item.id === section?.id ? " selected" : "") +
                  (item.leadCoverage === "partial" ? " partial" : "") +
                  (item.leadCoverage === "none" || !item.usable ? " blocked" : "")
                }
                style={{
                  left: `${(item.startMs / duration) * 100}%`,
                  width: `${Math.max(1.5, ((item.endMs - item.startMs) / duration) * 100)}%`,
                }}
                onClick={() => setSelected(item.id)}
              >
                <strong>{item.label}</strong>
                <span>
                  {item.lead?.name || "리드 없음"}
                  {item.locked ? " · 잠김" : ""}
                </span>
              </button>
            ))}
          </div>
          <div className="timeline-scale">
            <span>0초</span>
            <span>{formatMs(data.durationMs)}</span>
          </div>
          {section ? (
            <SectionEditor
              section={section}
              player={data.players.find((item) => item.uuid === section.leadPlayerUuid) ?? null}
              duration={data.durationMs}
              onSave={(body) => apply(`/api/timeline/sections/${section.id}`, body, "PATCH")}
              onSplit={async () => {
                const next = await apply(`/api/timeline/sections/${section.id}/split`, {});
                if (next) setSelected(next.sections[next.sections.length - 1]?.id ?? section.id);
              }}
              onDelete={async () => {
                const next = await apply(`/api/timeline/sections/${section.id}`, {}, "DELETE");
                setSelected(next?.sections[0]?.id ?? null);
              }}
            />
          ) : (
            <p className="muted">구간이 없습니다. 구간 추가로 만드세요.</p>
          )}
        </>
      ) : null}
    </div>
  );
}

function SectionEditor({
  section,
  player,
  duration,
  onSave,
  onSplit,
  onDelete,
}: {
  section: TimelineSection;
  player: Player | null;
  duration: number;
  onSave: (body: Record<string, unknown>) => Promise<TimelineDocument | null>;
  onSplit: () => void;
  onDelete: () => void;
}) {
  const [label, setLabel] = useState(section.label);
  const [start, setStart] = useState(msToInput(section.startMs));
  const [end, setEnd] = useState(msToInput(section.endMs));

  useEffect(() => {
    setLabel(section.label);
    setStart(msToInput(section.startMs));
    setEnd(msToInput(section.endMs));
  }, [section]);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    await onSave({
      label,
      start_ms: inputToMs(start),
      end_ms: inputToMs(end),
    });
  }

  const warningClass = section.leadCoverage === "none" || !section.lead ? "bad" : section.leadCoverage === "partial" ? "warn" : "";

  return (
    <form className="stack section-editor" onSubmit={onSubmit}>
      <div className="row wrap">
        <label>
          이름
          <input value={label} onChange={(event) => setLabel(event.target.value)} maxLength={80} />
        </label>
        <label>
          시작 (초)
          <input value={start} onChange={(event) => setStart(event.target.value)} inputMode="decimal" />
        </label>
        <label>
          끝 (초)
          <input value={end} onChange={(event) => setEnd(event.target.value)} inputMode="decimal" />
        </label>
        <button type="submit">구간 저장</button>
      </div>
      <p className="muted small">길이 {formatMs(duration)}. 시각은 초로 적고, 저장할 때 밀리초로 바꿉니다.</p>
      <label>
        리드 플레이어
        <select
          value={section.leadPlayerUuid ?? ""}
          onChange={(event) => {
            const value = event.target.value;
            if (!value) {
              onSave({ clear_lead: true });
              return;
            }
            onSave({ lead_player_uuid: value });
          }}
        >
          <option value="">리드를 고르지 않음</option>
          {section.playerChoices.map((choice) => (
            <option key={choice.uuid} value={choice.uuid} disabled={!choice.selectable}>
              {choiceLabel(choice)}
            </option>
          ))}
        </select>
      </label>
      {section.kind ? (
        <p className="muted small">
          규칙 종류 {section.kind}
          {section.confidence ? ` · ${section.confidence === "provisional" ? "잠정" : section.confidence}` : ""}
          {section.locked ? " · 잠김" : " · 자동 나누기가 바꿀 수 있음"}
        </p>
      ) : null}
      {section.leadWhy.length ? (
        <ul className="notes">
          {section.leadWhy.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      ) : null}
      {section.leadWarning ? <p className={`banner ${warningClass || "warn"}`}>{section.leadWarning}</p> : null}
      {section.overlaps ? <p className="banner warn">이 구간이 다른 구간과 겹칩니다. 나중 촬영 계획은 구간마다 따로 봅니다.</p> : null}
      <CoverageTrack section={section} player={player} />
      <div className="row">
        <button type="button" onClick={onSplit}>
          이 구간 반으로 나누기
        </button>
        <button type="button" className="danger" onClick={onDelete}>
          구간 삭제
        </button>
        {section.locked ? (
          <button type="button" onClick={() => onSave({ unlock: true })}>
            잠금 해제
          </button>
        ) : null}
      </div>
    </form>
  );
}

function CoverageTrack({ section, player }: { section: TimelineSection; player: Player | null }) {
  if (!player) {
    return null;
  }
  const span = Math.max(1, section.endMs - section.startMs);
  const bars = player.positionSpans.filter((item) => item.endMs >= section.startMs && item.startMs <= section.endMs);
  return (
    <div>
      <p className="muted small">이 구간 안에서 {player.name || "이 플레이어"}의 위치 기록</p>
      <div className="coverage" aria-hidden="true">
        {bars.map((item) => {
          const leftMs = Math.max(item.startMs, section.startMs);
          const rightMs = Math.min(item.endMs, section.endMs);
          const left = ((leftMs - section.startMs) / span) * 100;
          const width = Math.max(((rightMs - leftMs) / span) * 100, 1.2);
          return <span key={`${item.startMs}-${item.endMs}`} className="coverage-fill" style={{ left: `${left}%`, width: `${width}%` }} />;
        })}
      </div>
      {bars.length === 0 ? <p className="muted small">이 구간에는 위치 샘플이 없습니다.</p> : null}
    </div>
  );
}

function choiceLabel(choice: PlayerChoice): string {
  const who = choice.role === "recorder" ? "녹화한 사람" : "다른 플레이어";
  const coverage = choice.coverage === "full" ? "이 구간 전체" : choice.coverage === "partial" ? "일부만 기록" : "위치 없음";
  const name = choice.name || "이름 없음";
  return `${name} · ${who} · ${coverage}`;
}

function msToInput(ms: number): string {
  return (ms / 1000).toFixed(3);
}

function inputToMs(value: string): number {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return 0;
  return Math.round(parsed * 1000);
}
