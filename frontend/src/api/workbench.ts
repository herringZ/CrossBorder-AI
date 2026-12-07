import type {
  InventoryRow,
  MemberRow,
  OrderDetail,
  OrderRow,
  Paged,
  ProductDetail,
  ProductRow,
  StoreFormValues,
  WorkbenchStore,
} from '../types';
import {
  buildInventoryItem,
  buildOrderDetail,
  buildProductDetail,
  mockInventoryByStore,
  mockMembersByOrg,
  mockOrdersByStore,
  mockProductsByStore,
  mockStoresByOrg,
} from '../data/workbenchMock';

/**
 * 工作台数据访问层（Mock / Live 双模式）。
 *
 * - Mock 模式（默认）：从 `data/workbenchMock.ts` 读取，带模拟网络延迟；新增/更新/解绑仅作用于内存。
 * - Live 模式：对 Demo/FastAPI 后端发起真实只读请求（商品/订单/库存/店铺），需在内存中持有 Demo 令牌。
 *   后端当前**只读**，未提供店铺新增/更新、成员列表等写接口；这些操作在 Live 模式下会返回
 *   ApiError(501)，由页面显式提示“Demo 后端未提供该接口”，绝不伪造成功。
 *
 * 安全：本模块**不记录**任何令牌/凭证到日志或本地存储；令牌仅经 Authorization 头传输。
 */

export interface ApiContext {
  dataSource: 'mock' | 'live';
  /** Demo 后端访问令牌（仅内存持有，绝不写入 localStorage / 日志） */
  token: string | null;
  /** 当前活动组织 ref（= organizations.slug） */
  orgRef: string;
}

/** 统一 API 错误：status=0 表示网络不可达。 */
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

const LATENCY = 320;

function delay<T>(value: T, ms = LATENCY): Promise<T> {
  return new Promise((resolve) => setTimeout(() => resolve(value), ms));
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function buildQuery(params?: Record<string, unknown>): string {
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
    throw new ApiError(401, '未连接后端：缺少访问令牌（请先在“账号与组织 → 数据接入”连接 Demo 后端）', 'unauthorized');
  }
  return ctx.token;
}

async function parseResponse<T>(resp: Response): Promise<T> {
  const text = await resp.text();
  let body: unknown;
  try {
    body = JSON.parse(text);
  } catch {
    body = text;
  }
  if (!resp.ok) {
    const b = body as Record<string, unknown> | string;
    const msg =
      typeof b === 'string'
        ? b
        : String((b?.detail as string) || (b?.message as string) || JSON.stringify(b));
    throw new ApiError(resp.status, `HTTP ${resp.status}: ${msg}`, (b as Record<string, unknown>)?.code as string | undefined);
  }
  return body as T;
}

async function httpGet<T>(ctx: ApiContext, path: string, params?: Record<string, unknown>): Promise<T> {
  const token = requireToken(ctx);
  let resp: Response;
  try {
    resp = await fetch(`${path}${buildQuery(params)}`, {
      headers: { Authorization: `Bearer ${token}` },
    });
  } catch {
    throw new ApiError(0, '无法连接后端服务（网络错误）');
  }
  return parseResponse<T>(resp);
}

async function httpPost<T>(ctx: ApiContext, path: string, body?: Record<string, unknown>): Promise<T> {
  const token = requireToken(ctx);
  let resp: Response;
  try {
    resp = await fetch(path, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${token}`,
        ...(body ? { 'Content-Type': 'application/json' } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, '无法连接后端服务（网络错误）');
  }
  return parseResponse<T>(resp);
}

/* ============================================================================
 * 店铺
 * ========================================================================== */

export async function listStores(ctx: ApiContext): Promise<WorkbenchStore[]> {
  if (ctx.dataSource === 'live') {
    const data = await httpGet<{ items: Array<Record<string, unknown>> }>(ctx, '/api/v1/stores');
    return (data.items || []).map((s) => ({
      id: Number(s.id),
      platform: (s.platform as WorkbenchStore['platform']) || 'Shopee',
      name: String(s.name || ''),
      external_store_id: String(s.external_store_id || ''),
      region: String(s.region || ''),
      // 后端店铺序列化未含 shop_type / last_sync_at（最小暴露）：Demo 侧以默认值占位。
      shop_type: 'LOCAL',
      status: (String(s.status || 'UNAUTHORIZED').toUpperCase() as WorkbenchStore['status']),
      last_sync_at: null,
      credential_masked: null,
    }));
  }
  return delay(clone(mockStoresByOrg[ctx.orgRef] || []));
}

export async function createStore(ctx: ApiContext, values: StoreFormValues): Promise<WorkbenchStore> {
  if (ctx.dataSource === 'live') {
    throw new ApiError(501, 'Demo 后端未提供店铺新增接口（当前仅 Mock 演示）', 'not_implemented');
  }
  const list = mockStoresByOrg[ctx.orgRef] || (mockStoresByOrg[ctx.orgRef] = []);
  const nextId = Math.max(0, ...list.map((s) => s.id)) + 1;
  const store: WorkbenchStore = {
    id: nextId,
    platform: values.platform,
    name: values.name,
    external_store_id: values.external_store_id,
    region: values.region,
    shop_type: values.shop_type,
    status: 'AUTHORIZING',
    last_sync_at: null,
    credential_masked: null,
  };
  list.push(store);
  return delay(clone(store));
}

export async function updateStore(
  ctx: ApiContext,
  storeId: number,
  values: StoreFormValues,
): Promise<WorkbenchStore> {
  if (ctx.dataSource === 'live') {
    throw new ApiError(501, 'Demo 后端未提供店铺更新接口（当前仅 Mock 演示）', 'not_implemented');
  }
  const list = mockStoresByOrg[ctx.orgRef] || [];
  const store = list.find((s) => s.id === storeId);
  if (!store) throw new ApiError(404, '店铺不存在', 'not_found');
  store.name = values.name;
  store.platform = values.platform;
  store.shop_type = values.shop_type;
  store.external_store_id = values.external_store_id;
  store.region = values.region;
  return delay(clone(store));
}

export async function unbindStore(ctx: ApiContext, storeId: number): Promise<{ store_id: number; status: string }> {
  if (ctx.dataSource === 'live') {
    return httpPost<{ store_id: number; status: string }>(ctx, `/api/v1/stores/${storeId}/unbind`);
  }
  const list = mockStoresByOrg[ctx.orgRef] || [];
  const store = list.find((s) => s.id === storeId);
  if (!store) throw new ApiError(404, '店铺不存在', 'not_found');
  store.status = 'UNAUTHORIZED';
  store.credential_masked = null;
  store.last_sync_at = null;
  return delay({ store_id: storeId, status: 'UNAUTHORIZED' });
}

export interface ConnectionTestResult {
  ok: boolean;
  latency_ms: number;
  message: string;
}

/**
 * 测试连接：仅做前置校验的**交互演示**，不发起真实 Shopee 调用（真实环境由后端鉴权后测试）。
 * 不保存、不回显传入的凭证明文。
 */
export async function testConnection(values: Pick<StoreFormValues, 'external_store_id' | 'credential'>): Promise<ConnectionTestResult> {
  const latency = 280 + (values.external_store_id.length * 37) % 400;
  if (!values.external_store_id.trim()) {
    return delay({ ok: false, latency_ms: latency, message: 'Shop ID 不能为空' });
  }
  if (!values.credential || values.credential.trim().length < 8) {
    return delay({ ok: false, latency_ms: latency, message: '凭证无效或过短（演示校验，未发起真实请求）' });
  }
  return delay({
    ok: true,
    latency_ms: latency,
    message: '连接校验通过（Mock 演示：未发起真实 Shopee 请求）',
  });
}

/* ============================================================================
 * 成员
 * ========================================================================== */

export async function listMembers(ctx: ApiContext): Promise<MemberRow[]> {
  if (ctx.dataSource === 'live') {
    throw new ApiError(501, 'Demo 后端未提供成员列表接口（当前仅 Mock 演示）', 'not_implemented');
  }
  return delay(clone(mockMembersByOrg[ctx.orgRef] || []));
}

/* ============================================================================
 * 商品（只读）
 * ========================================================================== */

export interface ProductQuery {
  offset?: number;
  page_size?: number;
  keyword?: string;
  item_status?: string; // 'ALL' 表示不限
}

export async function listProducts(ctx: ApiContext, storeId: number, query: ProductQuery = {}): Promise<Paged<ProductRow>> {
  const pageSize = query.page_size ?? 10;
  const offset = query.offset ?? 0;
  if (ctx.dataSource === 'live') {
    return httpGet<Paged<ProductRow>>(ctx, `/api/v1/stores/${storeId}/products`, {
      offset,
      page_size: pageSize,
      keyword: query.keyword,
      item_status: query.item_status && query.item_status !== 'ALL' ? query.item_status : undefined,
    });
  }
  const all = mockProductsByStore[storeId] || [];
  const kw = (query.keyword || '').trim().toLowerCase();
  const filtered = all.filter((p) => {
    const statusOk = !query.item_status || query.item_status === 'ALL' || p.item_status === query.item_status;
    const kwOk = !kw || String(p.item_id).includes(kw) || (p.item_name || '').toLowerCase().includes(kw);
    return statusOk && kwOk;
  });
  const items = filtered.slice(offset, offset + pageSize);
  return delay({
    items: clone(items),
    page: {
      total_count: filtered.length,
      mock: true,
      more: offset + pageSize < filtered.length,
      next_offset: offset + pageSize < filtered.length ? offset + pageSize : null,
    },
  });
}

export async function getProduct(ctx: ApiContext, storeId: number, itemId: number): Promise<ProductDetail> {
  if (ctx.dataSource === 'live') {
    return httpGet<ProductDetail>(ctx, `/api/v1/stores/${storeId}/products/${itemId}`);
  }
  const detail = buildProductDetail(storeId, itemId);
  if (!detail) throw new ApiError(404, '商品不存在', 'not_found');
  return delay(clone(detail));
}

/* ============================================================================
 * 订单（只读，≤15 天，PII 脱敏）
 * ========================================================================== */

export interface OrderQuery {
  page_size?: number;
  order_status?: string; // 'ALL' 表示不限
  time_from?: number; // Unix 秒
  time_to?: number; // Unix 秒
}

export async function listOrders(ctx: ApiContext, storeId: number, query: OrderQuery = {}): Promise<Paged<OrderRow>> {
  const pageSize = query.page_size ?? 10;
  if (ctx.dataSource === 'live') {
    return httpGet<Paged<OrderRow>>(ctx, `/api/v1/stores/${storeId}/orders`, {
      page_size: pageSize,
      order_status: query.order_status && query.order_status !== 'ALL' ? query.order_status : undefined,
      time_from: query.time_from,
      time_to: query.time_to,
    });
  }
  const all = mockOrdersByStore[storeId] || [];
  const filtered = all.filter((o) => {
    const statusOk = !query.order_status || query.order_status === 'ALL' || o.order_status === query.order_status;
    const t = o.create_time ?? 0;
    const fromOk = query.time_from === undefined || t >= query.time_from;
    const toOk = query.time_to === undefined || t <= query.time_to;
    return statusOk && fromOk && toOk;
  });
  return delay({
    items: clone(filtered.slice(0, pageSize)),
    page: { total_count: filtered.length, mock: true, more: false, next_cursor: null },
  });
}

export async function getOrder(ctx: ApiContext, storeId: number, orderSn: string): Promise<OrderDetail> {
  if (ctx.dataSource === 'live') {
    return httpGet<OrderDetail>(ctx, `/api/v1/stores/${storeId}/orders/${encodeURIComponent(orderSn)}`);
  }
  const detail = buildOrderDetail(storeId, orderSn);
  if (!detail) throw new ApiError(404, '订单不存在', 'not_found');
  return delay(clone(detail));
}

/* ============================================================================
 * 库存（只读）
 * ========================================================================== */

export interface InventoryQuery {
  offset?: number;
  page_size?: number;
  keyword?: string;
  item_status?: string;
}

export async function listInventory(ctx: ApiContext, storeId: number, query: InventoryQuery = {}): Promise<Paged<InventoryRow>> {
  const pageSize = query.page_size ?? 10;
  const offset = query.offset ?? 0;
  if (ctx.dataSource === 'live') {
    return httpGet<Paged<InventoryRow>>(ctx, `/api/v1/stores/${storeId}/inventory`, {
      offset,
      page_size: pageSize,
      item_status: query.item_status && query.item_status !== 'ALL' ? query.item_status : undefined,
    });
  }
  const all = mockInventoryByStore[storeId] || [];
  const kw = (query.keyword || '').trim().toLowerCase();
  const filtered = all.filter((r) => {
    const statusOk = !query.item_status || query.item_status === 'ALL' || r.item_status === query.item_status;
    const kwOk = !kw || String(r.item_id).includes(kw);
    return statusOk && kwOk;
  });
  const items = filtered.slice(offset, offset + pageSize);
  return delay({
    items: clone(items),
    page: { total_count: filtered.length, mock: true, more: offset + pageSize < filtered.length },
  });
}

export async function getInventory(ctx: ApiContext, storeId: number, itemId: number): Promise<InventoryRow> {
  if (ctx.dataSource === 'live') {
    return httpGet<InventoryRow>(ctx, `/api/v1/stores/${storeId}/inventory/${itemId}`);
  }
  const item = buildInventoryItem(storeId, itemId);
  if (!item) throw new ApiError(404, '库存不存在', 'not_found');
  return delay(clone(item));
}
