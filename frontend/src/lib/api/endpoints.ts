/** Typed wrappers over every C5 route the SPA calls (Phase 8 D1/D3).
 * Types come from the generated schema (ADD-17). */

import { apiFetch, type Void } from "./client.js";
import type {
  ApprovalReply,
  CancelReply,
  ConversationItem,
  EgressAuditReply,
  EgressPreviewReply,
  EnrollReply,
  FileReply,
  LoginReply,
  MeReply,
  ModelsReply,
  ReauthReply,
  ReauthScope,
  RecoveryCodesReply,
  SearchReply,
  SessionsReply,
  TreeReply,
  UsageReply,
} from "./schema.js";

const BASE = "/api/v1";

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
}): Promise<ConversationItem> {
  return apiFetch<ConversationItem>(`${BASE}/conversations`, { method: "POST", body });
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

export function deleteConversation(conversationId: string): Promise<Void> {
  return apiFetch<Void>(`${BASE}/conversations/${conversationId}`, { method: "DELETE" });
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

export function usage(): Promise<UsageReply> {
  return apiFetch<UsageReply>(`${BASE}/usage`);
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
