export type SourceMode = "all" | "apps" | "output" | "browser";

export interface AppChoice {
  id: string;
  name: string;
}

export interface ListeningSettings {
  enabled: boolean;
  mode: SourceMode;
  applications: AppChoice[];
  output_id: string | null;
  microphone: boolean;
  retention_days: number;
}

export interface ListeningStatus {
  supported: boolean;
  can_target_apps: boolean;
  start_at_sign_in: boolean;
  settings: ListeningSettings;
  sources: (AppChoice & {active: boolean})[];
  outputs: (AppChoice & {default: boolean})[];
  message: string;
  active: string[];
  transcribing: boolean;
  audible: boolean;
}

export interface CaptureItem {
  id: string;
  source_id: string;
  source_name: string;
  started: string;
  ended: string | null;
  title: string;
  kept: boolean;
  pinned: boolean;
  tags: string[];
  collection: string;
  trim_start: number | null;
  trim_end: number | null;
  preview?: string | null;
}

export interface CaptureLine {
  utterance_id: string;
  start_ms: number;
  end_ms: number;
  final: boolean;
  text: string;
}

type NoteExcerpt = Pick<CaptureLine, "utterance_id" | "start_ms" | "text">;

export interface CaptureDetail extends CaptureItem {
  note: string;
  summary: string;
  generated: {
    summary?: string;
    summary_sources?: NoteExcerpt[];
    model?: string;
    device?: string;
    highlights: NoteExcerpt[];
    decisions: NoteExcerpt[];
    action_items: NoteExcerpt[];
  } | null;
  lines: CaptureLine[];
}

export interface NotesJob {
  state: "idle" | "preparing" | "downloading" | "generating" | "ready" | "error";
  message?: string;
  progress?: number | null;
  model: string;
  device?: string | null;
}

export type CaptureUpdate = Partial<Pick<CaptureDetail,
  "kept" | "pinned" | "title" | "tags" | "collection" | "note" | "summary" | "trim_start" | "trim_end"
>>;

export interface CaptureList {
  items: CaptureItem[];
  more: boolean;
  sources: AppChoice[];
  collections: string[];
}
