/** JSON API client (Phase 8 D1): same-origin fetch with the CSRF header on
 * every mutating request, typed by the generated schema, errors mapped from
 * the backend envelope {error:{code,message,request_id}} (C5). */

import { CSRF_HEADER, readCsrfToken } from "../csrf.js";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string;

  constructor(status: number, code: string, message: string, requestId: string) {
    super(`${String(status)} ${code}: ${message}`);
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

export interface ApiRequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  /** JSON, or a form with a file. */
  body?: Record<string, unknown> | FormData;
  headers?: Record<string, string>;
  signal?: AbortSignal;
  /** Finish the request even when the page goes away. */
  keepalive?: boolean;
  fetchImpl?: typeof fetch;
}

export type Void = undefined;

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null ? (value as Record<string, unknown>) : {};
}

function field(record: Record<string, unknown>, name: string): string {
  const value = record[name];
  return typeof value === "string" ? value : "";
}

function toApiError(status: number, text: string): ApiError {
  let code = `HTTP_${String(status)}`;
  let message = text.slice(0, 200);
  let requestId = "";
  try {
    const parsed: unknown = JSON.parse(text);
    const error = asRecord(parsed)["error"];
    if (typeof error === "object" && error !== null) {
      const fields = asRecord(error);
      code = field(fields, "code") || code;
      message = field(fields, "message") || message;
      requestId = field(fields, "request_id");
    }
  } catch {
    // Not JSON: keep the status-derived code.
  }
  return new ApiError(status, code, message, requestId);
}

/** Send one request; every answer other than 2xx is thrown as an ApiError. */
export async function apiRequest(
  path: string,
  options: ApiRequestOptions = {},
): Promise<Response> {
  const fetchImpl = options.fetchImpl ?? fetch;
  const method = options.method ?? (options.body !== undefined ? "POST" : "GET");
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...options.headers,
  };
  // The browser writes the content type of a form itself: it holds the boundary.
  if (options.body !== undefined && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }
  if (method !== "GET") {
    const token = readCsrfToken(typeof document === "undefined" ? "" : document.cookie);
    if (token !== null) {
      headers[CSRF_HEADER] = token;
    }
  }
  const init: RequestInit = {
    method,
    credentials: "same-origin",
    headers,
  };
  if (options.body !== undefined) {
    init.body = options.body instanceof FormData ? options.body : JSON.stringify(options.body);
  }
  if (options.keepalive === true) {
    init.keepalive = true;
  }
  if (options.signal !== undefined) {
    init.signal = options.signal;
  }
  const response = await fetchImpl(path, init);
  if (!response.ok) {
    throw toApiError(response.status, await response.text());
  }
  return response;
}

/** Fetch one JSON route. 204 answers resolve to undefined. */
export async function apiFetch<T>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<T> {
  const response = await apiRequest(path, options);
  if (response.status === 204) {
    return undefined as T;
  }
  return JSON.parse(await response.text()) as T;
}