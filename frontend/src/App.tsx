import { useEffect, useState } from "react";
import { LmStudioPanel } from "./components/LmStudioPanel";
import { HomePage } from "./pages/HomePage";
import { ProjectPage } from "./pages/ProjectPage";

type Route = { name: "home" } | { name: "project"; id: string };

function readRoute(): Route {
  const match = window.location.hash.match(/^#\/projects\/([a-f0-9]+)$/);
  if (match) {
    return { name: "project", id: match[1] };
  }
  return { name: "home" };
}

export function App() {
  const [route, setRoute] = useState<Route>(readRoute);
  useEffect(() => {
    const onHash = () => setRoute(readRoute());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#/">
          <span className="brand-mark" aria-hidden="true" />
          AI 시네마틱 디렉터
        </a>
        <span className="phase-pill">Phase 3</span>
      </header>
      <LmStudioPanel />
      <main>{route.name === "home" ? <HomePage /> : <ProjectPage projectId={route.id} />}</main>
      <footer className="foot">
        이 프로그램은 이 컴퓨터에서만 열립니다. 원본 리플레이와 원본 영상은 수정하지 않고, 프로젝트 폴더에 복사본을 만듭니다.
      </footer>
    </div>
  );
}
