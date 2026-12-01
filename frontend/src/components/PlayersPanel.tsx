import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api";
import type { Player, PlayersResponse } from "../types";

export function PlayersPanel({
  projectId,
  replayId,
  refreshKey,
  onExtract,
}: {
  projectId: string;
  replayId: string;
  refreshKey: string;
  onExtract: () => void;
}) {
  const [data, setData] = useState<PlayersResponse | null>(null);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      const next = await api<PlayersResponse>(
        `/api/projects/${projectId}/players?replay_id=${encodeURIComponent(replayId)}`,
      );
      setData(next);
      setMissing(false);
      setError(null);
    } catch (exc) {
      if (exc instanceof ApiError && (exc.code === "no_extraction" || exc.status === 404)) {
        setData(null);
        setMissing(true);
        setError(null);
        return;
      }
      setError(exc instanceof Error ? exc.message : "플레이어를 읽지 못했습니다.");
    }
  }, [projectId, replayId]);

  useEffect(() => {
    reload().catch((exc: unknown) => setError(exc instanceof Error ? exc.message : "플레이어를 읽지 못했습니다."));
  }, [reload, refreshKey]);

  return (
    <div className="panel">
      <div className="row spread">
        <h2>플레이어</h2>
        <button type="button" className="primary" onClick={onExtract}>
          {data ? "다시 추출" : "플레이어와 사건 추출"}
        </button>
      </div>
      <p className="lead">
        녹화한 사람은 로그인 패킷의 이름입니다. 다른 플레이어는 플레이어 목록 패킷의 이름과 UUID이고, 엔티티 번호는
        같은 UUID의 스폰 패킷에서 가져옵니다. 다른 플레이어의 위치는 녹화한 사람의 시야 안에서만 기록됩니다.
      </p>
      {error ? <p className="banner bad">{error}</p> : null}
      {missing ? (
        <p className="muted">아직 추출하지 않았습니다. 위 버튼을 누르면 프로젝트 안의 복사본만 읽습니다.</p>
      ) : null}
      {data ? (
        <>
          <p className="muted small">{data.spanGapNote}</p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>이름</th>
                  <th>역할</th>
                  <th>UUID</th>
                  <th>엔티티</th>
                  <th>위치가 기록된 시간</th>
                </tr>
              </thead>
              <tbody>
                {data.players.map((player) => (
                  <PlayerRow key={player.uuid} player={player} />
                ))}
              </tbody>
            </table>
          </div>
          {data.players.length === 0 ? <p className="muted">플레이어 패킷이 없습니다.</p> : null}
        </>
      ) : null}
    </div>
  );
}

function PlayerRow({ player }: { player: Player }) {
  const spans = player.positionSpans;
  return (
    <tr>
      <td>{player.name || "이름 없음"}</td>
      <td>{player.role === "recorder" ? "녹화한 사람" : "다른 플레이어"}</td>
      <td className="mono">{player.uuid}</td>
      <td>{player.entityId == null ? "없음" : player.entityId}</td>
      <td>
        {spans.length === 0 ? (
          <span>재생 중 위치 없음</span>
        ) : (
          spans.map((span) => (
            <span key={`${span.startMs}-${span.endMs}`} className="span-chip">
              {formatMs(span.startMs)}–{formatMs(span.endMs)}
              <span className="muted"> ({span.sampleCount})</span>
            </span>
          ))
        )}
        {player.initialState.hasPosition ? <span className="span-chip">t=0 초기 좌표</span> : null}
        {player.entityIdNote ? <span className="muted small">{player.entityIdNote}</span> : null}
      </td>
    </tr>
  );
}

export function formatMs(ms: number): string {
  const seconds = ms / 1000;
  return `${seconds.toLocaleString("ko-KR", { maximumFractionDigits: 3 })}초`;
}
