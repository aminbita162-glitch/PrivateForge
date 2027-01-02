/** Typed wrappers over every C5 route the SPA calls (Phase 8 D1/D3).
 * Types come from the generated schema (ADD-17). */

import { ApiError, apiFetch, apiRequest, type Void } from "./client.js";
import type { DictationLanguage } from "../storage.js";
import type {
  AdminHealthReply,
  ApprovalReply,
  CancelReply,
  DataUsageReply,
  ConversationItem,
  DocumentsReply,
  EgressAuditReply,
  EgressPreviewReply,
  EnrollReply,
  ExecuteBody,
  ExecuteReply,
  FileItem,
  FileReply,
  FilesReply,
  LoginReply,
  MeReply,
  MemoryItem,
  MemoryReply,
  ModelsReply,
  OperationItem,
  OperationsReply,
  ProjectItem,
  ProjectPatch,
  ProjectsReply,
  ReauthReply,
  ReauthScope,
  RecoveryCodesReply,
  RecoveryPoint,
  RecoveryPointsReply,
  RequestBody,
  SearchReply,
  SessionsReply,
  TranscriptReply,
  TreeReply,
  UsageReply,
  UserSettings,
} from "./schema.js";

const BASE = "/api/v1";

export function recoveryPoints(): Promise<RecoveryPointsReply> {
  return apiFetch<RecoveryPointsReply>(`${BASE}/recovery`);
}

export function restoreRecoveryPoint(pointId: string): Promise<RecoveryPoint> {
  return apiFetch<RecoveryPoint>(`${BASE}/recovery/${encodeURIComponent(pointId)}/restore`, {
    method: "POST",
  });
}

export type LoginRequest = {
  email: string;
  password: string;
};
export type RecoveryRequest = LoginRequest & { recovery_code: string };
export type TotpVerifyRequest = {
  first_code: string;
  second_code: string;
};
export type PasswordRequest = {
  current_password: string;
  new_password: string;
};
export type ConversationPatch = {
  title?: string;
  pinned?: boolean;
  archived?: boolean;
  sensitivity?: "PUBLIC" | "SENSITIVE" | "LOCAL_ONLY";
  model_profile_id?: string | null;
  active_leaf_id?: string | null;
  project_id?: string | null;
};

export function login(body: LoginRequest): Promise<LoginReply> {
  return apiFetch<LoginReply>(`${BASE}/auth/login`, { method: "POST", body });
}

export function loginTotp(token: string, code: string | null): Promise<MeReply> {
  return apiFetch<MeReply>(`${BASE}/auth/login/totp`, {
    method: "POST",
    body: code === null ? { token } : { token, code },
  });
}

export function recoveryUse(body: RecoveryRequest): Promise<Void> {
  return apiFetch<Void>(`${BASE}/auth/recovery/use`, { method: "POST", body });
}

export function logout(): Promise<Void> {
  return apiFetch<Void>(`${BASE}/auth/logout`, { method: "POST", body: {} });
}

export function me(): Promise<MeReply> {
  return apiFetch<MeReply>(`${BASE}/auth/me`);
}

export function totpEnroll(): Promise<EnrollReply> {
  return apiFetch<EnrollReply>(`${BASE}/auth/totp/enroll`, { method: "POST", body: {} });
}

export function totpVerify(body: TotpVerifyRequest): Promise<RecoveryCodesReply> {
  return apiFetch<RecoveryCodesReply>(`${BASE}/auth/totp/verify`, {
    method: "POST",
    body,
  });
}

export function passwordChange(body: PasswordRequest): Promise<Void> {
  return apiFetch<Void>(`${BASE}/auth/password/change`, { method: "POST", body });
}

/** Password and a fresh code allow one operation of `scope` (C4). */
export function reauth(password: string, code: string, scope: ReauthScope): Promise<ReauthReply> {
  return apiFetch<ReauthReply>(`${BASE}/auth/reauth`, {
    method: "POST",
    body: { password, totp_code: code, scope },
  });
}

export function sessions(): Promise<SessionsReply> {
  return apiFetch<SessionsReply>(`${BASE}/auth/sessions`);
}

export function revokeSession(sessionId: string): Promise<Void> {
  return apiFetch<Void>(`${BASE}/auth/sessions/${sessionId}`, { method: "DELETE" });
}

/** Liveness of the backend; the route needs no session, so asking keeps none alive. */
export function health(): Promise<Record<string, string>> {
  return apiFetch<Record<string, string>>(`${BASE}/health`);
}

export function models(): Promise<ModelsReply> {
  return apiFetch<ModelsReply>(`${BASE}/models`);
}

export function conversations(): Promise<{ conversations: ConversationItem[] }> {
  return apiFetch<{ conversations: ConversationItem[] }>(`${BASE}/conversations`);
}

export function createConversation(body: {
  title?: string | null;
  sensitivity?: string;
  model_profile_id?: string | null;
  project_id?: string | null;
  temporary?: boolean;
  source_prompt?: string;
}): Promise<ConversationItem> {
  return apiFetch<ConversationItem>(`${BASE}/conversations`, { method: "POST", body });
}

export function getConversation(conversationId: string): Promise<ConversationItem> {
  return apiFetch<ConversationItem>(`${BASE}/conversations/${conversationId}`);
}

export function conversationTree(conversationId: string): Promise<TreeReply> {
  return apiFetch<TreeReply>(`${BASE}/conversations/${conversationId}/tree`);
}

export function patchConversation(
  conversationId: string,
  body: ConversationPatch,
): Promise<ConversationItem> {
  return apiFetch<ConversationItem>(`${BASE}/conversations/${conversationId}`, {
    method: "PATCH",
    body,
  });
}

/** `leaving`: the page is about to go away; the browser finishes the request on its own. */
export function deleteConversation(conversationId: string, leaving = false): Promise<Void> {
  return apiFetch<Void>(`${BASE}/conversations/${conversationId}`, {
    method: "DELETE",
    keepalive: leaving,
  });
}

export function search(query: string): Promise<SearchReply> {
  return apiFetch<SearchReply>(`${BASE}/search?q=${encodeURIComponent(query)}`);
}

export function cancelMessage(messageId: string): Promise<CancelReply> {
  return apiFetch<CancelReply>(`${BASE}/messages/${messageId}/cancel`, {
    method: "POST",
    body: {},
  });
}

/** The exact text that leaves for the answer to this message (C7). */
export function egressPreview(messageId: string): Promise<EgressPreviewReply> {
  return apiFetch<EgressPreviewReply>(`${BASE}/messages/${messageId}/egress-preview`);
}

export function egressAudit(): Promise<EgressAuditReply> {
  return apiFetch<EgressAuditReply>(`${BASE}/admin/egress-audit`);
}

export function adminHealth(): Promise<AdminHealthReply> {
  return apiFetch<AdminHealthReply>(`${BASE}/admin/health`);
}

export type Period = UsageReply["period"];

export function dataUsage(): Promise<DataUsageReply> {
  return apiFetch<DataUsageReply>(`${BASE}/usage/data`);
}

export function usage(period: Period): Promise<UsageReply> {
  return apiFetch<UsageReply>(`${BASE}/usage?period=${period}`);
}

/** A monthly budget below the limit of the host; null removes it. Scope "budget_override". */
export function setQuota(monthlyUsd: string | null): Promise<Void> {
  return apiFetch<Void>(`${BASE}/usage/budget/quota`, {
    method: "PUT",
    body: { monthly_usd: monthlyUsd },
  });
}

/** Closes the circuit again. Scope "budget_override". */
export function resetBudget(): Promise<Void> {
  return apiFetch<Void>(`${BASE}/usage/budget/reset`, { method: "POST", body: {} });
}

export function settings(): Promise<UserSettings> {
  return apiFetch<UserSettings>(`${BASE}/settings`);
}

/** Replaces all settings. Scope "policy_change". */
export function saveSettings(body: UserSettings): Promise<Void> {
  return apiFetch<Void>(`${BASE}/settings`, { method: "PUT", body: { ...body } });
}

export function operations(): Promise<OperationsReply> {
  return apiFetch<OperationsReply>(`${BASE}/admin/operations`);
}

/** Starts the cooldown of a protected operation. Scope "dual_control". */
export function requestOperation(body: RequestBody): Promise<OperationItem> {
  return apiFetch<OperationItem>(`${BASE}/admin/operations`, { method: "POST", body: { ...body } });
}

export function cancelOperation(operationId: string): Promise<Void> {
  return apiFetch<Void>(`${BASE}/admin/operations/${operationId}/cancel`, { method: "POST" });
}

/** Needs the signature of the offline key. Scope "dual_control". */
export function executeOperation(operationId: string, body: ExecuteBody): Promise<ExecuteReply> {
  return apiFetch<ExecuteReply>(`${BASE}/admin/operations/${operationId}/execute`, {
    method: "POST",
    body: { ...body },
  });
}

export function files(): Promise<FilesReply> {
  return apiFetch<FilesReply>(`${BASE}/files`);
}

export function conversationFiles(conversationId: string): Promise<FilesReply> {
  return apiFetch<FilesReply>(`${BASE}/conversations/${conversationId}/files`);
}

export function projectArchive(projectId: string): Promise<FilesReply> {
  return apiFetch<FilesReply>(`${BASE}/projects/${projectId}/archive`);
}

export function saveArchiveItem(
  projectId: string,
  conversationId: string,
  source: { file_id: string } | { message_id: string },
): Promise<FileItem> {
  return apiFetch<FileItem>(`${BASE}/projects/${projectId}/archive`, {
    method: "POST",
    body: { conversation_id: conversationId, ...source },
  });
}

export function getFile(fileId: string): Promise<FileReply> {
  return apiFetch<FileReply>(`${BASE}/files/${fileId}`);
}

export function deleteFile(fileId: string): Promise<Void> {
  return apiFetch<Void>(`${BASE}/files/${fileId}`, { method: "DELETE" });
}

export function getApproval(approvalId: string): Promise<ApprovalReply> {
  return apiFetch<ApprovalReply>(`${BASE}/approvals/${approvalId}`);
}

export function decideApproval(approvalId: string, approve: boolean): Promise<ApprovalReply> {
  return apiFetch<ApprovalReply>(`${BASE}/approvals/${approvalId}/decision`, {
    method: "POST",
    body: { approve },
  });
}

/** Removes a conversation for good; needs a re-authentication of the scope "purge". */
export function purgeConversation(conversationId: string): Promise<Void> {
  return apiFetch<Void>(`${BASE}/admin/purge`, {
    method: "POST",
    body: { conversation_id: conversationId },
  });
}

export function memory(): Promise<MemoryReply> {
  return apiFetch<MemoryReply>(`${BASE}/memory`);
}

export function createMemory(content: string): Promise<MemoryItem> {
  return apiFetch<MemoryItem>(`${BASE}/memory`, { method: "POST", body: { content } });
}

export function switchMemory(itemId: string, enabled: boolean): Promise<Void> {
  return apiFetch<Void>(`${BASE}/memory/${itemId}`, { method: "PATCH", body: { enabled } });
}

export function deleteMemory(itemId: string): Promise<Void> {
  return apiFetch<Void>(`${BASE}/memory/${itemId}`, { method: "DELETE" });
}

export function documents(): Promise<DocumentsReply> {
  return apiFetch<DocumentsReply>(`${BASE}/documents`);
}

export function deleteDocument(documentId: string): Promise<Void> {
  return apiFetch<Void>(`${BASE}/documents/${documentId}`, { method: "DELETE" });
}

export function projects(): Promise<ProjectsReply> {
  return apiFetch<ProjectsReply>(`${BASE}/projects`);
}

export function createProject(name: string): Promise<ProjectItem> {
  return apiFetch<ProjectItem>(`${BASE}/projects`, { method: "POST", body: { name } });
}

export function patchProject(projectId: string, body: ProjectPatch): Promise<ProjectItem> {
  return apiFetch<ProjectItem>(`${BASE}/projects/${projectId}`, {
    method: "PATCH",
    body: { ...body },
  });
}

/** `documents` has no default: the user decides what happens to them (D5). */
export function deleteProject(projectId: string, documents: "keep" | "delete"): Promise<Void> {
  return apiFetch<Void>(`${BASE}/projects/${projectId}?documents=${documents}`, {
    method: "DELETE",
  });
}

/** The words of a recording (Phase 14 D2). The name of the part says nothing about its type. */
export function transcribe(
  audio: Blob,
  language: DictationLanguage,
  signal: AbortSignal,
): Promise<TranscriptReply> {
  const form = new FormData();
  form.append("language", language);
  form.append("upload", audio, "speech");
  return apiFetch<TranscriptReply>(`${BASE}/voice/transcribe`, {
    method: "POST",
    body: form,
    signal,
  });
}

/** A message as a WAV stream that arrives while it is made. */
export async function speak(
  messageId: string,
  signal: AbortSignal,
): Promise<ReadableStream<Uint8Array>> {
  const response = await apiRequest(`${BASE}/voice/speak`, {
    method: "POST",
    body: { message_id: messageId },
    signal,
  });
  if (response.body === null) {
    throw new ApiError(0, "NETWORK", "", "");
  }
  return response.body;
}
