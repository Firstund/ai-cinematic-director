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
  lm_studio_model: string;
  segment_event_weight?: number;
  segment_visual_weight?: number;
  segment_min_ms?: number;
  segment_tolerance_ms?: number;
  segment_use_ai?: boolean;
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
  configured_model?: string;
  model_listed?: boolean;
  model_loaded?: boolean | null;
  model_vision?: boolean | null;
  model_context_length?: number | null;
  model_context_exposed?: boolean;
  resolved_model?: string | null;
  model_exact?: boolean;
  model_autoselected?: boolean;
  model_choices?: { id: string; display_name: string | null; loaded: boolean; vision: boolean }[];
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
  progress_detail: string | null;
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

export type PositionSpan = {
  startMs: number;
  endMs: number;
  sampleCount: number;
  grouping: string;
  gapMs: number;
};

export type Player = {
  role: "recorder" | "other" | string;
  name: string | null;
  uuid: string;
  entityId: number | null;
  entityIdSource: string | null;
  entityIdNote?: string | null;
  nameRecorded: boolean;
  positionSpans: PositionSpan[];
  positionSampleCount: number;
  headSampleCount: number;
  initialState: {
    positionSampleCount: number;
    headSampleCount: number;
    hasPosition: boolean;
    lastPosition: Record<string, unknown> | null;
  };
};

export type PlayersResponse = {
  replayId: string;
  players: Player[];
  recorder: { name: string | null; uuid: string; entityId: number | null } | null;
  timeModel: TimeModel;
  spanGapNote: string;
  meta: Record<string, unknown>;
};

export type TimeModel = {
  durationMs: number;
  packetsTotal: number;
  packetsAtT0: number;
  packetsAfterT0: number;
  lastPacketTimeMs: number;
  t0IsInitialState: boolean;
  note: string;
  unverified: string;
};

export type EventCounts = {
  health: number;
  death: number;
  combat: number;
  animation: number;
  hurtAnimation: number;
  damageEvent: number;
  sound: number;
  blockChange: number;
};

export type PlayerChoice = {
  uuid: string;
  name: string | null;
  entityId: number | null;
  role: string;
  coverage: "none" | "partial" | "full" | string;
  selectable: boolean;
};

export type TimelineSection = {
  id: string;
  startMs: number;
  endMs: number;
  label: string;
  leadPlayerUuid: string | null;
  lead: { role: string; name: string | null; uuid: string; entityId: number | null } | null;
  leadCoverage: "none" | "partial" | "full" | string;
  leadWarning: string | null;
  usable: boolean;
  overlaps: boolean;
  playerChoices: PlayerChoice[];
  kind: string | null;
  source: string;
  confidence: string | null;
  locked: boolean;
  leadLocked: boolean;
  evidence: { ref?: string; t?: number; kind?: string; note?: string }[];
  leadWhy: string[];
  leadAmbiguous: boolean;
  fusionNotice?: string | null;
  boundaries?: { replay_ms: number; sources: string[]; score?: number; reason?: string; fallback?: string | null }[];
};

export type TimelineDocument = {
  format: string;
  formatVersion: number;
  notReplayModFormat: boolean;
  note: string;
  projectId: string;
  replayId: string;
  sha256: string;
  durationMs: number;
  timeModel: TimeModel;
  counts: { entities?: number; moddedEntitiesUnnamed?: number; gameplay: EventCounts; initialState: EventCounts };
  meta: Record<string, unknown>;
  recorder: { name: string | null; uuid: string; entityId: number | null } | null;
  spanGapNote: string;
  players: Player[];
  sections: TimelineSection[];
};

export type KeyMoment = {
  replay_ms: number;
  what: string;
  evidence: string[];
  videoTimeMs?: number | null;
};

export type SceneDocument = {
  status: string;
  summary_ko?: string;
  event_type?: string;
  importance?: number;
  tension?: number;
  importance_reason?: string;
  tension_reason?: string;
  lead_player_uuid?: string | null;
  key_moments?: KeyMoment[];
  cinematic_moments?: { replay_ms: number; why: string }[];
  uncertainties?: string[];
  code_warnings?: string[];
  validation_errors?: string[];
  boundary_suggestion?: { action: string; at_ms: number | null; reason: string };
  refined_range?: { start_ms: number; end_ms: number };
};

export type SceneAnalysis = {
  id: string;
  sectionId: string;
  version: number;
  status: "ok" | "failed" | string;
  model: string;
  promptVersion: string;
  createdAt: string;
  error: string | null;
  document: SceneDocument;
};

export type BoundaryProposal = {
  id: string;
  projectId: string;
  replayId: string;
  sectionId: string;
  analysisId: string;
  action: string;
  payload: { action: string; at_ms?: number | null; start_ms?: number | null; end_ms?: number | null; reason?: string };
  validation: { acceptable: boolean; blocked: boolean; reasons: string[]; gameSupported: boolean; supportNote: string };
  status: string;
  createdAt: string;
  decidedAt: string | null;
};

export type AnalysisBundle = {
  analyses: SceneAnalysis[];
  proposals: BoundaryProposal[];
};

export type FsEntry = { name: string; path: string; kind: "dir" | "mcpr" | "mp4" };

export type VideoProbe = {
  durationSec: number;
  durationMs: number;
  fps: number | null;
  fpsSource: string | null;
  width: number;
  height: number;
  codec: string | null;
  formatName: string | null;
  formatTags: Record<string, string>;
  renderMetadata: null;
  renderMetadataNote: string;
};

export type TimeMapping = {
  format: string;
  formatVersion: number;
  notReplayModFormat: boolean;
  note: string;
  formula: string;
  offsetMs: number;
  speed: number;
  method: string;
  points: { videoMs: number; replayMs: number }[];
  replayId: string | null;
};

export type AnalysisVideo = {
  id: string;
  projectId: string;
  replayId: string | null;
  jobId: string | null;
  originalPath: string;
  originalFilename: string;
  copyPath: string;
  sha256: string;
  sizeBytes: number;
  importedAt: string;
  probe: VideoProbe;
  mapping: TimeMapping | null;
};

export type SyncEvent = {
  t: number;
  kind: string;
  label: string;
  matchesLead: boolean;
  deltaMs: number;
  health: number | null;
  food: number | null;
  entityId: number | null;
  source: string | null;
  provenance?: string[];
  confidence?: number | null;
  reason?: string | null;
  visuallyConfirmed?: boolean;
  fallback?: string | null;
};

export type RefinedEvent = {
  id: string;
  t: number;
  kind: string;
  label: string;
  provenance: string[];
  provenanceLabel: string;
  confidence: number;
  reason: string;
  visuallyConfirmed: boolean;
  recordRef: string | null;
  recordKind: string | null;
  fallback: string | null;
  tRecord: number | null;
};

export type EventRefinement = {
  active: boolean;
  stale: boolean;
  version: number | null;
  versions: number[];
  notice: string | null;
  model: string | null;
  droppedNoise: number;
  events: RefinedEvent[];
};

export type SyncSection = {
  id: string;
  startMs: number;
  endMs: number;
  label: string;
  leadPlayerUuid: string | null;
};

export type SyncLookup = {
  videoId: string;
  replayId: string | null;
  projectId: string;
  videoTimeMs: number;
  replayTimeMs: number;
  replayDurationMs: number | null;
  videoDurationMs: number;
  replayInRange: boolean;
  mediaUrl: string;
  mapping: {
    offsetMs: number;
    speed: number;
    method: string;
    formula: string | null;
    note: string | null;
  };
  frame: {
    index: number;
    file: string;
    url: string;
    videoTimeMs: number;
    replayTimeMs: number;
    width: number | null;
    height: number | null;
  } | null;
  lead: { uuid: string; name: string | null; entityId: number | null; role: string | null; isRecorder: boolean } | null;
  position: {
    t: number;
    x: number;
    y: number;
    z: number;
    yaw: number | null;
    pitch: number | null;
    headYaw: number | null;
    source: string | null;
    sampleAgeMs: number;
  } | null;
  positionNote: string;
  events: SyncEvent[];
  eventsRefined?: boolean;
  eventWindowMs: number;
  section: SyncSection | null;
  sectionEventCounts: Record<string, number>;
  sections: SyncSection[];
};

export type FsListing = {
  path: string;
  parent: string | null;
  roots: string[];
  entries: FsEntry[];
  truncated: boolean;
};
