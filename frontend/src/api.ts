import type { Checkpoint, FsListing, Job, JobLog, LmStatus, Project, Replay, Settings } from "./types";

export class ApiError extends Error {
  status: number;
  code?: string;

  constructor(message: string, status: number, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(path, { ...init, headers });
  const text = await response.text();
  const body = text ? (JSON.parse(text) as { detail?: string; code?: string }) : null;
  if (!response.ok) {
    throw new ApiError(body?.detail || "요청이 실패했습니다.", response.status, body?.code);
  }
  return body as T;
}

export const getSettings = () => api<Settings>("/api/settings");
export const getLmStatus = () => api<LmStatus>("/api/lmstudio/status");
export const listProjects = () => api<Project[]>("/api/projects");
export const getProject = (id: string) => api<Project>(`/api/projects/${id}`);
export const listReplays = (id: string) => api<Replay[]>(`/api/projects/${id}/replays`);
export const listJobs = (id: string) => api<Job[]>(`/api/projects/${id}/jobs`);
export const listDirectory = (path?: string, kind: "mcpr" | "mp4" = "mcpr") => {
  const params = new URLSearchParams({ kind });
  if (path) params.set("path", path);
  return api<FsListing>(`/api/fs/list?${params.toString()}`);
};

export function subscribeJob(
  jobId: string,
  handlers: {
    snapshot: (job: Job) => void;
    log: (row: JobLog) => void;
    checkpoint: (row: Checkpoint) => void;
    status: (row: Partial<Job> & { status: Job["status"] }) => void;
    done: (row: { status: Job["status"]; error: string | null; result: Job["result"] }) => void;
    error: () => void;
  },
): () => void {
  const source = new EventSource(`/api/jobs/${jobId}/events`);
  let finished = false;
  const listen = <T>(name: string, fn: (data: T) => void) => {
    source.addEventListener(name, (event) => {
      fn(JSON.parse((event as MessageEvent).data) as T);
    });
  };
  listen<Job>("snapshot", handlers.snapshot);
  listen<JobLog>("log", handlers.log);
  listen<Checkpoint>("checkpoint", handlers.checkpoint);
  listen<Partial<Job> & { status: Job["status"] }>("status", handlers.status);
  source.addEventListener("done", (event) => {
    finished = true;
    handlers.done(JSON.parse((event as MessageEvent).data));
    source.close();
  });
  source.onerror = () => {
    if (!finished) {
      handlers.error();
    }
  };
  return () => source.close();
}
