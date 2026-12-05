// 全局类型定义（阶段 0 原型，仅前端演示用）

export type AuthStatus = 'active' | 'expiring' | 'expired';

/** 店铺视图模型（示例数据，非真实 Shopee 返回） */
export interface StoreRow {
  key: string;
  name: string;
  platform: 'Shopee';
  shopId: string;
  region: string;
  authStatus: AuthStatus;
  tokenExpiresAt: string;
  lastSyncAt: string;
  productCount: number;
  orderCountToday: number;
}

/** Agent 任务视图模型 */
export interface AgentTaskRow {
  key: string;
  title: string;
  type: string;
  status: 'running' | 'waiting_approval' | 'done' | 'failed';
  store: string;
  updatedAt: string;
}

/** 待审批事项 */
export interface ApprovalRow {
  key: string;
  action: string;
  target: string;
  requestedBy: string;
  risk: 'low' | 'medium' | 'high';
  createdAt: string;
}
