import axios, { AxiosError, InternalAxiosRequestConfig } from 'axios';
import { message } from 'antd';

import { clearAuth, getToken } from '@/auth/storage';

declare module 'axios' {
  interface AxiosRequestConfig {
    skipErrorToast?: boolean;
  }
}

export const http = axios.create({
  baseURL: '/api/v1',
  timeout: 120_000,
});

interface ApiError {
  code?: string;
  message?: string;
  detail?: unknown;
}

http.interceptors.request.use((config) => {
  const token = getToken();
  if (token) {
    config.headers = config.headers ?? {};
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

http.interceptors.response.use(
  (response) => response,
  (error: AxiosError<ApiError>) => {
    const status = error.response?.status;
    const code = error.response?.data?.code;
    if (status === 401 || code === 'AUTH_ERROR') {
      clearAuth();
      if (!window.location.pathname.startsWith('/login')) {
        const redirect = encodeURIComponent(
          `${window.location.pathname}${window.location.search}`,
        );
        window.location.href = `/login?redirect=${redirect}`;
      }
      return Promise.reject(error);
    }
    const text =
      error.response?.data?.message ||
      (error.code === 'ECONNABORTED' ? '请求超时，该操作耗时较长，可稍后查看结果' : '') ||
      error.message ||
      '请求失败';
    // 登录页自己展示错误，避免重复 toast
    if (
      !window.location.pathname.startsWith('/login') &&
      !(error.config as InternalAxiosRequestConfig)?.skipErrorToast
    ) {
      message.error(text);
    }
    return Promise.reject(error);
  },
);

export interface StreamHandlers {
  /** 正文增量 */
  onDelta: (chunk: string) => void;
  /** 推理模型的思维链增量。思考阶段可能持续十几秒，展示出来避免界面像卡死 */
  onReasoning?: (chunk: string) => void;
}

/** SSE 流式读取。fetch 而非 axios，因为需要逐块消费响应体。 */
export async function streamPost(
  url: string,
  body: unknown,
  handlers: StreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;

  const response = await fetch(`/api/v1${url}`, {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
    signal,
  });

  if (response.status === 401) {
    clearAuth();
    window.location.href = '/login';
    throw new Error('未登录或登录已过期');
  }

  if (!response.ok || !response.body) {
    const detail = await response.text().catch(() => '');
    throw new Error(detail || `请求失败：${response.status}`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const events = buffer.split('\n\n');
    buffer = events.pop() ?? '';

    for (const event of events) {
      const line = event.split('\n').find((l) => l.startsWith('data: '));
      if (!line) continue;
      const payload = JSON.parse(line.slice(6)) as {
        delta?: string;
        reasoning?: string;
        done?: boolean;
        error?: string;
      };
      if (payload.error) throw new Error(payload.error);
      if (payload.reasoning) handlers.onReasoning?.(payload.reasoning);
      if (payload.delta) handlers.onDelta(payload.delta);
      if (payload.done) return;
    }
  }
}
