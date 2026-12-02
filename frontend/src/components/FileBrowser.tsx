import { useEffect, useState } from "react";
import { ApiError, listDirectory } from "../api";
import type { FsListing } from "../types";

export function FileBrowser({
  onSelect,
  onClose,
  accept = "mcpr",
}: {
  onSelect: (path: string) => void;
  onClose: () => void;
  accept?: "mcpr" | "mp4";
}) {
  const [listing, setListing] = useState<FsListing | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function open(path?: string) {
    setError(null);
    try {
      setListing(await listDirectory(path, accept));
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "폴더를 열지 못했습니다.");
    }
  }

  useEffect(() => {
    open().catch(() => undefined);
  }, []);

  return (
    <div className="browser" role="dialog" aria-label={accept === "mp4" ? "영상 파일 찾기" : "리플레이 파일 찾기"}>
      <div className="browser-bar">
        <strong>{accept === "mp4" ? "영상 파일 찾기" : "리플레이 파일 찾기"}</strong>
        <button type="button" onClick={onClose}>
          닫기
        </button>
      </div>
      <p className="path-line">{listing?.path || "폴더를 여는 중…"}</p>
      <div className="row wrap">
        <button type="button" disabled={!listing?.parent} onClick={() => listing?.parent && open(listing.parent)}>
          위로
        </button>
        {listing?.roots.map((root) => (
          <button type="button" key={root} onClick={() => open(root)}>
            {root}
          </button>
        ))}
      </div>
      {error ? <p className="banner bad">{error}</p> : null}
      <ul className="browser-list">
        {listing?.entries.map((entry) => (
          <li key={entry.path}>
            {entry.kind === "dir" ? (
              <button type="button" className="linkish" onClick={() => open(entry.path)}>
                {entry.name}
              </button>
            ) : (
              <button type="button" className="linkish file" onClick={() => onSelect(entry.path)}>
                {entry.name}
              </button>
            )}
          </li>
        ))}
      </ul>
      {listing && listing.entries.length === 0 ? (
        <p className="muted">
          {accept === "mp4"
            ? "이 폴더에는 하위 폴더나 MP4 파일이 없습니다."
            : "이 폴더에는 하위 폴더나 .mcpr 파일이 없습니다."}
        </p>
      ) : null}
      {listing?.truncated ? <p className="muted">항목이 많아 앞부분만 보여 줍니다.</p> : null}
    </div>
  );
}
