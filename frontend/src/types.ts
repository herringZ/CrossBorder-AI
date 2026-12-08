// 全局类型定义（P2.8-04 Web Live 工作台）。
//
// 说明：
// - 视图模型字段命名与后端真实 API 对齐（docs/P2.8_IDENTITY.md / P2.8_SHOPEE_INTEGRATION.md / P2.8_SYNC.md）。
// - 身份契约：对外只用 org_ref(组织 slug)/user_ref/member_ref/device_ref；前端**不持有**任何内部主键或明文凭证。
// - 凭证只写不可回读：前端仅以 Input.Password 采集并提交，绝不落 LocalStorage / 日志 / 回显。

/* ============================= 阶段 0 既有类型（保留） ============================= */

export type AuthStatus = 'active' | 'expiring' | 'expired';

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

export interface AgentTaskRow {
  key: string;
  title: string;
  type: string;
  status: 'running' | 'waiting_approval' | 'done' | 'failed';
  store: string;
  updatedAt: string;
}

export interface ApprovalRow {
  key: string;
  action: string;
  target: string;
  requestedBy: string;
  risk: 'low' | 'medium' | 'high';
  createdAt: string;
}

/* ============================= 通用 ============================= */

/** 数据源：mock=前端演示；live=真实后端（默认生产） */
export type DataSource = 'mock' | 'live';

/** 成员角色（与后端 OrganizationMember.role 对齐） */
export type MemberRole = 'owner' | 'admin' | 'operator' | 'viewer';

/** 成员状态（与后端 MemberStatus 对齐） */
export type MemberStatus = 'invited' | 'active' | 'disabled';

/** 平台（当前仅 Shopee） */
export type Platform = 'Shopee';

/** 店铺类型（后端 ShopType 小写枚举；兼容旧 LOCAL/CB 展示） */
export type ShopType = 'local' | 'cross_border' | 'unknown';

/** 店铺授权状态（后端 StoreStatus） */
export type StoreStatus =
  | 'active'
  | 'inactive'
  | 'unauthorized'
  | 'authorizing'
  | 'authorized'
  | 'expired'
  | 'revoked';

/* ============================= 身份 / 认证 ============================= */

export interface UserProfile {
  user_ref: string;
  email: string;
  display_name?: string | null;
  is_active?: boolean;
}

/** 组织 + 当前用户角色（身份契约：org_ref = slug） */
export interface OrgBrief {
  org_ref: string;
  name: string;
  role: MemberRole;
  status: 'active' | 'suspended' | string;
  member_ref?: string;
  is_active?: boolean;
}

/** 活动组织（登录响应 / 切换响应中的精简结构） */
export interface ActiveOrg {
  org_ref: string;
  name: string;
  role: MemberRole;
}

/** 登录 / 注册 / 刷新 的令牌响应（refresh_token 仅内存持有） */
export interface AuthResult {
  access_token: string;
  refresh_token?: string;
  token_type?: string;
  expires_in?: number;
  refresh_expires_in?: number;
  user: UserProfile;
  active_org: ActiveOrg | null;
  orgs: OrgBrief[];
}

/** /api/v1/auth/me 响应 */
export interface MeResult {
  user: UserProfile;
  active_org: ActiveOrg | null;
  orgs: OrgBrief[];
}

/** 成员行（对齐 OrganizationService.list_members） */
export interface MemberRow {
  member_ref?: string;
  user_ref: string;
  email?: string | null;
  display_name?: string | null;
  role: MemberRole;
  status: MemberStatus;
  joined_at?: string | null;
}

/** 待接受邀请（对齐 list_invites；不含 token） */
export interface InviteRow {
  invite_ref: string;
  email: string;
  role: MemberRole;
  expires_at: string;
  created_at?: string | null;
}

/** 设备行（对齐 IdentityService.list_devices；无 secret） */
export interface DeviceRow {
  device_ref: string;
  device_name?: string | null;
  platform?: string;
  status?: string;
  credential_version?: number;
  active_org?: { org_ref: string; name: string } | null;
  created_at?: string | null;
  last_seen_at?: string | null;
  last_used_at?: string | null;
  expires_at?: string | null;
}

/** 新建邀请响应（invite_token 仅创建时返回一次） */
export interface InviteCreated {
  invite_token: string;
  email: string;
  role: MemberRole;
  expires_at: string;
}

/* ============================= 店铺 ============================= */

/** 店铺视图模型（GET /api/v1/stores） */
export interface WorkbenchStore {
  id: number;
  platform: Platform;
  name: string;
  external_store_id: string;
  region?: string | null;
  shop_type?: ShopType;
  status: StoreStatus;
  last_sync_at?: string | null;
  credential_masked?: string | null;
}

/** 店铺表单（新增走 OAuth 授权；编辑仅在 Mock 演示可用） */
export interface StoreFormValues {
  name: string;
  platform: Platform;
  shop_type: ShopType;
  external_store_id: string;
  region: string;
  /** 凭证仅用于安全输入 -> 提交到后端加密保存；绝不持久化到前端 */
  credential?: string;
  credential_type?: string;
}

/** 凭证安全视图（GET /stores/{id}/credentials） */
export interface CredentialStatus {
  store_id: number;
  store_status?: string;
  present?: boolean;
  has_access_token?: boolean;
  has_refresh_token?: boolean;
  credentials?: Array<Record<string, unknown>>;
  updated?: boolean;
}

/** 凭证失效提醒（GET /stores/{id}/credentials/expiry） */
export interface CredentialExpiry {
  store_id: number;
  threshold_seconds: number;
  has_expiring: boolean;
  should_refresh: boolean;
  refresh_reason?: string | null;
  credentials?: Array<Record<string, unknown>>;
}

/** 测试连接诊断（POST /stores/{id}/credentials/test） */
export interface ConnectionTestResult {
  store_id: number;
  mode?: string;
  ok: boolean;
  mock?: boolean;
  request_id?: string | null;
  latency_ms?: number | null;
  http_status?: number | null;
  platform_error_code?: string | null;
  error_code?: string | null;
  rate_limited?: boolean;
  retry_after?: number | null;
  token_refreshed?: boolean;
  checked_at?: string;
}

/* ============================= 商品 / 订单 / 库存（只读） ============================= */

export interface ProductRow {
  item_id: number;
  item_status: string | null;
  item_name?: string | null;
  tag?: Record<string, unknown> | null;
  update_time?: number | null;
  /** 本地同步镜像：最后同步时间（ISO） */
  synced_at?: string | null;
}

export interface PriceInfo {
  currency?: string;
  original_price?: number;
  current_price?: number;
}

export interface StockSummary {
  summary_info?: {
    total_available_stock?: number;
    total_reserved_stock?: number;
  };
}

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
  /** 本地同步镜像：SKU 列表 */
  skus?: Array<{ model_id?: number | null; model_sku?: string | null; model_status?: string | null }>;
  synced_at?: string | null;
}

export interface OrderRow {
  order_sn: string;
  order_status: string | null;
  create_time?: number | null;
  update_time?: number | null;
  total_amount?: number | null;
  currency?: string | null;
  buyer_masked?: string | null;
  recipient?: RecipientAddress | null;
  /** 本地同步镜像：最后同步时间（ISO） */
  synced_at?: string | null;
}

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
  /** 本地同步镜像：最后同步时间（ISO） */
  synced_at?: string | null;
}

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

export interface Paged<T> {
  items: T[];
  page: PageMeta;
}

/* ============================= 同步（配置 / 任务） ============================= */

export type SyncResource = 'products' | 'orders' | 'inventory';
export type SyncJobType = 'full' | 'incremental';
export type SyncJobStatus =
  | 'pending'
  | 'running'
  | 'success'
  | 'partial_success'
  | 'failed'
  | 'cancelled';

/** 同步配置（GET /api/v1/sync/configs） */
export interface SyncConfig {
  id: number;
  store_id: number;
  resource: SyncResource;
  job_type?: SyncJobType;
  sync_type?: SyncJobType;
  enabled: boolean;
  interval_minutes: number;
  scope?: Record<string, unknown>;
  last_run_at?: string | null;
  last_status?: string | null;
  last_count?: number | null;
  next_run_at?: string | null;
}

/** 同步任务统计（来自 CatalogSyncResult.as_dict + 时序字段） */
export interface SyncJobStats {
  resource?: string;
  fetched?: number;
  created?: number;
  updated?: number;
  skipped?: number;
  pages?: number;
  truncated?: boolean;
  errors?: string[];
  next_cursor?: string | null;
  progress?: { pages?: number; fetched?: number };
  started_at?: string;
  finished_at?: string;
  duration_ms?: number;
  [k: string]: unknown;
}

/** 同步任务（GET /api/v1/sync/jobs） */
export interface SyncJob {
  id: number;
  job_id?: number;
  store_id: number;
  organization_id?: number;
  platform?: string;
  resource: SyncResource;
  job_type?: SyncJobType;
  sync_type?: SyncJobType;
  status: SyncJobStatus;
  attempts?: number;
  idempotency_key?: string | null;
  requested_by_user_id?: number | null;
  scope?: Record<string, unknown>;
  started_at?: string | null;
  finished_at?: string | null;
  /** 对外不透明引用（sj_...），详情/重试使用；兼容数值 job_id。 */
  job_ref?: string | null;
  request_id?: string | null;
  /** 断点续传检查点（引擎字段，只读观测）。 */
  checkpoint?: Record<string, unknown> | null;
  heartbeat_at?: string | null;
  /** 任务级对账快照（P2.9-06）：平台返回 vs 新增/更新/未变/失败 vs 本地。 */
  reconciliation?: Reconciliation | null;
  stats?: SyncJobStats | null;
  error?: string | null;
  error_code?: string | null;
  deduplicated?: boolean;
}

/* ============================= 业务统计 / 数据质量（P2.9-06/07） ============================= */

/** 任务级对账快照（对齐 services/data_quality.build_reconciliation）。 */
export interface Reconciliation {
  resource?: string | null;
  platform_returned?: number;
  created?: number;
  updated?: number;
  unchanged?: number;
  failed?: number;
  local_total?: number;
  accounted?: number;
  balanced?: boolean;
}

export interface StatProductStats {
  total: number;
  active: number;
  soft_deleted: number;
  by_status: Record<string, number>;
}

export interface StatSkuStats {
  total: number;
}

/** 金额按币种隔离（绝不跨币种相加）。 */
export interface CurrencyAmount {
  currency: string | null;
  order_count: number;
  total_amount: number;
}

export interface StatOrderStats {
  total: number;
  status_distribution: Record<string, number>;
  amount_by_currency: CurrencyAmount[];
}

export interface LowStockSample {
  store_id: number;
  item_id: number | null;
  model_id: number | null;
  available: number | null;
  threshold: number | null;
}

export interface StatLowStock {
  low_stock_count: number;
  evaluated_count: number;
  no_threshold_count: number;
  no_available_count: number;
  samples: LowStockSample[];
}

export interface RecentSyncJob {
  job_ref?: string | null;
  id: number;
  store_id: number;
  resource: string;
  status: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface StatSync {
  total_jobs: number;
  by_status: Record<string, number>;
  failure_count: number;
  last_success_at: string | null;
  recent: RecentSyncJob[];
}

/** GET /api/v1/stats/overview */
export interface StatsOverview {
  store_id: number | null;
  products: StatProductStats;
  skus: StatSkuStats;
  orders: StatOrderStats;
  inventory: StatLowStock;
  sync: StatSync;
}

export interface DataQualityCheck {
  rule: string;
  status: 'passed' | 'warn' | 'failed';
  count: number;
  detail: string;
}

export interface DataQualitySummary {
  total: number;
  passed: number;
  warnings: number;
  failed: number;
  healthy: boolean;
}

/** GET /api/v1/stats/data-quality */
export interface DataQualityReport {
  organization_scope: string;
  store_id: number | null;
  summary: DataQualitySummary;
  checks: DataQualityCheck[];
}

/* ============================= P2.10-10 AI 运营工作台 ============================= */
//
// 说明：AI 工作台**不计算任何指标**——KPI 全部来自后端 stats API（/api/v1/stats/*），
// 分析/对话/建议/报告的指标均来自后端只读服务；LLM 仅「理解/解释/建议」。
// 对外结构对齐后端 P2.10 Agent Runtime / 运营建议 / 日报周报 的视图。

/** 只读工具声明（GET /api/v1/agent/tools；无 secret/PII） */
export interface AgentToolSpec {
  name: string;
  description: string;
  category: string;
  read_only: boolean;
  requires_store: boolean;
  input_schema?: Record<string, unknown>;
  output_schema?: Record<string, unknown>;
}

/** 会话视图（GET /api/v1/agent/sessions*） */
export interface AgentSession {
  id: number;
  title: string | null;
  current_store_id: number | null;
  time_range: Record<string, unknown>;
  status: string;
  message_count: number;
  last_activity_at: string | null;
  created_at: string | null;
}

export type AgentMessageRole = 'user' | 'assistant' | 'system' | string;

/** 助手消息 payload（工具调用摘要 + 数据依据 + 校验/限制） */
export interface AgentMessagePayload {
  intent?: string | null;
  tool?: string | null;
  status?: string;
  data_source?: string;
  data_as_of?: string | null;
  is_mock?: boolean;
  verified?: boolean;
  guard?: Record<string, unknown>;
  warnings?: string[];
  limitations?: string[];
  execution_id?: number;
}

export interface AgentMessage {
  id: number;
  role: AgentMessageRole;
  content: string;
  payload: AgentMessagePayload | null;
  created_at: string | null;
}

export type AgentExecutionStatus = 'success' | 'degraded' | 'rejected' | 'failed' | string;

/** 执行记录（GET /api/v1/agent/sessions/{id}/executions；审计，无 secret） */
export interface AgentExecution {
  id: number;
  intent: string;
  tool: string | null;
  params: Record<string, unknown> | null;
  status: AgentExecutionStatus;
  is_mock: boolean;
  data_as_of: string | null;
  warnings: string[] | null;
  limitations: string[] | null;
  result_summary?: string | null;
  error_code?: string | null;
  latency_ms?: number | null;
  request_id?: string | null;
  created_at: string | null;
}

/** 发送消息返回（POST /api/v1/agent/sessions/{id}/messages） */
export interface AgentTurnResult {
  session_id: number;
  message_id: number;
  execution_id: number;
  intent: string;
  tool: string | null;
  params: Record<string, unknown>;
  status: AgentExecutionStatus;
  answer: string;
  backend_summary: string;
  verified: boolean;
  guard: Record<string, unknown>;
  data: unknown;
  data_source: string;
  data_as_of: string | null;
  is_mock: boolean;
  warnings: string[];
  limitations: string[];
  generated_at: string;
}

/** 分析结论（后端确定性规则，可追溯 metric_refs） */
export interface AnalysisFinding {
  code: string;
  severity: 'info' | 'warning' | 'critical' | string;
  title: string;
  detail: string;
  metric_refs?: string[];
  recommended_action?: string | null;
}

/** LLM 洞察（叙述；与 metrics 严格隔离） */
export interface AnalysisAIInsight {
  provider: string;
  model: string;
  provider_type: string;
  is_mock: boolean;
  summary?: string;
  key_observations?: string[];
  risks?: string[];
  recommendations?: string[];
  verified?: boolean;
  guard?: Record<string, unknown>;
  latency_ms?: number;
  request_id?: string | null;
  generated_at?: string;
}

/** 统一分析信封（AnalysisEnvelope 的只读视图） */
export interface AnalysisEnvelope {
  analysis_type: string;
  analysis_version: string;
  org_scope?: string;
  store_id: number | null;
  time_range?: Record<string, unknown>;
  generated_at?: string;
  data_as_of: string | null;
  data_source: string;
  is_mock: boolean;
  metrics: Record<string, unknown>;
  findings: AnalysisFinding[];
  warnings: string[];
  evidence?: Record<string, unknown>;
  limitations: string[];
  ai_insight: AnalysisAIInsight | null;
  data_sufficiency: { sufficient: boolean; reason: string; row_basis?: Record<string, unknown> };
}

/** 运营建议 / 待办 */
export type SuggestionStatus = 'pending' | 'accepted' | 'dismissed' | 'completed' | string;
export type SuggestionPriority = 'low' | 'medium' | 'high' | 'critical' | string;

export interface OperationSuggestion {
  id: number;
  store_id: number | null;
  status: SuggestionStatus;
  priority: SuggestionPriority;
  source: string;
  source_ref?: string | null;
  analysis_type?: string | null;
  code?: string | null;
  title: string;
  detail: string;
  recommended_action?: string | null;
  metric_refs: string[];
  payload?: Record<string, unknown> | null;
  decided_by_user_id?: number | null;
  decided_at?: string | null;
  decision_note?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

/** 日报 / 周报 */
export type ReportType = 'daily' | 'weekly';
export type OperationReportStatus = 'pending' | 'ready' | 'stale' | 'failed' | string;
export type ReportTrigger = 'manual' | 'scheduled' | 'regenerate' | string;

export interface ReportSchedule {
  id: number;
  store_id: number | null;
  report_type: ReportType | string;
  timezone: string;
  enabled: boolean;
  schedule_hour: number;
  schedule_minute: number;
  schedule_weekday: number;
  last_run_at: string | null;
  last_period_key: string | null;
}

export interface OperationReportContent {
  store_id: number | null;
  overview: StatsOverview;
  analyses: Record<string, AnalysisEnvelope>;
  findings: Array<AnalysisFinding & { analysis_type: string }>;
  data_cutoff: string | null;
}

export interface OperationReport {
  id: number;
  store_id: number | null;
  report_type: ReportType | string;
  status: OperationReportStatus;
  trigger: ReportTrigger;
  timezone: string;
  period_start: string | null;
  period_end: string | null;
  period_label: string | null;
  period_key: string | null;
  data_cutoff: string | null;
  data_source: string;
  is_mock: boolean;
  version: number;
  attempt: number;
  idempotency_key?: string | null;
  summary: string;
  content?: OperationReportContent | null;
  warnings: string[] | null;
  limitations: string[] | null;
  error_code: string | null;
  generated_at: string | null;
  created_at?: string | null;
  idempotent?: boolean;
}
