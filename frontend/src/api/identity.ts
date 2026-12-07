import { API_BASE } from '../config';
import { ApiError, httpDelete, httpGet, httpPatch, httpPost } from './client';
import type { ApiContext } from './client';
import type {
  AuthResult,
  DeviceRow,
  InviteCreated,
  InviteRow,
  MeResult,
  MemberRow,
  OrgBrief,
} from '../types';

/**
 * 身份 / 组织 / 成员 / 设备 API（P2.8-01 真实身份）。
 *
 * 认证端点（/api/v1/auth/*、/api/v1/identity/*）：
 * - 注册（邀请制优先）/ 登录 / 刷新 / 登出 / 当前用户 / 改密 / 密码重置。
 * - 组织列表与切换（切换换发 org-scoped 访问令牌）。
 * - 组织 CRUD / 成员角色·禁用·移除 / 邀请。
 * - 设备列表·轮换·撤销（设备 secret 仅创建/轮换时返回一次）。
 *
 * 安全：令牌仅经 Authorization 头传输；不在本模块写任何日志/持久化。
 */

/** 无认证的公开 POST（注册/登录/刷新/重置）。 */
async function publicPost<T>(path: string, body: unknown): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(`${API_BASE}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, '无法连接后端服务（网络错误）。Live 模式不会回退 Mock。', 'network_unreachable');
  }
  const text = await resp.text();
  let parsed: unknown;
  try {
    parsed = text ? JSON.parse(text) : null;
  } catch {
    parsed = text;
  }
  if (!resp.ok) {
    const b = parsed as Record<string, unknown> | string | null;
    const detail =
      typeof b === 'string'
        ? b
        : b && typeof b === 'object'
          ? String((b.detail as string) || JSON.stringify(b))
          : `HTTP ${resp.status}`;
    const code = b && typeof b === 'object' ? (b.code as string) || (b.detail as string) : undefined;
    throw new ApiError(resp.status, detail, code);
  }
  return parsed as T;
}

export interface RegisterPayload {
  email: string;
  password: string;
  invite_token?: string;
  display_name?: string;
}

export function authRegister(payload: RegisterPayload): Promise<AuthResult> {
  return publicPost<AuthResult>('/api/v1/auth/register', payload);
}

export function authLogin(email: string, password: string): Promise<AuthResult> {
  return publicPost<AuthResult>('/api/v1/auth/login', { email, password });
}

export function authRefresh(refreshToken: string): Promise<AuthResult> {
  return publicPost<AuthResult>('/api/v1/auth/refresh', { refresh_token: refreshToken });
}

export function authMe(ctx: ApiContext): Promise<MeResult> {
  return httpGet<MeResult>(ctx, '/api/v1/auth/me');
}

export function authLogout(ctx: ApiContext, refreshToken: string | null): Promise<{ status: string }> {
  return httpPost<{ status: string }>(ctx, '/api/v1/auth/logout', { refresh_token: refreshToken });
}

export function changePassword(
  ctx: ApiContext,
  currentPassword: string,
  newPassword: string,
): Promise<{ status: string; sessions_revoked?: boolean }> {
  return httpPost(ctx, '/api/v1/auth/change-password', {
    current_password: currentPassword,
    new_password: newPassword,
  });
}

export function requestPasswordReset(email: string): Promise<{ status: string; reset_token?: string }> {
  return publicPost('/api/v1/auth/password-reset/request', { email });
}

/* ------------------------------- 组织 ------------------------------- */

/** 通过身份服务列出当前用户可访问组织（/api/v1/identity/orgs）。 */
export function identityOrgs(ctx: ApiContext): Promise<{ items: OrgBrief[] }> {
  return httpGet<{ items: OrgBrief[] }>(ctx, '/api/v1/identity/orgs');
}

/** 切换活动组织（换发 org-scoped 访问令牌）；仅返回新令牌与新活动组织。 */
export function switchOrg(
  ctx: ApiContext,
  orgRef: string,
): Promise<{ active_org: OrgBrief; access_token: string; expires_in?: number }> {
  return httpPost(ctx, `/api/v1/identity/orgs/${encodeURIComponent(orgRef)}/switch`);
}

/** 组织列表（含 member_ref；用于成员管理页）。 */
export function listOrgs(ctx: ApiContext): Promise<{ items: OrgBrief[] }> {
  return httpGet<{ items: OrgBrief[] }>(ctx, '/api/v1/orgs');
}

export function createOrg(ctx: ApiContext, payload: { name: string; slug?: string }): Promise<OrgBrief> {
  return httpPost<OrgBrief>(ctx, '/api/v1/orgs', payload);
}

/* ------------------------------- 成员 / 邀请 ------------------------------- */

export function listMembers(ctx: ApiContext, orgRef: string): Promise<{ items: MemberRow[] }> {
  return httpGet<{ items: MemberRow[] }>(ctx, `/api/v1/orgs/${encodeURIComponent(orgRef)}/members`);
}

export function updateMember(
  ctx: ApiContext,
  orgRef: string,
  memberRef: string,
  patch: { role?: string; status?: string },
): Promise<{ member_ref: string; role: string; status: string }> {
  return httpPatch(ctx, `/api/v1/orgs/${encodeURIComponent(orgRef)}/members/${encodeURIComponent(memberRef)}`, patch);
}

export function removeMember(
  ctx: ApiContext,
  orgRef: string,
  memberRef: string,
): Promise<{ member_ref: string; status: string }> {
  return httpDelete(ctx, `/api/v1/orgs/${encodeURIComponent(orgRef)}/members/${encodeURIComponent(memberRef)}`);
}

export function createInvite(
  ctx: ApiContext,
  orgRef: string,
  payload: { email: string; role: string },
): Promise<InviteCreated> {
  return httpPost<InviteCreated>(ctx, `/api/v1/orgs/${encodeURIComponent(orgRef)}/invites`, payload);
}

export function listInvites(ctx: ApiContext, orgRef: string): Promise<{ items: InviteRow[] }> {
  return httpGet<{ items: InviteRow[] }>(ctx, `/api/v1/orgs/${encodeURIComponent(orgRef)}/invites`);
}

export function revokeInvite(
  ctx: ApiContext,
  orgRef: string,
  inviteRef: string,
): Promise<{ invite_ref: string; status: string }> {
  return httpDelete(ctx, `/api/v1/orgs/${encodeURIComponent(orgRef)}/invites/${encodeURIComponent(inviteRef)}`);
}

export function acceptInvite(ctx: ApiContext, inviteToken: string): Promise<unknown> {
  return httpPost(ctx, '/api/v1/auth/accept-invite', { invite_token: inviteToken });
}

/* ------------------------------- 设备 ------------------------------- */

export function listDevices(ctx: ApiContext): Promise<{ items: DeviceRow[] }> {
  return httpGet<{ items: DeviceRow[] }>(ctx, '/api/v1/identity/devices');
}

export function createPairingCode(
  ctx: ApiContext,
  deviceNameHint?: string,
): Promise<{ pairing_code: string; code_ref: string; expires_at: string; max_attempts: number; instructions: string }> {
  return httpPost(ctx, '/api/v1/identity/devices/pairing-codes', {
    device_name_hint: deviceNameHint || undefined,
  });
}

export function rotateDevice(
  ctx: ApiContext,
  deviceRef: string,
): Promise<{ device_ref: string; device_credential: string; credential_version: number; rotated_at: string }> {
  return httpPost(ctx, `/api/v1/identity/devices/${encodeURIComponent(deviceRef)}/rotate`);
}

export function revokeDevice(
  ctx: ApiContext,
  deviceRef: string,
): Promise<{ device_ref: string; status: string; revoked_at: string | null }> {
  return httpDelete(ctx, `/api/v1/identity/devices/${encodeURIComponent(deviceRef)}`);
}
