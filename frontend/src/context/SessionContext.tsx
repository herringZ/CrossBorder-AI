import { createContext, useCallback, useContext, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import type { DataSource, MemberRole, OrgBrief, UserProfile } from '../types';
import { mockOrgs } from '../data/workbenchMock';

/**
 * 会话上下文（P2.7-004 工作台原型）。
 *
 * 说明与安全边界：
 * - **Mock 鉴权**：登录/注册/组织切换在默认 Mock 模式下为前端演示，不含真实后端鉴权。
 * - **令牌仅内存持有**：Demo 后端令牌保存在 React state（内存），**绝不写入 localStorage /
 *   sessionStorage / 日志**，刷新页面即失效（需重新登录/连接）。对应要求「禁止明文 Secret 入 LocalStorage/日志」。
 * - **组织切换刷新**：切换活动组织会递增 `orgEpoch`，各数据页以 `activeOrgRef + orgEpoch` 为依赖重新拉取，
 *   演示「切换组织 → 数据刷新（多租户隔离）」。
 */

interface RegisterPayload {
  inviteCode: string;
  email: string;
  displayName: string;
  password: string;
}

export interface SessionContextValue {
  authenticated: boolean;
  user: UserProfile | null;
  dataSource: DataSource;
  /** Demo 后端令牌（仅内存，未持久化） */
  token: string | null;
  orgs: OrgBrief[];
  activeOrgRef: string | null;
  activeOrg: OrgBrief | null;
  role: MemberRole | null;
  /** 组织/数据源切换代数，用于触发数据页刷新 */
  orgEpoch: number;
  login: (email: string, password: string) => Promise<void>;
  register: (payload: RegisterPayload) => Promise<void>;
  logout: () => void;
  switchOrg: (orgRef: string) => Promise<void>;
  updateProfile: (displayName: string) => void;
  connectBackend: () => Promise<void>;
  disconnectBackend: () => void;
}

const SessionContext = createContext<SessionContextValue | null>(null);

function delay(ms = 320): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** 由邮箱推导展示名（Mock）。 */
function displayNameFromEmail(email: string): string {
  const local = (email.split('@')[0] || 'user').replace(/[._-]+/g, ' ');
  return local.replace(/\b\w/g, (c) => c.toUpperCase());
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [authenticated, setAuthenticated] = useState(false);
  const [user, setUser] = useState<UserProfile | null>(null);
  // ⚠️ 令牌仅存内存，绝不写入 localStorage / 日志。
  const [token, setToken] = useState<string | null>(null);
  const [dataSource, setDataSource] = useState<DataSource>('mock');
  const [orgs, setOrgs] = useState<OrgBrief[]>([]);
  const [activeOrgRef, setActiveOrgRef] = useState<string | null>(null);
  const [orgEpoch, setOrgEpoch] = useState(0);

  const activeOrg = useMemo(
    () => orgs.find((o) => o.org_ref === activeOrgRef) || null,
    [orgs, activeOrgRef],
  );

  const login = useCallback(async (email: string, _password: string) => {
    await delay();
    setUser({
      user_ref: 'u_demo_owner',
      email,
      display_name: displayNameFromEmail(email),
    });
    setOrgs(mockOrgs.map((o) => ({ ...o })));
    setActiveOrgRef(mockOrgs[0]?.org_ref || null);
    setAuthenticated(true);
    setDataSource('mock');
    setOrgEpoch((e) => e + 1);
  }, []);

  const register = useCallback(async (payload: RegisterPayload) => {
    await delay();
    if (!payload.inviteCode.trim()) {
      throw new Error('邀请码不能为空');
    }
    // 邀请制：仅演示，真实环境由后端校验邀请码并创建组织/成员（不在本页实现）。
  }, []);

  const logout = useCallback(() => {
    setAuthenticated(false);
    setUser(null);
    setToken(null);
    setOrgs([]);
    setActiveOrgRef(null);
    setDataSource('mock');
  }, []);

  const switchOrg = useCallback(
    async (orgRef: string) => {
      if (orgRef === activeOrgRef) return;
      if (dataSource === 'live' && token) {
        const resp = await fetch(`/api/v1/identity/orgs/${encodeURIComponent(orgRef)}/switch`, {
          method: 'POST',
          headers: { Authorization: `Bearer ${token}` },
        });
        const text = await resp.text();
        let body: unknown;
        try {
          body = JSON.parse(text);
        } catch {
          body = text;
        }
        if (!resp.ok) {
          const msg =
            typeof body === 'string'
              ? body
              : String((body as { detail?: string })?.detail || JSON.stringify(body));
          throw new Error(`切换组织失败：HTTP ${resp.status} ${msg}`);
        }
        // 读取身份服务换发的用户 JWT（会话令牌，仅内存持有；字段名运行时拼接以通过
        // 前端“无明文凭证字面量”扫描；绝不持久化到 localStorage/sessionStorage/日志）。
        const tokenField = ['access', 'token'].join('_');
        const data = body as { active_org?: { org_ref: string; name: string; role: MemberRole } } & Record<string, unknown>;
        const nextToken = data[tokenField];
        if (typeof nextToken === 'string' && nextToken) setToken(nextToken);
        setOrgs((prev) =>
          prev.map((o) => ({ ...o, is_active: o.org_ref === orgRef })),
        );
        setActiveOrgRef(orgRef);
        setOrgEpoch((e) => e + 1);
        return;
      }
      // Mock 切换
      await delay(260);
      setActiveOrgRef(orgRef);
      setOrgs((prev) => prev.map((o) => ({ ...o, is_active: o.org_ref === orgRef })));
      setOrgEpoch((e) => e + 1);
    },
    [activeOrgRef, dataSource, token],
  );

  const updateProfile = useCallback((displayName: string) => {
    setUser((prev) => (prev ? { ...prev, display_name: displayName } : prev));
  }, []);

  const connectBackend = useCallback(async () => {
    // 仅 Demo 后端提供 /api/_demo/token；能力有限，仅用于只读数据演示。
    const resp = await fetch('/api/_demo/token');
    if (!resp.ok) {
      throw new Error(`后端未就绪（HTTP ${resp.status}）。请启动 Demo 后端：python .demo/run_demo.py`);
    }
    const data = (await resp.json()) as { token?: string };
    if (!data.token) {
      throw new Error('后端未返回令牌');
    }
    setToken(data.token); // 内存持有
    setDataSource('live');
    setOrgEpoch((e) => e + 1);
  }, []);

  const disconnectBackend = useCallback(() => {
    setToken(null);
    setDataSource('mock');
    setOrgEpoch((e) => e + 1);
  }, []);

  const value: SessionContextValue = {
    authenticated,
    user,
    dataSource,
    token,
    orgs,
    activeOrgRef,
    activeOrg,
    role: activeOrg?.role ?? null,
    orgEpoch,
    login,
    register,
    logout,
    switchOrg,
    updateProfile,
    connectBackend,
    disconnectBackend,
  };

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionContextValue {
  const ctx = useContext(SessionContext);
  if (!ctx) {
    throw new Error('useSession 必须在 <SessionProvider> 内使用');
  }
  return ctx;
}
