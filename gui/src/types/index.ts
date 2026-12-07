/** 与后端 /api 对应的类型 */

export type CatalogKind = 'albums' | 'playlists' | 'songs' | 'artists' | 'music-videos';

export interface Track {
  id: string;
  type: string;
  name: string;
  artist: string;
  album: string;
  disc: number;
  track: number;
  durationMs: number;
  isrc: string;
  artwork: string;
  traits: string[];
  hasLyrics: boolean;
  hasTimeSyncedLyrics: boolean;
  explicit: boolean;
  releaseDate: string;
  genre: string;
  playable: boolean;
  isVideo: boolean;
  albumId?: string;
}

export interface Collection {
  id: string;
  type: CatalogKind;
  name: string;
  artist: string;
  artwork: string;
  releaseDate: string;
  trackCount: number;
  traits: string[];
  label: string;
  copyright: string;
  isCompilation: boolean;
  isSingle: boolean;
  genre: string;
  description: string;
  motion: boolean;
  tracks?: Track[];
}

export interface Artist {
  id: string;
  type: 'artists';
  name: string;
  artwork: string;
  genre: string;
  albums: Collection[];
}

export interface SearchResults {
  songs: Track[];
  albums: Collection[];
  playlists: Collection[];
  artists: Artist[];
}

export interface ResolvedLink {
  type: CatalogKind | string;
  id: string;
  storefront: string | null;
  song_id: string | null;
  library: boolean;
  audio: boolean;
}

export interface Offered {
  family: string;
  bitDepth: number;
  sampleRate: number;
  kbps: number;
  label: string;
  spec: string;
}

export interface LadderOption {
  value: string;
  label: string;
  family: string;
}

export type ItemStatus =
  | 'queued' | 'resolving' | 'downloading' | 'remuxing' | 'tagging'
  | 'done' | 'skipped' | 'failed' | 'cancelled';

export interface AlacReport {
  status: string;
  frames: number;
  escape_frames: number;
  missing_end: number;
  dirty_padding: number;
  repaired: number;
}

export interface Problem {
  ok: boolean;
  code?: string;
  message?: string;
  hint?: string;
}

export interface CreateResult {
  engine: string;
  tasks: Task[];
  duplicates: Task[];
}

export interface BackendInfo {
  kind: 'manager' | 'classic' | null;
  mode: 'auto' | 'manager' | 'classic';
  manager: { online: boolean; ready: boolean; manager: boolean; regions: string[]; accounts: number; error: string };
  classic: { decrypt: boolean; m3u8: boolean; host: string; decrypt_port: number; m3u8_port: number };
  region: string;
  manager_url: string;
}

export interface InstanceStatus {
  state: 'stopped' | 'starting' | 'ready' | 'failed' | 'installing' | 'logging_in';
  running: boolean;
  /** 启动 / 登录 / 安装已经进行了多少秒 */
  elapsed?: number;
  port: number;
  error: string;
  pid: number | null;
  output: string[];
}

export interface Ready {
  can_download: boolean;
  account_needed: boolean;
  backend: BackendInfo;
  instance: InstanceStatus;
  log_dir?: string;
  service?: { available: boolean; flavor: 'lite' | 'manager'; signed_in: boolean };
  theme: 'system' | 'dark' | 'light';
  lossless: boolean;
  engine: 'auto' | 'fairplay' | 'gamdl';
  effective_engine: 'fairplay' | 'gamdl';
  account: Problem & { storefront?: string; storefront_name?: string; storefront_emoji?: string; subscription?: boolean };
  output: Problem & { path: string; free?: number };
  wrapper: WrapperProbe;
  ffmpeg: boolean;
  gamdl: boolean;
  quality: string;
  atmos: string;
}

export interface TaskItem {
  id: string;
  title: string;
  artist: string;
  index: number;
  kind: string;
  status: ItemStatus;
  progress: number;
  quality: string;
  quality_kind: string;
  reason: string;
  path: string;
  size: number;
  error: string;
  error_code: string;
  hint: string;
  attempts: number;
  alac: AlacReport | null;
  bytes: number;
  estimated: number;
}

export type TaskStatus = 'pending' | 'downloading' | 'completed' | 'failed' | 'cancelled' | 'interrupted';

export interface Task {
  id: string;
  engine: 'fairplay' | 'gamdl';
  title: string;
  subtitle: string;
  artwork: string;
  kind: string;
  quality: string;
  atmos?: string;
  urls: string[];
  output_path: string;
  status: TaskStatus;
  progress: number;
  completed: number;
  total: number;
  error_count: number;
  last_error: string;
  error_hint?: string;
  created_at: number;
  items: TaskItem[];
}

export interface WrapperProbe {
  host: string;
  decrypt_port: number;
  m3u8_port: number;
  decrypt: boolean;
  m3u8: boolean;
}

export interface SystemStatus {
  wrapper: WrapperProbe;
  engine: 'auto' | 'fairplay' | 'gamdl';
  effective_engine: 'fairplay' | 'gamdl';
  ffmpeg: boolean;
  gamdl: boolean;
  cookies: boolean;
}

export interface CookiesCheck {
  valid: boolean;
  error: string | null;
  hint?: string;
  steps?: { step: string; ok: boolean; detail: string }[];
  subscription: boolean;
  storefront?: string;
  storefront_name?: string;
  storefront_emoji?: string;
}

export type Config = Record<string, string | number | boolean | null>;

export interface DownloadRequest {
  source?: { type: string; id: string; storefront?: string | null; library?: boolean; song_id?: string | null };
  urls?: string[];
  tracks?: string[];
  quality?: string;
  atmos?: string;
  engine?: string;
  title?: string;
  subtitle?: string;
  artwork?: string;
}

export type WsMessage =
  | { type: 'snapshot'; tasks: Task[] }
  | { type: 'task'; task_id: string; task: Partial<Task> & { id: string } }
  | { type: 'item'; task_id: string; item: TaskItem; progress: number; completed: number; total: number; error_count: number }
  | { type: 'progress'; task_id: string; progress: number; completed: number; total: number }
  | { type: 'log'; task_id: string; message: string }
  | { type: 'done'; task_id: string };
