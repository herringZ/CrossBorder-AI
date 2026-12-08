import type {
  ConnectionTestResult,
  CredentialExpiry,
  CredentialStatus,
  InventoryRow,
  OrderDetail,
  OrderItem,
  OrderRow,
  Paged,
  ProductDetail,
  ProductRow,
  StoreFormValues,
  StoreStatus,
  ShopType,
  WorkbenchStore,
} from '../types';
import { ApiError, httpGet, httpPost } from './client';
import type { ApiContext } from './client';
import {
  buildInventoryItem,
  buildMockCredentialExpiry,
  buildMockCredentialStatus,
  buildOrderDetail,
  buildProductDetail,
  findMockStore,
  mockInventoryByStore,
  mockOrdersByStore,
  mockProductsByStore,
  mockStoresByOrg,
} from '../data/workbenchMock';

// 对外统一导出（页面从本模块引入 ApiContext / ApiError 即可）。
export { ApiError } from './client';
export type { ApiContext } from './client';

/**
 * 工作台数据访问层（Mock / Live 双模式）。
 *
 * - **Live**：对真实后端发起请求（P2.8 后端）。
 *   - 店铺：`/api/v1/stores`；凭证：`/stores/{id}/credentials*`；解绑/重授权：`/stores/{id}/unbind|reauth`；
 *     发起授权：`/api/v1/oauth/authorize`。
 *   - 商品/订单/库存：读取**本地同步镜像** `/api/v1/sync/stores/{id}/synced/{resource}`
 *     （含「最后同步」时间 synced_at；订单收件人 PII 已脱敏）。数据由同步任务写入。
 * - **Mock**：仅演示，数据集中在 `data/workbenchMock.ts`；生产构建默认禁用 Mock（见 config.ts）。
 *
 * 安全：本模块**不记录**任何令牌/凭证到日志或存储；凭证仅提交到后端加密保存，前端不回读明文。
 */

const LATENCY = 240;

function delay<T>(value: T, ms = LATENCY): Promise<T> {
  return new Promise((resolve) => setTimeout(() => resolve(value), ms));
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

type AnyRec = Record<string, unknown>;

/* ============================================================================
 * 店铺
 * ========================================================================== */

function mapStore(s: AnyRec): WorkbenchStore {
  const rawType = String(s.shop_type ?? 'unknown');
  const shopType: ShopType =
    rawType === 'local' || rawType === 'LOCAL'
      ? 'local'
      : rawType === 'cross_border' || rawType === 'CB'
        ? 'cross_border'
        : 'unknown';
  return {
    id: Number(s.id),
    platform: 'Shopee',
    name: String(s.name ?? ''),
    external_store_id: String(s.external_store_id ?? ''),
    region: (s.region as string | null) ?? null,
    shop_type: shopType,
    status: String(s.status ?? 'unauthorized').toLowerCase() as StoreStatus,
    last_sync_at: (s.last_sync_at as string | null) ?? null,
    credential_masked: (s.credential_masked as string | null) ?? null,
  };
}

export async function listStores(ctx: ApiContext): Promise<WorkbenchStore[]> {
  if (ctx.dataSource === 'live') {
    const data = await httpGet<{ items: AnyRec[] }>(ctx, '/api/v1/stores');
    return (data.items || []).map(mapStore);
  }
  return delay(clone(mockStoresByOrg[ctx.orgRef] || []));
}

/** Mock 模式新增店铺（本地内存）。Live 模式真实后端通过 OAuth 授权创建，不支持直连新增。 */
export async function createStoreMock(ctx: ApiContext, values: StoreFormValues): Promise<WorkbenchStore> {
  if (ctx.dataSource === 'live') {
    const res: any = await httpPost(ctx, '/api/v1/stores', {
      platform: String(values.platform || 'shopee').toLowerCase(),
      name: values.name,
      external_store_id: values.external_store_id,
      region: values.region || null,
      shop_type: values.shop_type || 'unknown',
      credential_type: (values as any).credential_type || 'access_token',
      credential: values.credential || '',
    });
    return {
      id: res.store_id,
      platform: values.platform,
      name: values.name,
      external_store_id: values.external_store_id,
      region: values.region || '',
      shop_type: values.shop_type || 'unknown',
      status: 'authorized',
      last_sync_at: null,
    } as unknown as WorkbenchStore;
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
    status: 'authorizing',
    last_sync_at: null,
    credential_masked: null,
  };
  list.push(store);
  return delay(clone(store));
}

/** Mock 模式更新店铺（本地内存）。Live 模式后端未提供店铺更新接口（NOT IMPLEMENTED，显式报错）。 */
export async function updateStoreMock(
  ctx: ApiContext,
  storeId: number,
  values: StoreFormValues,
): Promise<WorkbenchStore> {
  if (ctx.dataSource === 'live') {
    throw new ApiError(501, '真实后端未提供店铺更新接口（店铺信息由平台授权回填）。', 'not_implemented');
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

export async function unbindStore(
  ctx: ApiContext,
  storeId: number,
): Promise<{ store_id: number; status: string }> {
  if (ctx.dataSource === 'live') {
    return httpPost<{ store_id: number; status: string }>(ctx, `/api/v1/stores/${storeId}/unbind`);
  }
  const store = findMockStore(storeId);
  if (!store) throw new ApiError(404, '店铺不存在', 'not_found');
  store.status = 'unauthorized';
  store.credential_masked = null;
  store.last_sync_at = null;
  return delay({ store_id: storeId, status: 'unauthorized' });
}

export async function reauthStore(
  ctx: ApiContext,
  storeId: number,
): Promise<{ store_id?: number; status?: string } & AnyRec> {
  if (ctx.dataSource === 'live') {
    return httpPost<AnyRec>(ctx, `/api/v1/stores/${storeId}/reauth`);
  }
  const store = findMockStore(storeId);
  if (!store) throw new ApiError(404, '店铺不存在', 'not_found');
  store.status = 'authorizing';
  return delay({ store_id: storeId, status: 'authorizing' });
}

/** 发起 Shopee OAuth 授权（Live）：返回授权链接，需在白名单回调范围内完成。 */
export async function oauthAuthorize(
  ctx: ApiContext,
  redirectUri: string,
): Promise<{ authorize_url: string; state: string }> {
  if (ctx.dataSource !== 'live') {
    throw new ApiError(501, 'Mock 模式不发起真实 OAuth 授权。', 'not_available_mock');
  }
  return httpGet<{ authorize_url: string; state: string }>(ctx, '/api/v1/oauth/authorize', {
    redirect_uri: redirectUri,
  });
}

/* ============================================================================
 * 凭证管理（只写不可回读；测试连接只读探测）
 * ========================================================================== */

export interface CredentialUpsertPayload {
  access_token: string;
  refresh_token?: string;
  access_expires_in?: number;
  refresh_expires_in?: number;
  scopes?: string;
}

export async function upsertCredentials(
  ctx: ApiContext,
  storeId: number,
  payload: CredentialUpsertPayload,
): Promise<CredentialStatus> {
  if (ctx.dataSource === 'live') {
    return httpPost<CredentialStatus>(ctx, `/api/v1/stores/${storeId}/credentials`, payload);
  }
  const store = findMockStore(storeId);
  if (!store) throw new ApiError(404, '店铺不存在', 'not_found');
  // Mock：仅标记“已保存（掩码）”，绝不复刻明文。
  store.credential_masked = '****-****-****';
  store.status = 'authorized';
  return delay(buildMockCredentialStatus(store));
}

export async function getCredentialStatus(ctx: ApiContext, storeId: number): Promise<CredentialStatus> {
  if (ctx.dataSource === 'live') {
    return httpGet<CredentialStatus>(ctx, `/api/v1/stores/${storeId}/credentials`);
  }
  return delay(buildMockCredentialStatus(findMockStore(storeId)));
}

export async function getStoreAuthorization(ctx: ApiContext, storeId: number): Promise<any | null> {
  if (ctx.dataSource === 'live') {
    return httpGet<any>(ctx, `/api/v1/stores/${storeId}/authorization`);
  }
  return null;
}

export async function getCredentialExpiry(
  ctx: ApiContext,
  storeId: number,
  withinSeconds?: number,
): Promise<CredentialExpiry> {
  if (ctx.dataSource === 'live') {
    return httpGet<CredentialExpiry>(ctx, `/api/v1/stores/${storeId}/credentials/expiry`, {
      within_seconds: withinSeconds,
    });
  }
  return delay(buildMockCredentialExpiry(findMockStore(storeId)));
}

export async function testConnection(ctx: ApiContext, storeId: number): Promise<ConnectionTestResult> {
  if (ctx.dataSource === 'live') {
    return httpPost<ConnectionTestResult>(ctx, `/api/v1/stores/${storeId}/credentials/test`);
  }
  const store = findMockStore(storeId);
  const ok = Boolean(store?.credential_masked);
  return delay({
    store_id: storeId,
    mode: 'mock',
    mock: true,
    ok,
    request_id: ok ? 'mock-request-id' : null,
    latency_ms: ok ? 120 : 0,
    http_status: ok ? 200 : null,
    rate_limited: false,
    token_refreshed: false,
    error_code: ok ? null : 'credential_missing',
  });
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

async function fetchSynced(ctx: ApiContext, storeId: number, resource: string): Promise<AnyRec[]> {
  const data = await httpGet<{ items: AnyRec[] }>(
    ctx,
    `/api/v1/sync/stores/${storeId}/synced/${resource}`,
    { limit: 1000 },
  );
  return data.items || [];
}

function mapProduct(raw: AnyRec): ProductRow {
  return {
    item_id: Number(raw.item_id),
    item_status: (raw.item_status as string | null) ?? null,
    item_name: (raw.item_name as string | null) ?? null,
    update_time: null,
    synced_at: (raw.synced_at as string | null) ?? null,
  };
}

export async function listProducts(
  ctx: ApiContext,
  storeId: number,
  query: ProductQuery = {},
): Promise<Paged<ProductRow>> {
  const pageSize = query.page_size ?? 10;
  const offset = query.offset ?? 0;
  if (ctx.dataSource === 'live') {
    const rows = (await fetchSynced(ctx, storeId, 'products')).map(mapProduct);
    const kw = (query.keyword || '').trim().toLowerCase();
    const filtered = rows.filter((p) => {
      const statusOk = !query.item_status || query.item_status === 'ALL' || p.item_status === query.item_status;
      const kwOk = !kw || String(p.item_id).includes(kw) || (p.item_name || '').toLowerCase().includes(kw);
      return statusOk && kwOk;
    });
    return {
      items: filtered.slice(offset, offset + pageSize),
      page: {
        total_count: filtered.length,
        mock: false,
        more: offset + pageSize < filtered.length,
        next_offset: offset + pageSize < filtered.length ? offset + pageSize : null,
      },
    };
  }
  const all = mockProductsByStore[storeId] || [];
  const kw = (query.keyword || '').trim().toLowerCase();
  const filtered = all.filter((p) => {
    const statusOk = !query.item_status || query.item_status === 'ALL' || p.item_status === query.item_status;
    const kwOk = !kw || String(p.item_id).includes(kw) || (p.item_name || '').toLowerCase().includes(kw);
    return statusOk && kwOk;
  });
  return delay({
    items: clone(filtered.slice(offset, offset + pageSize)),
    page: { total_count: filtered.length, mock: true, more: offset + pageSize < filtered.length },
  });
}

export async function getProduct(ctx: ApiContext, storeId: number, itemId: number): Promise<ProductDetail> {
  if (ctx.dataSource === 'live') {
    const raw = (await fetchSynced(ctx, storeId, 'products')).find((p) => Number(p.item_id) === itemId);
    if (!raw) throw new ApiError(404, '商品不存在（可能尚未同步）', 'not_found');
    return {
      item_id: Number(raw.item_id),
      category_id: (raw.category_id as number | null) ?? null,
      item_name: (raw.item_name as string | null) ?? null,
      item_sku: (raw.item_sku as string | null) ?? null,
      item_status: (raw.item_status as string | null) ?? null,
      has_model: (raw.has_model as boolean | null) ?? null,
      skus: (raw.skus as ProductDetail['skus']) ?? [],
      synced_at: (raw.synced_at as string | null) ?? null,
    };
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

function mapOrderRow(raw: AnyRec): OrderRow {
  const rec = (raw.recipient as Record<string, unknown> | undefined) ?? undefined;
  const maskedName = rec ? (rec.name as string | null) : null;
  return {
    order_sn: String(raw.order_sn ?? ''),
    order_status: (raw.order_status as string | null) ?? null,
    create_time: (raw.create_time as number | null) ?? null,
    update_time: (raw.update_time as number | null) ?? null,
    total_amount: (raw.total_amount as number | null) ?? null,
    currency: (raw.currency as string | null) ?? null,
    buyer_masked: maskedName ?? '***',
    recipient: rec
      ? {
          name: (rec.name as string | null) ?? null,
          phone: (rec.phone as string | null) ?? null,
          full_address: (rec.full_address as string | null) ?? null,
          masked: true,
        }
      : null,
    synced_at: (raw.synced_at as string | null) ?? null,
  };
}

export async function listOrders(
  ctx: ApiContext,
  storeId: number,
  query: OrderQuery = {},
): Promise<Paged<OrderRow>> {
  const pageSize = query.page_size ?? 10;
  if (ctx.dataSource === 'live') {
    const rows = (await fetchSynced(ctx, storeId, 'orders')).map(mapOrderRow);
    const filtered = rows.filter((o) => {
      const statusOk = !query.order_status || query.order_status === 'ALL' || o.order_status === query.order_status;
      const t = o.create_time ?? 0;
      const fromOk = query.time_from === undefined || t >= query.time_from;
      const toOk = query.time_to === undefined || t <= query.time_to;
      return statusOk && fromOk && toOk;
    });
    return {
      items: filtered.slice(0, pageSize),
      page: { total_count: filtered.length, mock: false, more: filtered.length > pageSize },
    };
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
    page: { total_count: filtered.length, mock: true, more: false },
  });
}

export async function getOrder(ctx: ApiContext, storeId: number, orderSn: string): Promise<OrderDetail> {
  if (ctx.dataSource === 'live') {
    const raw = (await fetchSynced(ctx, storeId, 'orders')).find((o) => String(o.order_sn) === orderSn);
    if (!raw) throw new ApiError(404, '订单不存在（可能尚未同步）', 'not_found');
    const rec = (raw.recipient as Record<string, unknown> | undefined) ?? undefined;
    const items = ((raw.items as AnyRec[] | undefined) ?? []).map((it) => ({
      item_id: (it.item_id as number | null) ?? null,
      item_name: (it.item_name as string | null) ?? null,
      model_id: (it.model_id as number | null) ?? null,
      model_sku: (it.model_sku as string | null) ?? null,
      quantity_purchased: (it.quantity_purchased as number | null) ?? null,
    })) as OrderItem[];
    return {
      order_sn: String(raw.order_sn ?? ''),
      order_status: (raw.order_status as string | null) ?? null,
      currency: (raw.currency as string | null) ?? null,
      total_amount: (raw.total_amount as number | null) ?? null,
      create_time: (raw.create_time as number | null) ?? null,
      update_time: (raw.update_time as number | null) ?? null,
      item_list: items,
      package_list: [],
      recipient_address: rec
        ? {
            name: (rec.name as string | null) ?? null,
            phone: (rec.phone as string | null) ?? null,
            full_address: (rec.full_address as string | null) ?? null,
            masked: true,
          }
        : null,
      synced_at: (raw.synced_at as string | null) ?? null,
    };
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

function mapInventory(raw: AnyRec): InventoryRow {
  return {
    item_id: Number(raw.item_id),
    model_id: (raw.model_id as number | null) ?? null,
    item_status: (raw.item_status as string | null) ?? null,
    model_status: (raw.model_status as string | null) ?? null,
    available: (raw.available as number | null) ?? null,
    reserved: (raw.reserved as number | null) ?? null,
    last_sync_at: (raw.synced_at as string | null) ?? null,
  };
}

export async function listInventory(
  ctx: ApiContext,
  storeId: number,
  query: InventoryQuery = {},
): Promise<Paged<InventoryRow>> {
  const pageSize = query.page_size ?? 10;
  const offset = query.offset ?? 0;
  if (ctx.dataSource === 'live') {
    const rows = (await fetchSynced(ctx, storeId, 'inventory')).map(mapInventory);
    const kw = (query.keyword || '').trim().toLowerCase();
    const filtered = rows.filter((r) => {
      const statusOk = !query.item_status || query.item_status === 'ALL' || r.item_status === query.item_status;
      const kwOk = !kw || String(r.item_id).includes(kw);
      return statusOk && kwOk;
    });
    return {
      items: filtered.slice(offset, offset + pageSize),
      page: {
        total_count: filtered.length,
        mock: false,
        more: offset + pageSize < filtered.length,
      },
    };
  }
  const all = mockInventoryByStore[storeId] || [];
  const kw = (query.keyword || '').trim().toLowerCase();
  const filtered = all.filter((r) => {
    const statusOk = !query.item_status || query.item_status === 'ALL' || r.item_status === query.item_status;
    const kwOk = !kw || String(r.item_id).includes(kw);
    return statusOk && kwOk;
  });
  return delay({
    items: clone(filtered.slice(offset, offset + pageSize)),
    page: { total_count: filtered.length, mock: true, more: offset + pageSize < filtered.length },
  });
}

export async function getInventory(ctx: ApiContext, storeId: number, itemId: number): Promise<InventoryRow> {
  if (ctx.dataSource === 'live') {
    const raw = (await fetchSynced(ctx, storeId, 'inventory')).find((r) => Number(r.item_id) === itemId);
    if (!raw) throw new ApiError(404, '库存不存在（可能尚未同步）', 'not_found');
    return mapInventory(raw);
  }
  const item = buildInventoryItem(storeId, itemId);
  if (!item) throw new ApiError(404, '库存不存在', 'not_found');
  return delay(clone(item));
}
