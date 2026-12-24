/** Files in the browser (Phase 12 D8): upload with progress, state, content as a Blob. */

import { ApiError } from "./api/client.js";
import * as api from "./api/endpoints.js";
import type { FileItem, FileUploadReply } from "./api/schema.js";
import { CSRF_HEADER, readCsrfToken } from "./csrf.js";

/** The server decides by content; this list only filters the file dialog. */
export const ACCEPTED =
  ".png,.jpg,.jpeg,.webp,.pdf,.txt,.md,.csv,.json,.log,.docx,.xlsx";
/** Documents of the library: no pictures. */
export const ACCEPTED_DOCUMENTS = ".pdf,.txt,.md,.csv,.json,.log,.docx,.xlsx";
export const MAX_ATTACHMENTS = 10;

export type FileState = "uploading" | "scanning" | "reading" | "ready" | "unreliable" | "blocked";

/** The chip of a file. Everything that is not known to be fine counts as blocked. */
export function stateOf(file: Pick<FileItem, "scan_status" | "parse_status">): FileState {
  if (file.scan_status === "PENDING") {
    return "scanning";
  }
  if (file.scan_status !== "CLEAN") {
    return "blocked";
  }
  switch (file.parse_status) {
    case "PENDING":
      return "reading";
    case "COMPLETED":
      return "ready";
    case "UNRELIABLE":
      return "unreliable";
    default:
      return "blocked";
  }
}

export function isImage(mime: string): boolean {
  return mime.startsWith("image/");
}

/** Sends a form with a file. XMLHttpRequest, because fetch reports no upload progress. */
export function uploadForm<T>(
  path: string,
  file: File,
  fields: Record<string, string>,
  onProgress: (percent: number) => void,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append("upload", file, file.name);
    for (const [name, value] of Object.entries(fields)) {
      form.append(name, value);
    }
    const request = new XMLHttpRequest();
    request.open("POST", `/api/v1${path}`);
    request.responseType = "json";
    const csrf = readCsrfToken(document.cookie);
    if (csrf !== null) {
      request.setRequestHeader(CSRF_HEADER, csrf);
    }
    request.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable && event.total > 0) {
        onProgress(Math.round((event.loaded / event.total) * 100));
      }
    });
    request.addEventListener("load", () => {
      if (request.status === 201) {
        resolve(request.response as T);
        return;
      }
      const reply = request.response as { error?: { code?: string } } | null;
      const code = reply?.error?.code ?? `HTTP_${String(request.status)}`;
      reject(new ApiError(request.status, code, "", ""));
    });
    request.addEventListener("error", () => {
      reject(new ApiError(0, "NETWORK", "", ""));
    });
    request.send(form);
  });
}

/** POST /files: a file for a question. */
export async function uploadFile(
  file: File,
  conversationId: string,
  onProgress: (percent: number) => void,
): Promise<FileItem> {
  const fields = { conversation_id: conversationId };
  return (await uploadForm<FileUploadReply>("/files", file, fields, onProgress)).file;
}

/** The content through a single-use address of this origin; never a link to open inline. */
export async function fileContent(fileId: string): Promise<Blob> {
  const { url } = await api.getFile(fileId);
  if (url === null || !url.startsWith("/api/v1/files/")) {
    throw new ApiError(409, "FILE_NOT_READY", "", "");
  }
  const response = await fetch(url, { credentials: "same-origin" });
  if (!response.ok) {
    throw new ApiError(response.status, `HTTP_${String(response.status)}`, "", "");
  }
  return response.blob();
}

/** Saves bytes; they get a neutral type, so no browser shows them inline. */
export function saveBlob(content: Blob, name: string): void {
  const address = URL.createObjectURL(new Blob([content], { type: "application/octet-stream" }));
  const link = document.createElement("a");
  link.href = address;
  link.download = name;
  link.click();
  URL.revokeObjectURL(address);
}

export async function saveFile(fileId: string, name: string): Promise<void> {
  saveBlob(await fileContent(fileId), name);
}
