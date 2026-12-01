export type Project = {
  id: string;
  name: string;
  created_at: string;
  updated_at: string;
  workspace_dir: string;
};

export type Settings = {
  lm_studio_base_url: string;
  api_key_mode: "default_placeholder" | "custom";
};

export type NativeModel = {
  key: string | null;
  display_name: string | null;
  type: string | null;
  format: string | null;
  quantization_name: string | null;
  vision: boolean | null;
  loaded: boolean;
  loaded_context_length: number | null;
  context_length_exposed: boolean;
  max_context_length: number | null;
};

export type LmStatus = {
  reachable: boolean;
  auth_ok: boolean | null;
  base_url: string;
  api_key_mode: "default_placeholder" | "custom";
  openai_models: {
    url: string;
    http_status: number | null;
    ok: boolean;
    ids: string[];
    error: string | null;
  };
  native_models: {
    url: string;
    http_status: number | null;
    ok: boolean;
    models: NativeModel[];
    error: string | null;
  };
  vision_model_loaded: boolean | null;
  selected_vision_model: string | null;
  loaded_context_length: number | null;
  context_length_exposed: boolean;
  notes: string[];
};

export type JobStep = { name: string; label: string };

export type JobLog = {
  id: number;
  level: "info" | "warning" | "error";
  message: string;
  created_at: string;
};

export type Checkpoint = {
  step_index: number;
  step_name: string;
  created_at: string;
};

export type JobStatus =
  | "queued"
  | "running"
  | "cancel_requested"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "interrupted";

export type Job = {
  id: string;
  project_id: string;
  type: string;
  status: JobStatus;
  payload: Record<string, unknown>;
  result: Record<string, unknown> | null;
  error: string | null;
  current_step: string | null;
  progress_current: number;
  progress_total: number;
  steps: JobStep[];
  created_at: string;
  updated_at: string;
  started_at: string | null;
  finished_at: string | null;
  checkpoints: Checkpoint[];
  logs: JobLog[];
};

export type Replay = {
  id: string;
  project_id: string;
  job_id: string | null;
  original_path: string;
  entered_path: string;
  original_filename: string;
  copy_path: string;
  sha256: string;
  size_bytes: number;
  imported_at: string;
  zip_valid: boolean;
  zip_entry_count: number | null;
  metadata_present: boolean;
  metadata: Record<string, unknown> | null;
  metadata_error: string | null;
  summary: Record<string, unknown>;
  warnings: string[];
  uninterpreted_keys: string[];
};

export type FsEntry = { name: string; path: string; kind: "dir" | "mcpr" };

export type FsListing = {
  path: string;
  parent: string | null;
  roots: string[];
  entries: FsEntry[];
  truncated: boolean;
};
