import { FormEvent, useEffect, useState } from "react";
import { ApiError, api, listProjects } from "../api";
import type { Project } from "../types";

export function HomePage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function reload() {
    setProjects(await listProjects());
  }

  useEffect(() => {
    reload().catch((exc: unknown) => setError(exc instanceof Error ? exc.message : "목록을 읽지 못했습니다."));
  }, []);

  async function onCreate(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const project = await api<Project>("/api/projects", {
        method: "POST",
        body: JSON.stringify({ name }),
      });
      window.location.hash = `#/projects/${project.id}`;
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "프로젝트를 만들지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="stack">
      <div className="panel">
        <h1>프로젝트</h1>
        <p className="lead">
          리플레이와 분석용 영상을 프로젝트로 두고, 같은 시각의 화면과 게임 정보를 함께 봅니다. 파일을 넣은 뒤
          플레이어를 추출하고, 구간마다 리드를 고릅니다.
        </p>
        <form className="row" onSubmit={onCreate}>
          <label className="grow">
            이름
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="예: 새로운 세계 1화"
              maxLength={200}
              required
            />
          </label>
          <button className="primary" type="submit" disabled={busy}>
            프로젝트 만들기
          </button>
        </form>
        {error ? <p className="banner bad">{error}</p> : null}
      </div>

      <div className="panel">
        <h2>만든 프로젝트</h2>
        {projects.length === 0 ? (
          <p className="muted">아직 없습니다. 위에서 이름을 입력하고 만들어 보세요.</p>
        ) : (
          <ul className="project-list">
            {projects.map((project) => (
              <li key={project.id}>
                <a href={`#/projects/${project.id}`}>
                  <strong>{project.name}</strong>
                  <span>{formatWhen(project.created_at)}</span>
                </a>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

function formatWhen(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString("ko-KR");
}
