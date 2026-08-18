/**
 * The single HTTP client. Every API call in the app goes through `api`.
 * No component may call `fetch`/`axios` directly (docs/CONTRACTS.md §3).
 *
 * Responsibilities:
 *  - inject the bearer token
 *  - unwrap the `{ error: { code, message, detail } }` envelope into `ApiError`
 *  - normalise transport/network failures into the same `ApiError` shape
 */

import axios, {
  AxiosError,
  type AxiosInstance,
  type AxiosRequestConfig,
  type InternalAxiosRequestConfig,
} from 'axios';
import type { ApiErrorEnvelope } from '@/types/api';

const TOKEN_STORAGE_KEY = 'exl.auth.token';

export const API_BASE_URL: string = import.meta.env.VITE_API_BASE_URL ?? '/api';

/** Error thrown by every `api.*` method. Never leaks an axios object. */
export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly detail?: unknown;

  constructor(message: string, code: string, status: number, detail?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
    this.detail = detail;
    Object.setPrototypeOf(this, ApiError.prototype);
  }

  /** True when the session is missing or expired and the user must sign in. */
  get isUnauthorized(): boolean {
    return this.status === 401;
  }

  get isNotFound(): boolean {
    return this.status === 404;
  }
}

/* -------------------------------------------------------------------------- */
/* Token storage                                                               */
/* -------------------------------------------------------------------------- */

let authToken: string | null = readStoredToken();

function readStoredToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setAuthToken(token: string | null): void {
  authToken = token;
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    /* storage unavailable (private mode) — in-memory token still works */
  }
}

export function getAuthToken(): string | null {
  return authToken;
}

/* -------------------------------------------------------------------------- */
/* Axios instance                                                              */
/* -------------------------------------------------------------------------- */

const client: AxiosInstance = axios.create({
  baseURL: API_BASE_URL,
  timeout: 120_000, // the analyze pipeline is a long-running LLM call
  headers: { 'Content-Type': 'application/json' },
});

client.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  if (authToken) {
    config.headers.set('Authorization', `Bearer ${authToken}`);
  }
  return config;
});

function isErrorEnvelope(value: unknown): value is ApiErrorEnvelope {
  if (typeof value !== 'object' || value === null || !('error' in value)) return false;
  const inner = (value as { error: unknown }).error;
  return typeof inner === 'object' && inner !== null && 'message' in inner;
}

function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;

  if (axios.isAxiosError(error)) {
    const axiosError = error as AxiosError<unknown>;
    const status = axiosError.response?.status ?? 0;
    const payload = axiosError.response?.data;

    if (isErrorEnvelope(payload)) {
      return new ApiError(
        payload.error.message,
        payload.error.code || 'error',
        status,
        payload.error.detail,
      );
    }

    if (axiosError.code === 'ECONNABORTED') {
      return new ApiError('The request timed out. Please try again.', 'timeout', 0);
    }

    if (status === 0) {
      return new ApiError(
        'Cannot reach the Change Intelligence API. Is the backend running on port 8000?',
        'network_error',
        0,
      );
    }

    return new ApiError(axiosError.message || 'Request failed', 'http_error', status, payload);
  }

  return new ApiError(
    error instanceof Error ? error.message : 'Unexpected error',
    'unknown_error',
    0,
  );
}

async function request<T>(config: AxiosRequestConfig): Promise<T> {
  try {
    const response = await client.request<T>(config);
    return response.data;
  } catch (error) {
    throw toApiError(error);
  }
}

/** Drops `undefined` / `null` / `''` params so we never send `?q=undefined`. */
function cleanParams(params?: Record<string, unknown>): Record<string, unknown> | undefined {
  if (!params) return undefined;
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    out[key] = Array.isArray(value) ? value.join(',') : value;
  }
  return Object.keys(out).length > 0 ? out : undefined;
}

export const api = {
  get<T>(path: string, params?: Record<string, unknown>): Promise<T> {
    return request<T>({ method: 'GET', url: path, params: cleanParams(params) });
  },
  post<T>(path: string, body?: unknown): Promise<T> {
    return request<T>({ method: 'POST', url: path, data: body });
  },
  put<T>(path: string, body?: unknown): Promise<T> {
    return request<T>({ method: 'PUT', url: path, data: body });
  },
  patch<T>(path: string, body?: unknown, params?: Record<string, unknown>): Promise<T> {
    return request<T>({ method: 'PATCH', url: path, data: body, params: cleanParams(params) });
  },
  del<T>(path: string, params?: Record<string, unknown>): Promise<T> {
    return request<T>({ method: 'DELETE', url: path, params: cleanParams(params) });
  },
};
