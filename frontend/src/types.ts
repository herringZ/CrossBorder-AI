// 全局类型定义（P2.7-004 Web 工作台原型，前端演示用，数据均为 Mock 或对接 Demo 后端）。
//
// 说明：
// - 视图模型字段命名尽量与后端只读 API（docs/API_SPEC.md §5.7）对齐，便于将来切换真实后端。
// - 与身份契约（docs/P2.7_IDENTITY.md §9）对齐：对外只用 org_ref(组织 slug)/user_ref/device_ref，
//   前端**不持有**任何内部主键或明文凭证。
// - 后端目前只提供“只读”业务 API；门店新增/更新/测试连接在 Demo 后端未提供写接口，
//   前端以 Mock 实现并显式标注，禁止据此声称联调成功。

/* ============================= 阶段 0 既有类型 ============================= */

export type AuthStatus = 'active' | 'expiring' | 'expired';

/** 店铺视图模型（阶段 0 示例数据，非真实 Shopee 返回） */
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

/* ============================= P2.7-004 工作台类型 ============================= */

/** 数据源：mock=前端 Mock 演示；live=对接 Demo/FastAPI 后端（需令牌） */
export type DataSource = 'mock' | 'live';

/** 成员角色（与后端 OrganizationMember.role 对齐） */
export type MemberRole = 'owner' | 'admin' | 'operator' | 'viewer';

/** 成员状态 */
export type MemberStatus = 'invited' | 'active' | 'disabled';

/** 店铺类型：本土店 / 跨境店 */
export type ShopType = 'LOCAL' | 'CB';

/** 店铺授权状态（与后端 StoreStatus 对齐） */
export type StoreStatus = 'AUTHORIZED' | 'AUTHORIZING' | 'UNAUTHORIZED' | 'EXPIRED';

/** 平台（当前仅 Shopee，预留可扩展） */
export type Platform = 'Shopee';

/** 当前登录用户的资料（最小暴露：不展示内部 user_id） */
export interface UserProfile {
  user_ref: string;
  email: string;
  display_name: string;
}

/** 组织 + 当前用户在该组织的角色（身份契约：org_ref = slug） */
export interface OrgBrief {
  org_ref: string;
  name: string;
  role: MemberRole;
  status: 'active' | 'suspended';
  is_active?: boolean;
}

/** 组织成员行（用于“成员角色”展示） */
export interface MemberRow {
  user_ref: string;
  email: string;
  display_name: string;
  role: MemberRole;
  status: MemberStatus;
  joined_at: string;
}

/** 店铺视图模型（工作台） */
export interface WorkbenchStore {
  id: number;
  platform: Platform;
  name: string;
  external_store_id: string; // Shop ID
  region: string;
  shop_type: ShopType;
  status: StoreStatus;
  last_sync_at: string | null;
  /** 后端返回的凭证仅以掩码形式示意（真实环境由服务端加密保存，前端不可见明文） */
  credential_masked?: string | null;
}

/** 店铺新增/更新表单载荷（凭证仅用于“测试连接”，不在前端持久化） */
export interface StoreFormValues {
  name: string;
  platform: Platform;
  shop_type: ShopType;
  external_store_id: string;
  region: string;
  credential?: string;
}

/** 商品列表行（对齐 ProductSummaryOut） */
export interface ProductRow {
  item_id: number;
  item_status: string;
  item_name?: string | null;
  update_time?: number | null;
}

/** 价格条目（对齐 price_info 元素，字段按官方结构宽松处理） */
export interface PriceInfo {
  currency?: string;
  original_price?: number;
  current_price?: number;
}

/** 库存摘要（stock_info_v2.summary_info） */
export interface StockSummary {
  summary_info?: {
    total_available_stock?: number;
    total_reserved_stock?: number;
  };
}

/** 商品详情（对齐 ProductDetailOut） */
export interface ProductDetail {
  item_id: number;
  category_id?: number | null;
  item_name?: string | null;
  item_sku?: string | null;
  price_info?: PriceInfo[];
  image?: Record<string, unknown> | null;
  weight?: string | null;
  item_status?: string | null;
  has_model?: boolean | null;
  stock_info_v2?: StockSummary | null;
}

/** 订单列表行（对齐 OrderSummaryOut；Mock 额外附带列表展示字段） */
export interface OrderRow {
  order_sn: string;
  order_status: string;
  create_time?: number | null;
  total_amount?: number | null;
  currency?: string | null;
  /** 买家脱敏标识（仅展示，非明文 PII） */
  buyer_masked?: string | null;
}

/** 订单项（对齐 OrderItemOut） */
export interface OrderItem {
  item_id?: number | null;
  item_name?: string | null;
  model_id?: number | null;
  model_sku?: string | null;
  quantity_purchased?: number | null;
}

/** 收件人地址（默认脱敏；masked=true 时字段为占位符） */
export interface RecipientAddress {
  name?: string | null;
  phone?: string | null;
  full_address?: string | null;
  masked: boolean;
}

/** 订单详情（对齐 OrderDetailOut） */
export interface OrderDetail {
  order_sn: string;
  order_status?: string | null;
  currency?: string | null;
  total_amount?: number | null;
  create_time?: number | null;
  update_time?: number | null;
  item_list?: OrderItem[];
  package_list?: Record<string, unknown>[];
  recipient_address?: RecipientAddress | null;
}

/** 库存行（对齐 InventoryItemOut；Mock 额外附带 last_sync_at 展示） */
export interface InventoryRow {
  item_id: number;
  model_id?: number | null;
  item_status?: string | null;
  model_status?: string | null;
  available?: number | null;
  reserved?: number | null;
  last_sync_at?: string | null;
}

/** 统一分页元信息（对齐 PageMeta） */
export interface PageMeta {
  more?: boolean;
  next_cursor?: string | null;
  next_offset?: number | null;
  total_count?: number | null;
  mock?: boolean;
}

/** 分页响应 */
export interface Paged<T> {
  items: T[];
  page: PageMeta;
}
