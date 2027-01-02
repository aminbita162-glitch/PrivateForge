// GENERATED FILE -- do not edit. Regenerate with scripts/gen_client.sh (ADD-17).

export interface AdminHealthReply {
  alerts: AlertsReply;
  checks: Record<string, "ok" | "failed" | "pending" | "disabled">;
  external_providers: "locked" | "available";
  keys: KeysReply;
  reasons: string[];
}

export interface AlertItem {
  code: Code;
  detail: string;
  severity: "warning" | "critical";
  since: string | null;
}

export interface AlertsReply {
  checked_at: string | null;
  items: AlertItem[];
  stale: boolean;
  worst: "warning" | "critical" | null;
}

export interface ApprovalReply {
  expires_at: string;
  file_id: string;
  hidden: Record<string, number>;
  id: string;
  message_id: string;
  preview_url: string;
  sanitized_sha256: string;
  state: string;
}

export interface ArchiveBody {
  conversation_id: string;
  file_id?: string | null;
  message_id?: string | null;
}

export interface Body_add_document_api_v1_documents_post {
  project_id?: string | null;
  upload: string;
}

export interface Body_import_repository_api_v1_projects__project_id__import_post {
  upload: string;
}

export interface Body_transcribe_api_v1_voice_transcribe_post {
  language?: "auto" | "fa";
  upload: string;
}

export interface Body_upload_file_api_v1_files_post {
  conversation_id?: string | null;
  upload: string;
}

export interface CancelReply {
  id: string;
  status: string;
}

export type Code = "EGRESS_DENIED" | "LOGIN_FAILURES" | "POLICY_MISMATCH" | "PROVIDER_AUTH" | "BUDGET_80" | "BUDGET_100" | "DISK_FULL" | "BACKUP_FAILED" | "RESTORE_DRILL_FAILED" | "AUDIT_CHAIN_MISMATCH" | "RECONCILIATION_MISMATCH" | "HONEYTOKEN_FAILED" | "CIRCUIT_OPEN" | "KEY_USES_HIGH" | "KEYS_CHANGED" | "OPERATION_WAITING" | "BREAK_GLASS" | "SOURCE_UNAVAILABLE";

export interface ConversationBody {
  model_profile_id?: string | null;
  project_id?: string | null;
  sensitivity?: "PUBLIC" | "SENSITIVE" | "LOCAL_ONLY" | null;
  source_prompt?: string | null;
  temporary?: boolean;
  title?: string | null;
}

export interface ConversationItem {
  active_leaf_id: string | null;
  archived: boolean;
  created_at: string;
  id: string;
  model_profile_id: string | null;
  pinned: boolean;
  project_id: string | null;
  sensitivity: string;
  title: string | null;
  updated_at: string;
}

export interface ConversationPatch {
  active_leaf_id?: string | null;
  archived?: boolean;
  model_profile_id?: string | null;
  pinned?: boolean;
  project_id?: string | null;
  sensitivity?: "PUBLIC" | "SENSITIVE" | "LOCAL_ONLY";
  title?: string | null;
}

export interface ConversationsReply {
  conversations: ConversationItem[];
}

export interface DataUsageReply {
  stored_bytes: number;
}

export interface DecisionBody {
  approve: boolean;
}

export interface DocumentItem {
  chunks: number;
  created_at: string;
  embedded: number;
  id: string;
  mime: string;
  project_id: string | null;
  report: ImportReport | null;
  size: number;
  state: string;
  title: string;
}

export interface DocumentsReply {
  documents: DocumentItem[];
}

export interface EgressAuditReply {
  broken_id: number | null;
  chain_ok: boolean;
  checked: number;
  detached: number;
  items: EgressItem[];
}

export interface EgressItem {
  conversation_id: string | null;
  id: number;
  model_id: string | null;
  payload_sha256: string | null;
  provider: string | null;
  redaction_counts: Record<string, number> | null;
  sensitivity: string | null;
  status: string | null;
  ts: string;
  verified: boolean;
}

export interface EgressPreviewReply {
  counts: Record<string, number>;
  external: boolean;
  model_id: string;
  payload_sha256: string | null;
  provider: string;
  secrets_masked: number;
  sensitivity: string;
  turns: PreviewTurn[];
}

export interface EnrollReply {
  otpauth_uri: string;
  secret: string;
}

export interface ExecuteBody {
  params?: Record<string, number | string>;
  signature: string;
}

export interface ExecuteReply {
  state: State;
}

export interface ExportBody {
  operation_id: string;
  recipient: string;
}

export interface FileItem {
  archive_source_id?: string | null;
  created_at: string;
  id: string;
  mime: string;
  original_name: string | null;
  parse_status: string;
  scan_status: string;
  size: number;
}

export interface FileReply {
  file: FileItem;
  url: string | null;
}

export interface FileUploadReply {
  file: FileItem;
}

export interface FilesReply {
  files: FileItem[];
}

export interface HTTPValidationError {
  detail?: ValidationError[];
}

export type ImageMode = "ocr_text" | "local_vlm" | "sanitized";

export interface ImportReport {
  files?: number;
  links?: number;
  refused?: string | null;
  secret_files?: string[];
  secrets?: number;
  skipped?: number;
}

export interface KeyItem {
  active: boolean;
  dek_id: number;
  kind: string;
  limit: number;
  uses: number;
}

export interface KeysReply {
  counters: KeyItem[];
  state: "locked" | "unlocked";
  unlock_mode: "attended" | "unattended";
}

export type Kind = "global_purge" | "kek_rotation" | "full_export" | "escrow_regeneration" | "backup_policy" | "totp_disable";

export interface KindItem {
  kind: Kind;
  phrase: string;
}

export interface LoginBody {
  email: string;
  password: string;
}

export interface LoginReply {
  expires_in: number;
  token: string;
  totp_required: boolean;
}

export interface LoginTotpBody {
  code?: string | null;
  token: string;
}

export interface MeReply {
  email: string;
  id: string;
  must_change_password: boolean;
  role: string;
  setup_required: boolean;
  totp_enabled: boolean;
}

export interface MemoryBody {
  content: string;
}

export interface MemoryItem {
  content: string;
  created_at: string;
  enabled: boolean;
  id: string;
  source: string;
}

export interface MemoryPatch {
  enabled: boolean;
}

export interface MemoryReply {
  items: MemoryItem[];
}

export interface MessageBody {
  attachments?: string[];
  content: string;
  image_mode?: ImageMode;
  model_profile_id?: string | null;
  parent_id?: string | null;
  regenerate?: boolean;
}

export interface MessageItem {
  attachments: number;
  branch_index: number;
  completed_at: string | null;
  content: string;
  cost_usd: string | null;
  created_at: string;
  error_code: string | null;
  id: string;
  model_profile_id: string | null;
  parent_id: string | null;
  role: string;
  status: string;
  tokens_in: number | null;
  tokens_out: number | null;
}

export interface ModelItem {
  context_window: number | null;
  display_name: string;
  id: string;
  is_enabled: boolean;
  max_output_tokens: number;
  price_in: string | null;
  price_out: string | null;
  provider: string;
  supports_vision: boolean | null;
}

export interface ModelsReply {
  active_id: string | null;
  models: ModelItem[];
}

export interface OperationItem {
  break_glass: boolean;
  executes_at: string;
  expires_at: string;
  id: string;
  kind: Kind;
  line: string;
  requested_at: string;
  state: State;
}

export interface OperationsReply {
  items: OperationItem[];
  kinds: KindItem[];
  offline_key: string | null;
}

export interface PasswordBody {
  current_password: string;
  new_password: string;
}

export interface PeriodItem {
  cost_usd: string;
  model_profile_id: string;
  requests: number;
  start: string;
  tokens_in: number;
  tokens_out: number;
}

export interface PreviewTurn {
  content: string;
  images: string[];
  role: string;
}

export interface ProjectBody {
  default_profile_id?: string | null;
  default_sensitivity?: "PUBLIC" | "SENSITIVE" | "LOCAL_ONLY";
  instructions?: string | null;
  name: string;
}

export interface ProjectItem {
  created_at: string;
  default_profile_id: string | null;
  default_sensitivity: string;
  id: string;
  instructions: string | null;
  name: string;
}

export interface ProjectPatch {
  default_profile_id?: string | null;
  default_sensitivity?: "PUBLIC" | "SENSITIVE" | "LOCAL_ONLY";
  instructions?: string | null;
  name?: string;
}

export interface ProjectsReply {
  projects: ProjectItem[];
}

export interface PurgeBody {
  conversation_id: string;
}

export interface QuotaBody {
  monthly_usd: number | string | null;
}

export interface ReauthBody {
  password: string;
  scope: ReauthScope;
  totp_code: string;
}

export interface ReauthReply {
  reauth_until: string;
  scope: ReauthScope;
}

export type ReauthScope = "export" | "purge" | "rotate_keys" | "revoke_other_session" | "policy_change" | "budget_override" | "dual_control";

export interface RecoveryBody {
  email: string;
  password: string;
  recovery_code: string;
}

export interface RecoveryCodesReply {
  recovery_codes: string[];
}

export interface RecoveryPoint {
  completed_at: string;
  conversation_id: string;
  id: string;
}

export interface RecoveryPointsReply {
  points: RecoveryPoint[];
}

export interface RequestBody {
  confirmation: string;
  kind: Kind;
  params?: Record<string, number | string>;
}

export interface SearchItem {
  conversation_id: string;
  message_id: string | null;
  snippet: string;
  title: string | null;
}

export interface SearchReply {
  hits: SearchItem[];
}

export interface SessionItem {
  abs_expires_at: string;
  created_at: string;
  current: boolean;
  id: string;
  idle_expires_at: string;
  last_seen_at: string;
}

export interface SessionUsageReply {
  backend_rss_bytes: number | null;
  tokens_in: number;
  tokens_out: number;
}

export interface SessionsReply {
  sessions: SessionItem[];
}

export interface SpeakBody {
  message_id: string;
}

export type State = "PENDING" | "CANCELLED" | "AUTHORIZED" | "EXECUTED" | "EXPIRED";

export interface TotalItem {
  cost_usd: string;
  model_profile_id: string;
  requests: number;
  tokens_in: number;
  tokens_out: number;
}

export interface TotpVerifyBody {
  first_code: string;
  second_code: string;
}

export interface TranscriptReply {
  text: string;
}

export interface TreeReply {
  active_leaf_id: string | null;
  messages: MessageItem[];
}

export interface UsageReply {
  budget: WindowItem[];
  circuit_open: string[];
  limit_usd: string;
  month: TotalItem[];
  period: "day" | "week" | "month";
  quota_usd: string | null;
  series: PeriodItem[];
  since: string;
}

export interface UserSettings {
  default_sensitivity?: "PUBLIC" | "SENSITIVE" | "LOCAL_ONLY";
  escrow_confirmed?: boolean;
  glossary?: string[];
  watchlist?: WatchItem[];
}

export interface ValidationError {
  ctx?: Record<string, unknown>;
  input?: unknown;
  loc: string | number[];
  msg: string;
  type: string;
}

export interface WatchItem {
  is_regex?: boolean;
  text: string;
}

export interface WindowItem {
  cap_usd: string;
  reserved_usd: string;
  spent_usd: string;
  start: string;
  window: string;
}

export const ROUTE_PATHS = [
  "/api/v1/admin/egress-audit",
  "/api/v1/admin/export",
  "/api/v1/admin/health",
  "/api/v1/admin/operations",
  "/api/v1/admin/operations/{operation_id}/cancel",
  "/api/v1/admin/operations/{operation_id}/execute",
  "/api/v1/admin/purge",
  "/api/v1/approvals/{approval_id}",
  "/api/v1/approvals/{approval_id}/decision",
  "/api/v1/auth/login",
  "/api/v1/auth/login/totp",
  "/api/v1/auth/logout",
  "/api/v1/auth/me",
  "/api/v1/auth/password/change",
  "/api/v1/auth/reauth",
  "/api/v1/auth/recovery/use",
  "/api/v1/auth/sessions",
  "/api/v1/auth/sessions/{session_id}",
  "/api/v1/auth/totp/enroll",
  "/api/v1/auth/totp/verify",
  "/api/v1/conversations",
  "/api/v1/conversations/{conversation_id}",
  "/api/v1/conversations/{conversation_id}/files",
  "/api/v1/conversations/{conversation_id}/messages",
  "/api/v1/conversations/{conversation_id}/tree",
  "/api/v1/documents",
  "/api/v1/documents/{document_id}",
  "/api/v1/files",
  "/api/v1/files/{file_id}",
  "/api/v1/files/{file_id}/download",
  "/api/v1/health",
  "/api/v1/memory",
  "/api/v1/memory/{item_id}",
  "/api/v1/messages/{message_id}/cancel",
  "/api/v1/messages/{message_id}/egress-preview",
  "/api/v1/messages/{message_id}/resume",
  "/api/v1/models",
  "/api/v1/projects",
  "/api/v1/projects/{project_id}",
  "/api/v1/projects/{project_id}/archive",
  "/api/v1/projects/{project_id}/import",
  "/api/v1/recovery",
  "/api/v1/recovery/{point_id}/restore",
  "/api/v1/search",
  "/api/v1/settings",
  "/api/v1/usage",
  "/api/v1/usage/budget/quota",
  "/api/v1/usage/budget/reset",
  "/api/v1/usage/data",
  "/api/v1/usage/session",
  "/api/v1/voice/speak",
  "/api/v1/voice/transcribe",
] as const;

export type RoutePath = (typeof ROUTE_PATHS)[number];
