import type {
  CredentialExpiry,
  CredentialStatus,
  InventoryRow,
  MemberRow,
  OrderDetail,
  OrderRow,
  OrgBrief,
  ProductDetail,
  ProductRow,
  SyncConfig,
  SyncJob,
  WorkbenchStore,
} from '../types';

/**
 * Web 工作台 Mock 数据集（唯一 Mock 来源）。
 *
 * ⚠️ 全部为前端演示数据，**不是**真实业务数据，也不代表任何真实 Shopee 接口返回。
 * - 仅在允许 Mock 的模式下使用（生产构建默认禁用 Mock，见 src/config.ts）。
 * - 组织/成员/店铺/商品/订单/库存确定性生成；切换组织切换不同租户数据集（演示多租户隔离）。
 * - 订单买家信息、收件地址均为**脱敏占位**（PII 默认脱敏）。
 */

/** 固定“当前时间”基准（秒），保证数据确定性、可复现。2026-12-08 00:00 (+08:00) */
const BASE_EPOCH = Math.floor(new Date('2026-12-08T00:00:00+08:00').getTime() / 1000);

/** 秒 -> 'YYYY-MM-DD HH:mm' */
function fmt(epochSeconds: number): string {
  const d = new Date(epochSeconds * 1000);
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(
    d.getMinutes(),
  )}`;
}

/* ------------------------------- 组织与成员 ------------------------------- */

export const mockOrgs: OrgBrief[] = [
  { org_ref: 'starlight', name: '星辰跨境电商', role: 'owner', status: 'active' },
  { org_ref: 'global-trade', name: 'Global Trade Co.', role: 'admin', status: 'active' },
  { org_ref: 'pacific', name: '太平洋优选', role: 'viewer', status: 'active' },
];

export const mockMembersByOrg: Record<string, MemberRow[]> = {
  starlight: [
    { member_ref: 'm_star_owner', user_ref: 'u_star_owner', email: 'owner@starlight.example', display_name: '林知行', role: 'owner', status: 'active', joined_at: '2026-01-05' },
    { member_ref: 'm_star_admin', user_ref: 'u_star_admin', email: 'ops@starlight.example', display_name: '赵敏', role: 'admin', status: 'active', joined_at: '2026-02-11' },
    { member_ref: 'm_star_op', user_ref: 'u_star_op', email: 'linhua@starlight.example', display_name: '林桦', role: 'operator', status: 'active', joined_at: '2026-03-20' },
    { member_ref: 'm_star_view', user_ref: 'u_star_view', email: 'chenmo@starlight.example', display_name: '陈默', role: 'viewer', status: 'disabled', joined_at: '2026-04-02' },
  ],
  'global-trade': [
    { member_ref: 'm_glb_admin', user_ref: 'u_glb_admin', email: 'admin@global-trade.example', display_name: 'Alex Chen', role: 'admin', status: 'active', joined_at: '2026-01-18' },
    { member_ref: 'm_glb_op', user_ref: 'u_glb_op', email: 'ivy@global-trade.example', display_name: 'Ivy Wong', role: 'operator', status: 'active', joined_at: '2026-02-25' },
    { member_ref: 'm_glb_view', user_ref: 'u_glb_view', email: 'sam@global-trade.example', display_name: 'Sam Lee', role: 'viewer', status: 'active', joined_at: '2026-05-09' },
  ],
  pacific: [
    { member_ref: 'm_pac_view', user_ref: 'u_pac_view', email: 'viewer@pacific.example', display_name: '王静', role: 'viewer', status: 'active', joined_at: '2026-06-01' },
  ],
};

/* ------------------------------- 店铺（可变更） ------------------------------- */

export const mockStoresByOrg: Record<string, WorkbenchStore[]> = {
  starlight: [
    { id: 1, platform: 'Shopee', name: 'SG 旗舰店', external_store_id: '218001', region: 'SG', shop_type: 'local', status: 'authorized', last_sync_at: fmt(BASE_EPOCH - 600), credential_masked: '****-****-3f2a' },
    { id: 2, platform: 'Shopee', name: 'MY 生活馆', external_store_id: '219002', region: 'MY', shop_type: 'cross_border', status: 'authorized', last_sync_at: fmt(BASE_EPOCH - 1800), credential_masked: '****-****-9c11' },
    { id: 3, platform: 'Shopee', name: 'TH 美妆店', external_store_id: '220103', region: 'TH', shop_type: 'local', status: 'authorizing', last_sync_at: null, credential_masked: null },
    { id: 4, platform: 'Shopee', name: 'ID 家居店', external_store_id: '221204', region: 'ID', shop_type: 'local', status: 'unauthorized', last_sync_at: null, credential_masked: null },
  ],
  'global-trade': [
    { id: 101, platform: 'Shopee', name: 'US 户外旗舰', external_store_id: '301001', region: 'US', shop_type: 'local', status: 'authorized', last_sync_at: fmt(BASE_EPOCH - 900), credential_masked: '****-****-77be' },
    { id: 102, platform: 'Shopee', name: 'PH 数码', external_store_id: '302002', region: 'PH', shop_type: 'cross_border', status: 'authorized', last_sync_at: fmt(BASE_EPOCH - 2400), credential_masked: '****-****-0a44' },
  ],
  pacific: [
    { id: 201, platform: 'Shopee', name: 'VN 家居', external_store_id: '401001', region: 'VN', shop_type: 'local', status: 'authorized', last_sync_at: fmt(BASE_EPOCH - 3600), credential_masked: '****-****-55d0' },
  ],
};

/* ------------------------------- 生成器 ------------------------------- */

const PRODUCT_NAMES = [
  '纯棉短袖 T 恤', '便携不锈钢保温杯', '无线蓝牙耳机', '多功能收纳盒', '记忆棉护颈枕',
  'USB 快充数据线', '户外折叠椅', '厨房硅胶铲套装', '儿童益智积木', '保湿补水面膜',
  '运动速干毛巾', '桌面 LED 台灯', '防滑瑜伽垫', '玻璃保鲜盒三件套', '宠物自动喂食器',
  '轻量登山背包', '车载手机支架', '棉麻餐桌布', '可折叠晾衣架', '香薰蜡烛礼盒',
  '不锈钢咖啡杯', '静音机械键盘', '亚麻四件套', '便携榨汁杯',
];

const ORDER_STATUSES = ['READY_TO_SHIP', 'SHIPPED', 'COMPLETED', 'CANCELLED', 'TO_CONFIRM_RECEIVE'];

const CURRENCY_BY_REGION_PREFIX: Record<string, string> = {
  '1': 'SGD', '2': 'MYR', '3': 'THB', '4': 'IDR', '101': 'USD', '102': 'PHP', '201': 'VND',
};

function seedProducts(storeId: number, count: number): ProductRow[] {
  const rows: ProductRow[] = [];
  for (let i = 0; i < count; i += 1) {
    const name = PRODUCT_NAMES[(storeId * 7 + i) % PRODUCT_NAMES.length];
    rows.push({
      item_id: storeId * 1000 + 100 + i,
      item_status: i % 9 === 0 ? 'BANNED' : 'NORMAL',
      item_name: `${name} ${i + 1} 号`,
      update_time: BASE_EPOCH - i * 6 * 3600,
    });
  }
  return rows;
}

function seedInventory(products: ProductRow[]): InventoryRow[] {
  return products.map((p, i) => ({
    item_id: p.item_id,
    model_id: null,
    item_status: p.item_status,
    model_status: p.item_status === 'NORMAL' ? 'NORMAL' : 'BANNED',
    available: Math.max(0, 60 - i * 3),
    reserved: i % 5,
    last_sync_at: fmt(BASE_EPOCH - i * 1800),
  }));
}

function seedOrders(storeId: number, count: number): OrderRow[] {
  const currency = CURRENCY_BY_REGION_PREFIX[String(storeId)] || 'USD';
  const rows: OrderRow[] = [];
  for (let i = 0; i < count; i += 1) {
    const created = BASE_EPOCH - i * 2 * 3600;
    const d = new Date(created * 1000);
    const ymd = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(
      d.getDate(),
    ).padStart(2, '0')}`;
    rows.push({
      order_sn: `${storeId}${ymd}${String(1000 + i)}`,
      order_status: ORDER_STATUSES[i % ORDER_STATUSES.length],
      create_time: created,
      total_amount: Math.round((19.9 + i * 3.5) * 100) / 100,
      currency,
      buyer_masked: `买***${String.fromCharCode(65 + (i % 26))}`,
    });
  }
  return rows;
}

const STORE_SIZES: Record<number, number> = {
  1: 24, 2: 18, 3: 12, 4: 0,
  101: 16, 102: 20,
  201: 10,
};

export const mockProductsByStore: Record<number, ProductRow[]> = {};
export const mockInventoryByStore: Record<number, InventoryRow[]> = {};
export const mockOrdersByStore: Record<number, OrderRow[]> = {};

for (const [idStr, size] of Object.entries(STORE_SIZES)) {
  const storeId = Number(idStr);
  const products = seedProducts(storeId, size);
  mockProductsByStore[storeId] = products;
  mockInventoryByStore[storeId] = seedInventory(products);
  mockOrdersByStore[storeId] = seedOrders(storeId, size === 0 ? 0 : Math.max(6, size));
}

/** 按 id 查找店铺（跨组织数据库） */
export function findMockStore(storeId: number): WorkbenchStore | undefined {
  for (const list of Object.values(mockStoresByOrg)) {
    const found = list.find((s) => s.id === storeId);
    if (found) return found;
  }
  return undefined;
}

/* ------------------------------- 详情构造 ------------------------------- */

export function buildProductDetail(storeId: number, itemId: number): ProductDetail | null {
  const row = (mockProductsByStore[storeId] || []).find((p) => p.item_id === itemId);
  if (!row) return null;
  const currency = CURRENCY_BY_REGION_PREFIX[String(storeId)] || 'USD';
  return {
    item_id: row.item_id,
    category_id: 100 + (itemId % 20),
    item_name: row.item_name,
    item_sku: `SKU-${row.item_id}`,
    price_info: [{ currency, original_price: 19.9 + (itemId % 50), current_price: 15.9 + (itemId % 50) }],
    image: null,
    weight: '0.35',
    item_status: row.item_status,
    has_model: itemId % 2 === 0,
    stock_info_v2: { summary_info: { total_available_stock: 60 - (itemId % 40), total_reserved_stock: itemId % 5 } },
  };
}

export function buildOrderDetail(storeId: number, orderSn: string): OrderDetail | null {
  const row = (mockOrdersByStore[storeId] || []).find((o) => o.order_sn === orderSn);
  if (!row) return null;
  return {
    order_sn: row.order_sn,
    order_status: row.order_status,
    currency: row.currency || 'USD',
    total_amount: row.total_amount,
    create_time: row.create_time,
    update_time: (row.create_time || BASE_EPOCH) + 3600,
    item_list: [
      { item_id: storeId * 1000 + 101, item_name: '纯棉短袖 T 恤 1 号', model_sku: 'TS-01-BLK', quantity_purchased: 1 },
      { item_id: storeId * 1000 + 102, item_name: '便携不锈钢保温杯 2 号', model_sku: 'CUP-02', quantity_purchased: 2 },
    ],
    package_list: [{ package_number: 'PKG-0001', logistic_status: 'LOGISTICS_REQUEST_CREATED' }],
    recipient_address: {
      name: '王**',
      phone: '09** *** ***',
      full_address: '台北市**区**路 *** 号',
      masked: true,
    },
  };
}

export function buildInventoryItem(storeId: number, itemId: number): InventoryRow | null {
  const list = mockInventoryByStore[storeId] || [];
  return list.find((r) => r.item_id === itemId) || null;
}

/* ------------------------------- 凭证 / 同步 Mock ------------------------------- */

export function buildMockCredentialStatus(store: WorkbenchStore | undefined): CredentialStatus {
  const present = Boolean(store?.credential_masked);
  return {
    store_id: store?.id ?? 0,
    store_status: store?.status,
    present,
    has_access_token: present,
    has_refresh_token: present,
    credentials: present
      ? [{ kind: 'access_token', status: 'active', masked: store?.credential_masked }]
      : [],
  };
}

export function buildMockCredentialExpiry(store: WorkbenchStore | undefined): CredentialExpiry {
  const present = Boolean(store?.credential_masked);
  return {
    store_id: store?.id ?? 0,
    threshold_seconds: 86400,
    has_expiring: false,
    should_refresh: !present,
    refresh_reason: present ? null : 'missing_refresh_token',
    credentials: [],
  };
}

const MOCK_NOW = fmt(BASE_EPOCH - 300);

export const mockSyncConfigsByOrg: Record<string, SyncConfig[]> = {
  starlight: [
    { id: 1, store_id: 1, resource: 'products', job_type: 'incremental', sync_type: 'incremental', enabled: true, interval_minutes: 60, scope: { page_size: 50 }, last_run_at: MOCK_NOW, last_status: 'success', last_count: 24, next_run_at: fmt(BASE_EPOCH + 3300) },
    { id: 2, store_id: 1, resource: 'orders', job_type: 'incremental', sync_type: 'incremental', enabled: true, interval_minutes: 30, scope: { page_size: 50 }, last_run_at: MOCK_NOW, last_status: 'partial_success', last_count: 18, next_run_at: fmt(BASE_EPOCH + 1500) },
    { id: 3, store_id: 2, resource: 'inventory', job_type: 'incremental', sync_type: 'incremental', enabled: false, interval_minutes: 120, scope: {}, last_status: null, last_count: 0, next_run_at: null },
  ],
};

export const mockSyncJobsByOrg: Record<string, SyncJob[]> = {
  starlight: [
    { id: 41, store_id: 1, resource: 'products', job_type: 'incremental', sync_type: 'incremental', status: 'success', attempts: 1, started_at: fmt(BASE_EPOCH - 360), finished_at: MOCK_NOW, error: null, stats: { resource: 'products', fetched: 24, created: 2, updated: 22, skipped: 0, pages: 1, truncated: false, errors: [], duration_ms: 820 } },
    { id: 40, store_id: 1, resource: 'orders', job_type: 'incremental', sync_type: 'incremental', status: 'partial_success', attempts: 1, started_at: fmt(BASE_EPOCH - 1900), finished_at: fmt(BASE_EPOCH - 1800), error: 'timeout: deadline exceeded', stats: { resource: 'orders', fetched: 18, created: 3, updated: 15, skipped: 0, pages: 2, truncated: true, errors: ['timeout'], duration_ms: 540000 } },
    { id: 39, store_id: 2, resource: 'inventory', job_type: 'full', sync_type: 'full', status: 'failed', attempts: 3, started_at: fmt(BASE_EPOCH - 4000), finished_at: fmt(BASE_EPOCH - 3900), error: 'AuthenticationError: 凭证失效', stats: { resource: 'inventory', fetched: 0, created: 0, updated: 0, skipped: 0, pages: 0, errors: ['auth'], duration_ms: 1000 } },
  ],
};
