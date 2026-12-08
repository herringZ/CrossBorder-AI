import { API_BASE } from '../config';

/**
 * 统一 HTTP 客户端（P2.8-04 Live 接线）。
 *
 * 约定：
 * - Live 请求统一走 `API_BASE + path`（开发期 vite proxy 转本地后端，生产同域/网关）。
 * - 访问令牌仅经 `Authorization: Bearer` 头传输，**绝不写入 LocalStorage/sessionStorage/日志**。
 * - 后端错误体形如 `{detail, code}`；统一转 `ApiError(status, message, code)`。
 * - `status=0` 表示网络不可达：Live 模式**显式报错**，绝不静默回退 Mock。
 * - 401 时如提供 `onUnauthorized`（会话刷新钩子），触发一次令牌刷新并重试一次。
 */

export interface ApiContext {
  dataSource: 'mock' | 'live';
  /** 访问令牌（仅内存持有，绝不持久化） */
  token: string | null;
  /** 当前活动组织 ref（= organizations.slug），用于多租户刷新联动 */
  orgRef: string;
  /** 401 时刷新令牌钩子；返回新的 access_token 或 null。 */
  onUnauthorized?: () => Promise<string | null>;
}

export class ApiError extends Error {
  status: number;
  code?: string;

  constructor(status: number, message: string, code?: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

export function buildQuery(params?: Record<string, unknown>): string {
  if (!params) return '';
  const parts: string[] = [];
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    parts.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`);
  }
  return parts.length ? `?${parts.join('&')}` : '';
}

function requireToken(ctx: ApiContext): string {
  if (!ctx.token) {
    throw new ApiError(401, '未登录或访问令牌缺失，请重新登录（Live 模式需真实后端鉴权）', 'unauthorized');
  }
  return ctx.token;
}

async function parseResponse<T>(resp: Response): Promise<T> {
  const text = await resp.text();
  let body: unknown;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!resp.ok) {
    const b = body as Record<string, unknown> | string | null;
    const detail =
      typeof b === 'string'
        ? b
        : b && typeof b === 'object'
          ? String((b.detail as string) || (b.message as string) || JSON.stringify(b))
          : `HTTP ${resp.status}`;
    const code =
      b && typeof b === 'object' ? ((b.code as string) || (b.detail as string)) : undefined;
    throw new ApiError(resp.status, detail, code);
  }
  return body as T;
}

interface RequestOptions {
  query?: Record<string, unknown>;
  body?: unknown;
  /** 允许 401 重试一次（刷新令牌） */
  allowRetry?: boolean;
}

async function doFetch(
  method: string,
  path: string,
  token: string,
  opts: RequestOptions,
): Promise<Response> {
  const url = `${API_BASE}${path}${buildQuery(opts.query)}`;
  const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json';
  try {
    return await fetch(url, {
      method,
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
  } catch {
    throw new ApiError(0, '无法连接后端服务（网络错误）。Live 模式不会回退 Mock。', 'network_unreachable');
  }
}

export async function request<T>(
  ctx: ApiContext,
  method: string,
  path: string,
  opts: RequestOptions = {},
): Promise<T> {
  let token = requireToken(ctx);
  let resp = await doFetch(method, path, token, opts);
  if (resp.status === 401 && opts.allowRetry !== false && ctx.onUnauthorized) {
    const refreshed = await ctx.onUnauthorized().catch(() => null);
    if (refreshed) {
      token = refreshed;
      resp = await doFetch(method, path, token, opts);
    }
  }
  return parseResponse<T>(resp);
}

export function httpGet<T>(ctx: ApiContext, path: string, query?: Record<string, unknown>): Promise<T> {
  return request<T>(ctx, 'GET', path, { query });
}

export function httpPost<T>(ctx: ApiContext, path: string, body?: unknown): Promise<T> {
  return request<T>(ctx, 'POST', path, { body });
}

export function httpPatch<T>(ctx: ApiContext, path: string, body?: unknown): Promise<T> {
  return request<T>(ctx, 'PATCH', path, { body });
}

export function httpPut<T>(ctx: ApiContext, path: string, body?: unknown): Promise<T> {
  return request<T>(ctx, 'PUT', path, { body });
}

export function httpDelete<T>(ctx: ApiContext, path: string, query?: Record<string, unknown>): Promise<T> {
  return request<T>(ctx, 'DELETE', path, { query });
}
