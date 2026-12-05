import type { AgentTaskRow, ApprovalRow, StoreRow } from '../types';

/**
 * 阶段 0 原型示例数据（MOCK）。
 * 说明：T007 仅交付 Web 原型，尚未接入后端 / Shopee API，以下数据为界面演示用，
 * 不是真实业务数据，也不代表任何真实 Shopee 接口返回。禁止据此声称联调成功。
 */

export const mockStores: StoreRow[] = [
  {
    key: 's1',
    name: 'SG 旗舰店',
    platform: 'Shopee',
    shopId: '2180****01',
    region: '新加坡 SG',
    authStatus: 'active',
    tokenExpiresAt: '2026-12-28 10:00',
    lastSyncAt: '2026-12-03 00:10',
    productCount: 1284,
    orderCountToday: 96,
  },
  {
    key: 's2',
    name: 'MY 生活馆',
    platform: 'Shopee',
    shopId: '2190****07',
    region: '马来西亚 MY',
    authStatus: 'expiring',
    tokenExpiresAt: '2026-12-05 22:30',
    lastSyncAt: '2026-12-02 23:40',
    productCount: 642,
    orderCountToday: 41,
  },
  {
    key: 's3',
    name: 'TH 美妆店',
    platform: 'Shopee',
    shopId: '2201****33',
    region: '泰国 TH',
    authStatus: 'active',
    tokenExpiresAt: '2026-12-26 08:15',
    lastSyncAt: '2026-12-03 00:05',
    productCount: 938,
    orderCountToday: 73,
  },
  {
    key: 's4',
    name: 'ID 家居店',
    platform: 'Shopee',
    shopId: '2212****19',
    region: '印尼 ID',
    authStatus: 'expired',
    tokenExpiresAt: '2026-11-30 12:00',
    lastSyncAt: '2026-11-29 18:20',
    productCount: 0,
    orderCountToday: 0,
  },
];

export const mockAgentTasks: AgentTaskRow[] = [
  {
    key: 't1',
    title: '生成 SG 店冬季促销标题与卖点',
    type: '商品文案',
    status: 'done',
    store: 'SG 旗舰店',
    updatedAt: '2026-12-03 00:08',
  },
  {
    key: 't2',
    title: '批量调整 MY 店低库存商品价格',
    type: '价格调整',
    status: 'waiting_approval',
    store: 'MY 生活馆',
    updatedAt: '2026-12-03 00:04',
  },
  {
    key: 't3',
    title: '汇总 TH 店近 7 日订单异常',
    type: '数据分析',
    status: 'running',
    store: 'TH 美妆店',
    updatedAt: '2026-12-03 00:12',
  },
  {
    key: 't4',
    title: '同步 SG 店商品列表',
    type: '数据同步',
    status: 'failed',
    store: 'SG 旗舰店',
    updatedAt: '2026-12-02 23:58',
  },
];

export const mockApprovals: ApprovalRow[] = [
  {
    key: 'a1',
    action: '批量改价（32 个 SKU）',
    target: 'MY 生活馆',
    requestedBy: 'Agent · 价格调整',
    risk: 'high',
    createdAt: '2026-12-03 00:04',
  },
  {
    key: 'a2',
    action: '上架 8 个新商品',
    target: 'TH 美妆店',
    requestedBy: '运营 · 小林',
    risk: 'medium',
    createdAt: '2026-12-02 23:30',
  },
  {
    key: 'a3',
    action: '店铺重新授权',
    target: 'ID 家居店',
    requestedBy: '运营 · 陈默',
    risk: 'low',
    createdAt: '2026-12-02 21:10',
  },
];
