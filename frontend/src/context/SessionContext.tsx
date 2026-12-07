import { createContext, useCallback, useContext, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import type { ActiveOrg, DataSource, MemberRole, OrgBrief, UserProfile } from '../types';
import type { ApiContext } from '../api/client';
import {
  authLogin,
  authLogout,
  authMe,
  authRefresh,
  authRegister,
  switchOrg as switchOrgApi,
} from '../api/identity';
import { MOCK_ALLOWED, DEFAULT_DATA_SOURCE } from '../config';
import { mockOrgs } from '../data/workbenchMock';

/**
 * 会话上下文（P2.8-04 Web Live 工作台）。
 *
 * 关键点：
 * - **真实鉴权**：登录/注册/组织切换/刷新/登出均走真实后端 `/api/v1/auth` 与 `/api/v1/identity`；不再伪造登录态。
 * - **令牌仅内存持有**：access/refresh 令牌保存在 React state（内存），**绝不写入 localStorage / sessionStorage / 日志**；
 *   刷新页面即失效，需重新登录（对应「禁止明文 Secret 入 LocalStorage/日志」）。
 * - **org-scoped 令牌**：多组织用户登录后令牌不含 org 声明，需切换组织换取 org 绑定令牌，数据页方可按租户访问。
 * - **Mock/Live 严格隔离**：生产默认禁用 Mock（见 config.ts）；Live 后端不可用**显式报错**，绝不静默回退 Mock。
 */

export interface RegisterPayload {
  email: string;
  password: string;
  invite_token?: string;
  display_name?: string;
}

export interface SessionContextValue {
  authenticated: boolean;
  user: UserProfile | null;
  dataSource: DataSource;
  /** 是否允许 Mock（生产默认 false） */
  mockAllowed: boolean;
  /** 访问令牌（仅内存，未持久化） */
  token: string | null;
  orgs: OrgBrief[];
  activeOrgRef: string | null;
  activeOrg: OrgBrief | null;
  role: MemberRole | null;
  /** 组织/数据源切换代数，用于触发数据页刷新 */
  orgEpoch: number;
  /** 供页面调用的统一 API 上下文（含 401 刷新钩子） */
  api: ApiContext;
  login: (email: string, password: string) => Promise<void>;
  /** 以演示模式进入（仅开发环境；生产禁用） */
  loginDemo: () => Promise<void>;
  register: (payload: RegisterPayload) => Promise<void>;
  logout: () => Promise<void>;
  switchOrg: (orgRef: string) => Promise<void>;
  refreshAccessToken: () => Promise<string | null>;
  /** 重新拉取当前用户 / 组织（创建组织、接受邀请、成员变更后刷新）。 */
  reload: () => Promise<void>;
}

const SessionContext = createContext<SessionContextValue | null>(null);

function delay(ms = 240): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [refreshToken, setRefreshToken] = useState<string | null>(null);
  const [dataSource, setDataSource] = useState<DataSource>(DEFAULT_DATA_SOURCE);
  const [orgs, setOrgs] = useState<OrgBrief[]>([]);
  const [activeOrgRef, setActiveOrgRef] = useState<string | null>(null);
  const [orgEpoch, setOrgEpoch] = useState(0);

  const authenticated = Boolean(user);
  const activeOrg = useMemo(() => orgs.find((o) => o.org_ref === activeOrgRef) || null, [orgs, activeOrgRef]);

  /** 刷新访问令牌（401 时由 API 客户端调用）。成功返回新 access token。 */
  const refreshAccessToken = useCallback(async (): Promise<string | null> => {
    if (!refreshToken) return null;
    try {
      const res = await authRefresh(refreshToken);
      setToken(res.access_token);
      if (res.refresh_token) setRefreshToken(res.refresh_token);
      if (res.orgs && res.orgs.length) setOrgs(res.orgs);
      if (res.active_org) setActiveOrgRef(res.active_org.org_ref);
      return res.access_token;
    } catch {
      return null;
    }
  }, [refreshToken]);

  const applyAuth = useCallback(
    async (res: {
      access_token: string;
      refresh_token?: string;
      user: UserProfile;
      active_org: ActiveOrg | null;
      orgs: OrgBrief[];
    }) => {
      let access = res.access_token;
      let ref = res.active_org?.org_ref ?? null;
      let nextOrgs = res.orgs || [];
      // 多组织且令牌未绑定 org：切换至第一个组织换取 org-scoped 令牌（否则数据接口 403）。
      if (!ref && nextOrgs.length > 0) {
        const sw = await switchOrgApi({ dataSource: 'live', token: access, orgRef: '' }, nextOrgs[0].org_ref);
        access = sw.access_token;
        ref = sw.active_org?.org_ref ?? nextOrgs[0].org_ref;
        nextOrgs = nextOrgs.map((o) => ({ ...o, is_active: o.org_ref === ref }));
      }
      setToken(access);
      setRefreshToken(res.refresh_token ?? null);
      setUser(res.user);
      setOrgs(nextOrgs);
      setActiveOrgRef(ref);
      setDataSource('live');
      setOrgEpoch((e) => e + 1);
    },
    [],
  );

  const login = useCallback(
    async (email: string, password: string) => {
      const res = await authLogin(email.trim(), password);
      await applyAuth(res);
    },
    [applyAuth],
  );

  const register = useCallback(
    async (payload: RegisterPayload) => {
      const res = await authRegister({
        email: payload.email.trim(),
        password: payload.password,
        invite_token: payload.invite_token?.trim() || undefined,
        display_name: payload.display_name?.trim() || undefined,
      });
      await applyAuth(res);
    },
    [applyAuth],
  );

  const loginDemo = useCallback(async () => {
    if (!MOCK_ALLOWED) {
      throw new Error('当前环境已禁用 Mock 演示模式（生产默认禁用）');
    }
    await delay();
    setUser({ user_ref: 'u_demo_owner', email: 'demo@mock.local', display_name: '演示用户', is_active: true });
    setOrgs(mockOrgs.map((o) => ({ ...o })));
    setActiveOrgRef(mockOrgs[0]?.org_ref ?? null);
    setToken(null);
    setRefreshToken(null);
    setDataSource('mock');
    setOrgEpoch((e) => e + 1);
  }, []);

  const logout = useCallback(async () => {
    if (dataSource === 'live' && token) {
      try {
        await authLogout({ dataSource: 'live', token, orgRef: activeOrgRef || '' }, refreshToken);
      } catch {
        // 登出后端失败不阻塞本地清理（令牌仅在内存，刷新即失效）。
      }
    }
    setUser(null);
    setToken(null);
    setRefreshToken(null);
    setOrgs([]);
    setActiveOrgRef(null);
    setDataSource(DEFAULT_DATA_SOURCE);
  }, [dataSource, token, refreshToken, activeOrgRef]);

  const switchOrg = useCallback(
    async (orgRef: string) => {
      if (orgRef === activeOrgRef) return;
      if (dataSource === 'live') {
        if (!token) throw new Error('未登录，无法切换组织');
        const res = await switchOrgApi({ dataSource: 'live', token, orgRef: activeOrgRef || '' }, orgRef);
        setToken(res.access_token);
        setActiveOrgRef(orgRef);
        setOrgs((prev) => prev.map((o) => ({ ...o, is_active: o.org_ref === orgRef })));
        setOrgEpoch((e) => e + 1);
        return;
      }
      await delay(200);
      setActiveOrgRef(orgRef);
      setOrgs((prev) => prev.map((o) => ({ ...o, is_active: o.org_ref === orgRef })));
      setOrgEpoch((e) => e + 1);
    },
    [activeOrgRef, dataSource, token],
  );

  const api = useMemo<ApiContext>(
    () => ({
      dataSource,
      token,
      orgRef: activeOrgRef || '',
      onUnauthorized: refreshAccessToken,
    }),
    [dataSource, token, activeOrgRef, refreshAccessToken],
  );

  const reload = useCallback(async () => {
    if (dataSource === 'live' && token) {
      const me = await authMe({ dataSource: 'live', token, orgRef: activeOrgRef || '' });
      setUser(me.user);
      if (me.orgs) setOrgs(me.orgs);
      if (me.active_org) setActiveOrgRef(me.active_org.org_ref);
    }
  }, [dataSource, token, activeOrgRef]);

  const value: SessionContextValue = {
    authenticated,
    user,
    dataSource,
    mockAllowed: MOCK_ALLOWED,
    token,
    orgs,
    activeOrgRef,
    activeOrg,
    role: activeOrg?.role ?? null,
    orgEpoch,
    api,
    login,
    loginDemo,
    register,
    logout,
    switchOrg,
    refreshAccessToken,
    reload,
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
