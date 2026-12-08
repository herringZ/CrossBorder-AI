import type {
  AgentExecution,
  AgentMessage,
  AgentSession,
  AgentToolSpec,
  AgentTurnResult,
  AnalysisEnvelope,
  AnalysisFinding,
  OperationReport,
  OperationReportStatus,
  OperationSuggestion,
  ReportSchedule,
  SuggestionPriority,
  SuggestionStatus,
} from '../types';
import { ApiError } from '../api/client';
import {
  buildMockDataQuality,
  buildMockLowStockStats,
  buildMockOrderStats,
  buildMockOverview,
  buildMockProductStats,
  buildMockSkuStats,
  buildMockSyncStats,
  mockStoreIdsForOrg,
} from './workbenchMock';

/**
 * P2.10-10 AI 运营工作台 · Mock 数据集（仅演示；生产构建默认禁用）。
 *
 * ⚠️ 所有数据为前端演示数据，**不是真实业务/模型输出**：
 * - KPI 与统计口径仍复用 `workbenchMock` 的确定性聚合（模拟后端 stats API）；
 * - Agent 对话/工具/执行/建议/报告均为本地确定性模拟，**不含任何真实 LLM 调用**；
 * - 严格区分 Mock / Live：Live 模式（api/ai.ts）走真实后端，失败显式报错，不回退 Mock；
 * - 无 secret / token / PII；Mock 状态在页面以醒目金色标识。
 */

const BASE_ISO = '2026-12-08T00:00:00+08:00';
const NOW_ISO = new Date(BASE_ISO).toISOString();
const MOCK_MODEL = 'mock-provider/offline';

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function isoMinus(minutes: number): string {
  return new Date(new Date(BASE_ISO).getTime() - minutes * 60 * 1000).toISOString();
}

/* ============================================================================
 * 只读工具清单（与后端 app/services/agent_tools.py 对齐；安全视图，无 secret）
 * ========================================================================== */

const STORE_INPUT_SCHEMA: Record<string, unknown> = {
  type: 'object',
  properties: {
    store_id: {
      type: ['integer', 'null'],
      description: '可选店铺 ID（须属当前组织；跨 org 将被拒绝）。缺省=全组织聚合。',
    },
  },
  additionalProperties: false,
};

function outputSchema(source: string): Record<string, unknown> {
  return {
    type: 'object',
    properties: {
      data: { type: 'object', description: `权威聚合数据（来源 ${source}）` },
      data_source: { type: 'string' },
      data_as_of: { type: ['string', 'null'] },
      is_mock: { type: 'boolean' },
      warnings: { type: 'array', items: { type: 'string' } },
      limitations: { type: 'array', items: { type: 'string' } },
    },
    required: ['data', 'data_source'],
  };
}

export const AGENT_TOOLS: AgentToolSpec[] = [
  ['stats.overview', '组织/店铺运营总览（商品/SKU/订单/库存/同步 聚合）', 'stats'],
  ['stats.products', '商品统计（总数/在架/软删/按状态/SKU）', 'stats'],
  ['stats.orders', '订单统计（总数/状态分布/金额按币种隔离）', 'stats'],
  ['stats.inventory', '库存低库存统计（阈值判定；未设阈值/缺失不误判）', 'stats'],
  ['stats.sync', '同步任务统计（按状态/失败数/最近成功/最近任务）', 'stats'],
  ['stats.data_quality', '数据质量体检（唯一键/孤儿/负库存/必填/软删观测）', 'stats'],
  ['analysis.product', '商品 AI 分析（后端 stats 聚合 + 规则结论 + LLM 解释）', 'analysis'],
  ['analysis.order', '订单 AI 分析（金额按币种隔离；规则结论 + LLM 解释）', 'analysis'],
  ['analysis.inventory', '库存 AI 分析（低库存阈值判定；规则结论 + LLM 解释）', 'analysis'],
  ['operation.suggestions', '待处理运营建议/待办列表（只读；决策仅记录不执行）', 'operation'],
].map(([name, description, category]) => ({
  name,
  description,
  category,
  read_only: true,
  requires_store: true,
  input_schema: STORE_INPUT_SCHEMA,
  output_schema: outputSchema(category === 'operation' ? 'operation_suggestions' : 'stats_api'),
}));

/* ============================================================================
 * 确定性意图识别（镜像后端 agent_intent.classify，仅用于 Mock 演示）
 * ========================================================================== */

const INTENT_RULES: Array<[string, string, string[]]> = [
  ['data_quality', 'stats.data_quality', ['数据质量', '质量体检', '对账', 'data quality', 'quality']],
  ['inventory', 'stats.inventory', ['库存', '低库存', '缺货', '断货', 'inventory', 'stock']],
  ['product', 'stats.products', ['商品', '产品', 'product', 'item', 'sku', 'listing']],
  ['order', 'stats.orders', ['订单', 'order']],
  ['sync', 'stats.sync', ['同步', 'sync']],
  ['suggestions', 'operation.suggestions', ['建议', '待办', 'suggestion', 'todo', 'task']],
  ['overview', 'stats.overview', ['总览', '概览', '总体', '大盘', '概况', '整体', 'overview', 'summary', 'dashboard']],
];
const ANALYSIS_KW = ['分析', '诊断', '洞察', '为什么', '归因', 'analyze', 'analysis', 'insight', 'diagnose'];
const ANALYSIS_TOOL: Record<string, string> = {
  product: 'analysis.product',
  order: 'analysis.order',
  inventory: 'analysis.inventory',
};

interface MockIntent {
  intent: string;
  tool: string | null;
  isAnalysis: boolean;
}

function classifyMock(message: string): MockIntent {
  const lowered = message.toLowerCase();
  const isAnalysis = ANALYSIS_KW.some((k) => lowered.includes(k));
  for (const [intent, tool, keywords] of INTENT_RULES) {
    if (keywords.some((k) => lowered.includes(k))) {
      let finalTool: string | null = tool;
      if (isAnalysis && ANALYSIS_TOOL[intent]) finalTool = ANALYSIS_TOOL[intent];
      return { intent, tool: finalTool, isAnalysis: !!ANALYSIS_TOOL[intent] && finalTool === ANALYSIS_TOOL[intent] };
    }
  }
  return { intent: 'unknown', tool: null, isAnalysis };
}

function fmtAmount(value: number | null): string {
  return value === null ? '缺失' : String(value);
}

/* ============================================================================
 * 分析信封（Mock，确定性，指标全部来自 stats 聚合）
 * ========================================================================== */

function baseLimitations(): string[] {
  return [
    '指标全部来自后端 stats API（本地镜像聚合），非实时平台直连；数据新鲜度见 data_as_of。',
    '数据来源为本地镜像（可能来自 Mock 同步）；真实平台数据核验 = NOT VERIFIED。',
    'AI 叙述为 Mock 演示，真实模型联调 = NOT VERIFIED；本工具只读，不进入 Phase 3。',
  ];
}

export function buildMockAnalysisEnvelope(
  orgRef: string,
  analysisType: string,
  storeId: number | null,
): AnalysisEnvelope {
  const overview = buildMockOverview(orgRef, storeId);
  const dataAsOf = overview.sync.last_success_at ?? null;
  let metrics: Record<string, unknown> = {};
  const findings: AnalysisFinding[] = [];
  let summary = '';
  let keyObservations: string[] = [];
  let risks: string[] = [];
  let recommendations: string[] = [];
  let sufficient = true;
  let reason = '数据充足：已基于后端聚合指标生成规则结论。';
  const evidence: Record<string, unknown> = { stats_snapshot: overview };

  if (analysisType === 'product') {
    const ps = buildMockProductStats(orgRef, storeId);
    const skus = buildMockSkuStats(orgRef, storeId);
    metrics = {
      'products.total': ps.total,
      'products.active': ps.active,
      'products.soft_deleted': ps.soft_deleted,
      'skus.total': skus.total,
    };
    const banned = ps.by_status?.BANNED ?? 0;
    if (ps.soft_deleted > 0) {
      findings.push({
        code: 'product.soft_deleted',
        severity: 'warning',
        title: '存在软删除/下架商品',
        detail: `共 ${ps.soft_deleted} 件商品处于软删除/下架状态（其中 BANNED ${banned} 件），可能影响在售结构。`,
        metric_refs: ['products.soft_deleted'],
        recommended_action: '核查下架商品原因，决定重新上架或清退。',
      });
    }
    if (findings.length === 0) {
      findings.push({
        code: 'product.healthy',
        severity: 'info',
        title: '商品结构正常',
        detail: `在架 ${ps.active} 件，未见需重点关注的下架异常。`,
        metric_refs: ['products.active'],
      });
    }
    sufficient = ps.total > 0;
    reason = sufficient ? '商品数据充足。' : '暂无商品数据，不下结论。';
    summary = `商品总数 ${ps.total} 件，在架 ${ps.active} 件，软删除 ${ps.soft_deleted} 件；SKU ${skus.total} 个。`;
    keyObservations = [`在架率 ${ps.total ? ((ps.active / ps.total) * 100).toFixed(1) : '0'}%。`];
    risks = ps.soft_deleted > 0 ? [`${ps.soft_deleted} 件商品已下架/软删。`] : [];
    recommendations = ['定期复核下架商品，保持商品结构健康。'];
  } else if (analysisType === 'order') {
    const os = buildMockOrderStats(orgRef, storeId);
    const grossByCur = os.amount_by_currency.map((c) => `${c.currency ?? '缺币种'} 订单 ${c.order_count} 笔、金额 ${fmtAmount(c.total_amount)}`);
    metrics = {
      'orders.total': os.total,
      'orders.currency_groups': os.amount_by_currency.length,
    };
    findings.push({
      code: 'order.currency_isolated',
      severity: 'info',
      title: '订单金额按币种隔离',
      detail: `共 ${os.amount_by_currency.length} 个币种分组，金额绝不跨币种相加。`,
      metric_refs: ['orders.currency_groups'],
    });
    sufficient = os.total > 0;
    reason = sufficient ? '订单数据充足。' : '暂无订单数据，不下结论。';
    summary = `订单总数 ${os.total} 笔；金额按币种隔离：${grossByCur.join('；') || '暂无。'}`;
    keyObservations = grossByCur;
    recommendations = ['关注高价值币种市场的订单转化。'];
  } else {
    const ls = buildMockLowStockStats(orgRef, storeId);
    metrics = {
      'inventory.low_stock_count': ls.low_stock_count,
      'inventory.evaluated_count': ls.evaluated_count,
      'inventory.no_threshold_count': ls.no_threshold_count,
      'inventory.no_available_count': ls.no_available_count,
    };
    if (ls.low_stock_count > 0) {
      findings.push({
        code: 'inventory.low_stock',
        severity: 'critical',
        title: '低库存风险',
        detail: `${ls.low_stock_count} 个 SKU 可用库存低于阈值（已评估 ${ls.evaluated_count} 项）。`,
        metric_refs: ['inventory.low_stock_count'],
        recommended_action: '对低库存 SKU 优先补货，或复核安全库存阈值是否合理。',
      });
    } else {
      findings.push({
        code: 'inventory.healthy',
        severity: 'info',
        title: '库存水位正常',
        detail: `已评估 ${ls.evaluated_count} 项，未见低于阈值的 SKU。`,
        metric_refs: ['inventory.evaluated_count'],
      });
    }
    sufficient = ls.evaluated_count > 0;
    reason = sufficient ? '库存数据充足。' : '库存数据不足（未配置阈值或库存缺失），不下结论。';
    summary = `低库存 ${ls.low_stock_count} 项（已评估 ${ls.evaluated_count}，无阈值 ${ls.no_threshold_count}，库存缺失 ${ls.no_available_count}）。`;
    keyObservations = [`无阈值项 ${ls.no_threshold_count}，库存缺失项 ${ls.no_available_count}。`];
    risks = ls.low_stock_count > 0 ? [`${ls.low_stock_count} 个 SKU 存在断货风险。`] : [];
    recommendations = ['为低库存 SKU 建立补货计划。'];
  }

  const metricProvenance = Object.keys(metrics).reduce<Record<string, string>>((acc, key) => ({ ...acc, [key]: 'stats_api' }), {});

  const envelope: AnalysisEnvelope = {
    analysis_type: analysisType,
    analysis_version: 'p2.10-mock-1',
    org_scope: 'self',
    store_id: storeId,
    time_range: { kind: 'snapshot', timezone: 'Asia/Shanghai' },
    generated_at: NOW_ISO,
    data_as_of: dataAsOf,
    data_source: 'stats_api',
    is_mock: true,
    metrics,
    findings,
    warnings: [],
    evidence: { ...evidence, metric_provenance: metricProvenance },
    limitations: baseLimitations(),
    ai_insight: sufficient
      ? {
          provider: 'mock',
          model: MOCK_MODEL,
          provider_type: 'mock',
          is_mock: true,
          summary,
          key_observations: keyObservations,
          risks,
          recommendations,
          verified: true,
          guard: { checked: true, note: 'mock narrative derived from backend metrics only' },
          latency_ms: 12,
          request_id: `mock-req-${analysisType}`,
          generated_at: NOW_ISO,
        }
      : null,
    data_sufficiency: { sufficient, reason, row_basis: { store_id: storeId } },
  };
  return envelope;
}

/* ============================================================================
 * 会话 / 消息 / 执行（Mock，按 org + 内存隔离）
 * ========================================================================== */

const sessionsByOrg: Record<string, AgentSession[]> = {};
const messagesBySession: Record<number, AgentMessage[]> = {};
const executionsBySession: Record<number, AgentExecution[]> = {};
let nextSessionId = 1;
let nextMessageId = 1;
let nextExecutionId = 1;

function sessionList(orgRef: string): AgentSession[] {
  return sessionsByOrg[orgRef] || (sessionsByOrg[orgRef] = []);
}

export function mockListSessions(orgRef: string): AgentSession[] {
  return clone([...sessionList(orgRef)].sort((a, b) => b.id - a.id));
}

export function mockCreateSession(
  orgRef: string,
  opts: { title?: string | null; store_id?: number | null; time_range?: Record<string, unknown> | null },
): AgentSession {
  const obj: AgentSession = {
    id: nextSessionId++,
    title: opts.title ?? null,
    current_store_id: opts.store_id ?? null,
    time_range: opts.time_range ?? { kind: 'snapshot', timezone: 'Asia/Shanghai' },
    status: 'active',
    message_count: 0,
    last_activity_at: NOW_ISO,
    created_at: NOW_ISO,
  };
  sessionList(orgRef).push(obj);
  messagesBySession[obj.id] = [];
  executionsBySession[obj.id] = [];
  return clone(obj);
}

function requireSession(orgRef: string, sessionId: number): AgentSession {
  const found = sessionList(orgRef).find((s) => s.id === sessionId);
  if (!found) throw new ApiError(404, `会话不存在：${sessionId}`, 'not_found');
  return found;
}

export function mockGetMessages(orgRef: string, sessionId: number): AgentMessage[] {
  requireSession(orgRef, sessionId);
  return clone(messagesBySession[sessionId] || []);
}

export function mockListExecutions(orgRef: string, sessionId: number): AgentExecution[] {
  requireSession(orgRef, sessionId);
  return clone(executionsBySession[sessionId] || []);
}

export function mockDeleteSession(orgRef: string, sessionId: number): { deleted: boolean; session_id: number } {
  requireSession(orgRef, sessionId);
  const idx = sessionList(orgRef).findIndex((s) => s.id === sessionId);
  if (idx >= 0) sessionList(orgRef).splice(idx, 1);
  delete messagesBySession[sessionId];
  delete executionsBySession[sessionId];
  return { deleted: true, session_id: sessionId };
}

function buildToolResult(
  orgRef: string,
  intent: MockIntent,
  storeId: number | null,
): { data: unknown; backendSummary: string; dataAsOf: string | null; source: string; warnings: string[] } {
  const warnings: string[] = [];
  let data: unknown = null;
  let backendSummary = '';
  let dataAsOf: string | null = null;
  let source = 'stats_api';

  switch (intent.intent) {
    case 'overview': {
      const d = buildMockOverview(orgRef, storeId);
      data = d;
      dataAsOf = d.sync.last_success_at ?? null;
      backendSummary = `商品总数 ${d.products.total}（在架 ${d.products.active}，软删 ${d.products.soft_deleted}）；订单 ${d.orders.total} 笔；低库存 ${d.inventory.low_stock_count} 项；同步任务 ${d.sync.total_jobs}，失败 ${d.sync.failure_count}。`;
      if (d.sync.failure_count > 0) warnings.push(`存在 ${d.sync.failure_count} 个失败的同步任务，数据可能不完整。`);
      break;
    }
    case 'product': {
      const d = buildMockProductStats(orgRef, storeId);
      data = d;
      backendSummary = `商品：总数 ${d.total}，在架 ${d.active}，软删 ${d.soft_deleted}。`;
      break;
    }
    case 'order': {
      const d = buildMockOrderStats(orgRef, storeId);
      data = d;
      backendSummary = `订单：总数 ${d.total}；金额按币种隔离：${d.amount_by_currency.map((c) => `${c.currency ?? '缺币种'} ${c.order_count} 笔/${fmtAmount(c.total_amount)}`).join('；') || '暂无'}。`;
      break;
    }
    case 'inventory': {
      const d = buildMockLowStockStats(orgRef, storeId);
      data = d;
      backendSummary = `低库存：${d.low_stock_count}；已评估 ${d.evaluated_count}，无阈值 ${d.no_threshold_count}，库存缺失 ${d.no_available_count}。`;
      break;
    }
    case 'sync': {
      const d = buildMockSyncStats(orgRef, storeId);
      data = d;
      dataAsOf = d.last_success_at ?? null;
      backendSummary = `同步：任务 ${d.total_jobs}，失败 ${d.failure_count}，最近成功 ${d.last_success_at ?? '无'}。`;
      break;
    }
    case 'data_quality': {
      const d = buildMockDataQuality(orgRef, storeId);
      data = d;
      backendSummary = `数据质量：共 ${d.summary.total} 项检查，通过 ${d.summary.passed}，告警 ${d.summary.warnings}，失败 ${d.summary.failed}，健康=${d.summary.healthy ? '是' : '否'}。`;
      break;
    }
    case 'suggestions': {
      const items = mockListSuggestions(orgRef, { status: 'pending', store_id: storeId ?? undefined });
      data = { items, total: items.length };
      source = 'operation_suggestions';
      backendSummary = items.length
        ? `待处理运营建议 ${items.length} 条：` + items.slice(0, 10).map((it) => `[${it.priority}] ${it.title}`).join('；')
        : '当前没有待处理的运营建议。';
      break;
    }
    default: {
      // 分析类意图
      const type = intent.tool?.startsWith('analysis.') ? intent.tool.split('.')[1] : 'product';
      const env = buildMockAnalysisEnvelope(orgRef, type, storeId);
      data = env;
      dataAsOf = env.data_as_of;
      source = env.data_source;
      backendSummary = env.ai_insight?.summary || env.data_sufficiency.reason;
      break;
    }
  }
  return { data, backendSummary, dataAsOf, source, warnings };
}

export function mockSendMessage(orgRef: string, sessionId: number, content: string): AgentTurnResult {
  const sessionObj = requireSession(orgRef, sessionId);
  const text = (content || '').trim();
  if (!text) throw new ApiError(400, '消息内容不能为空', 'invalid');

  const intent = classifyMock(text);
  const storeId = sessionObj.current_store_id ?? null;

  const userMsg: AgentMessage = {
    id: nextMessageId++,
    role: 'user',
    content: text,
    payload: null,
    created_at: NOW_ISO,
  };
  (messagesBySession[sessionId] || (messagesBySession[sessionId] = [])).push(userMsg);

  // AI 不可用演示：消息含「离线 / 不可用 / 降级」时降级为后端确定性摘要。
  const aiUnavailable = /离线|不可用|降级/.test(text);

  let status: string;
  let answer: string;
  let backendSummary = '';
  let data: unknown = null;
  let dataSource = 'stats_api';
  let dataAsOf: string | null = null;
  const isMock = true;
  const verified = true;
  const warnings: string[] = [];
  const limitations: string[] = [...baseLimitations()];
  const guard: Record<string, unknown> = { checked: true, note: 'mock' };

  if (!intent.tool) {
    status = 'success';
    answer = '未能识别查询意图。支持：商品、订单、库存、同步、数据质量、总览、运营建议；也可加「分析」获取 AI 分析（如「订单分析」）。';
    limitations.push('未识别到可执行意图，未调用任何工具。');
  } else {
    const built = buildToolResult(orgRef, intent, storeId);
    data = built.data;
    backendSummary = built.backendSummary;
    dataSource = built.source;
    dataAsOf = built.dataAsOf;
    warnings.push(...built.warnings);
    if (dataAsOf === null) limitations.push('无成功同步记录，数据新鲜度未知（data_as_of=None）。');
    if (aiUnavailable) {
      status = 'degraded';
      answer = backendSummary;
      warnings.push('AI 不可用（mock unavailable；llm_enabled=false / 无可用 provider）：已降级为后端确定性摘要，未使用 LLM 叙述。');
      limitations.push('未使用 LLM 组织，返回后端确定性摘要（不含编造）；真实模型联调 = NOT VERIFIED。');
      guard.checked = false;
    } else {
      status = 'success';
      answer = `${backendSummary}\n\n（AI 解读：以上数据均来自后端 stats API，未作任何推测；本回答为 Mock 演示，真实模型 = NOT VERIFIED。）`;
      warnings.push('AI 使用 MockProvider / 本地镜像，真实模型与真实平台数据 = NOT VERIFIED。');
    }
  }

  const execution: AgentExecution = {
    id: nextExecutionId++,
    intent: intent.intent,
    tool: intent.tool,
    params: { store_id: storeId },
    status,
    is_mock: isMock,
    data_as_of: dataAsOf,
    warnings: [...warnings],
    limitations: [...limitations],
    result_summary: (backendSummary || answer).slice(0, 2000),
    error_code: null,
    latency_ms: aiUnavailable ? 0 : 18,
    request_id: aiUnavailable ? null : `mock-req-${intent.intent}`,
    created_at: NOW_ISO,
  };
  (executionsBySession[sessionId] || (executionsBySession[sessionId] = [])).push(execution);

  const assistantMsg: AgentMessage = {
    id: nextMessageId++,
    role: 'assistant',
    content: answer,
    payload: {
      intent: intent.intent,
      tool: intent.tool,
      status,
      data_source: dataSource,
      data_as_of: dataAsOf,
      is_mock: isMock,
      verified,
      guard,
      warnings: [...warnings],
      limitations: [...limitations],
      execution_id: execution.id,
    },
    created_at: NOW_ISO,
  };
  (messagesBySession[sessionId] || (messagesBySession[sessionId] = [])).push(assistantMsg);

  sessionObj.message_count = (sessionObj.message_count || 0) + 2;
  sessionObj.last_activity_at = NOW_ISO;
  if (sessionObj.title === null && sessionObj.message_count <= 2) {
    sessionObj.title = text.slice(0, 24);
  }

  return {
    session_id: sessionId,
    message_id: assistantMsg.id,
    execution_id: execution.id,
    intent: intent.intent,
    tool: intent.tool,
    params: { store_id: storeId },
    status,
    answer,
    backend_summary: backendSummary,
    verified,
    guard,
    data,
    data_source: dataSource,
    data_as_of: dataAsOf,
    is_mock: isMock,
    warnings: [...warnings],
    limitations: [...limitations],
    generated_at: NOW_ISO,
  };
}

/* ============================================================================
 * 运营建议 / 待办（Mock，状态机镜像后端；决策仅记录，不执行任何业务写）
 * ========================================================================== */

const suggestionsByOrg: Record<string, OperationSuggestion[]> = {};
let nextSuggestionId = 1;

function seedSuggestions(orgRef: string): OperationSuggestion[] {
  const stores = mockStoreIdsForOrg(orgRef);
  const s1 = stores[0] ?? null;
  const s2 = stores[1] ?? s1;
  const rows: Array<Partial<OperationSuggestion> & { title: string; detail: string; priority: SuggestionPriority; status: SuggestionStatus }> = [
    {
      title: '低库存 SKU 优先补货',
      detail: '库存分析检出可用库存低于阈值的 SKU，建议优先补货以避免断货。',
      priority: 'critical',
      status: 'pending',
      analysis_type: 'inventory',
      code: 'inventory.low_stock',
      recommended_action: '对低库存 SKU 下达补货计划。',
      metric_refs: ['inventory.low_stock_count'],
      store_id: s1,
    },
    {
      title: '核查下架/软删商品',
      detail: '存在软删除/下架商品，可能影响在售商品结构，建议复核原因。',
      priority: 'high',
      status: 'accepted',
      analysis_type: 'product',
      code: 'product.soft_deleted',
      recommended_action: '复核下架商品并决定是否重新上架/清退。',
      metric_refs: ['products.soft_deleted'],
      store_id: s1,
    },
    {
      title: '关注多币种订单金额口径',
      detail: '订单金额按币种隔离统计，请勿跨币种直接相加。',
      priority: 'medium',
      status: 'completed',
      analysis_type: 'order',
      code: 'order.currency_isolated',
      recommended_action: '按币种分别复盘各市场经营情况。',
      metric_refs: ['orders.currency_groups'],
      store_id: s2,
    },
    {
      title: '人工：Q4 促销排期复盘',
      detail: '（人工录入）复盘 Q4 促销活动排期与备货节奏。',
      priority: 'low',
      status: 'dismissed',
      recommended_action: '整理复盘纪要归档。',
      metric_refs: [],
      store_id: null,
    },
  ];
  return rows.map((r) => ({
    id: nextSuggestionId++,
    store_id: r.store_id ?? null,
    status: r.status,
    priority: r.priority,
    source: r.analysis_type ? 'analysis' : 'manual',
    source_ref: r.code ? `${r.analysis_type}:${r.code}:${r.store_id ?? 'all'}` : null,
    analysis_type: r.analysis_type ?? null,
    code: r.code ?? null,
    title: r.title,
    detail: r.detail,
    recommended_action: r.recommended_action ?? null,
    metric_refs: r.metric_refs ?? [],
    payload: { analysis_version: 'p2.10-mock-1', data_as_of: NOW_ISO, is_mock: true, data_source: 'stats_api' },
    decided_by_user_id: r.status === 'pending' ? null : 1,
    decided_at: r.status === 'pending' ? null : NOW_ISO,
    decision_note: null,
    created_at: isoMinus(120),
    updated_at: NOW_ISO,
  }));
}

function suggestionList(orgRef: string): OperationSuggestion[] {
  return suggestionsByOrg[orgRef] || (suggestionsByOrg[orgRef] = seedSuggestions(orgRef));
}

export function mockListSuggestions(
  orgRef: string,
  filter: { status?: string; store_id?: number; priority?: string; limit?: number } = {},
): OperationSuggestion[] {
  let items = [...suggestionList(orgRef)];
  if (filter.status) items = items.filter((s) => s.status === filter.status);
  if (filter.store_id !== undefined) items = items.filter((s) => s.store_id === filter.store_id);
  if (filter.priority) items = items.filter((s) => s.priority === filter.priority);
  items.sort((a, b) => b.id - a.id);
  const limit = filter.limit ?? 100;
  return clone(items.slice(0, Math.max(1, Math.min(limit, 500))));
}

export function mockGetSuggestion(orgRef: string, suggestionId: number): OperationSuggestion {
  const found = suggestionList(orgRef).find((s) => s.id === suggestionId);
  if (!found) throw new ApiError(404, `建议不存在：${suggestionId}`, 'not_found');
  return clone(found);
}

const ACTION_TARGET: Record<string, SuggestionStatus> = {
  accept: 'accepted',
  dismiss: 'dismissed',
  complete: 'completed',
  reopen: 'pending',
};
const ACTION_ALLOWED: Record<string, SuggestionStatus[]> = {
  accept: ['pending'],
  dismiss: ['pending', 'accepted'],
  complete: ['accepted'],
  reopen: ['dismissed', 'completed'],
};

export function mockDecideSuggestion(
  orgRef: string,
  suggestionId: number,
  action: string,
  role: string | null,
  note?: string | null,
): OperationSuggestion {
  if (role === 'viewer') {
    throw new ApiError(403, '当前角色为 viewer（只读），无权处理运营建议。', 'forbidden');
  }
  const target = ACTION_TARGET[action];
  if (!target) throw new ApiError(400, `未知动作：${action}`, 'invalid');
  const found = suggestionList(orgRef).find((s) => s.id === suggestionId);
  if (!found) throw new ApiError(404, `建议不存在：${suggestionId}`, 'not_found');
  if (!ACTION_ALLOWED[action].includes(found.status)) {
    throw new ApiError(409, `非法状态流转：${found.status} --${action}--> ${target}`, 'conflict');
  }
  found.status = target;
  found.decided_at = NOW_ISO;
  found.decided_by_user_id = 1;
  found.decision_note = note ?? null;
  found.updated_at = NOW_ISO;
  return clone(found);
}

export function mockGenerateSuggestions(
  orgRef: string,
  analysisType: string,
  storeId: number | null,
  role: string | null,
): { created_count: number; skipped_count: number; items: OperationSuggestion[] } {
  if (role === 'viewer') {
    throw new ApiError(403, '当前角色为 viewer（只读），无权生成运营建议。', 'forbidden');
  }
  const env = buildMockAnalysisEnvelope(orgRef, analysisType, storeId);
  const created: OperationSuggestion[] = [];
  let skipped = 0;
  for (const f of env.findings) {
    if (!f.recommended_action && !['warning', 'critical'].includes(String(f.severity))) continue;
    const sourceRef = `${analysisType}:${f.code}:${storeId ?? 'all'}`;
    if (suggestionList(orgRef).some((s) => s.source === 'analysis' && s.source_ref === sourceRef)) {
      skipped += 1;
      continue;
    }
    created.push({
      id: nextSuggestionId++,
      store_id: storeId,
      status: 'pending',
      priority: f.severity === 'critical' ? 'critical' : f.severity === 'warning' ? 'high' : 'low',
      source: 'analysis',
      source_ref: sourceRef,
      analysis_type: analysisType,
      code: f.code,
      title: f.title,
      detail: f.detail,
      recommended_action: f.recommended_action ?? null,
      metric_refs: f.metric_refs ?? [],
      payload: { analysis_version: env.analysis_version, data_as_of: env.data_as_of, is_mock: env.is_mock, data_source: env.data_source },
      decided_by_user_id: null,
      decided_at: null,
      decision_note: null,
      created_at: NOW_ISO,
      updated_at: NOW_ISO,
    });
  }
  suggestionList(orgRef).push(...created);
  return { created_count: created.length, skipped_count: skipped, items: clone(created) };
}

/* ============================================================================
 * 日报 / 周报（Mock；无成功同步 => STALE，不伪造）
 * ========================================================================== */

const schedulesByOrg: Record<string, ReportSchedule[]> = {};
const reportsByOrg: Record<string, OperationReport[]> = {};
let nextScheduleId = 1;
let nextReportId = 1;

function defaultSchedules(): ReportSchedule[] {
  return [
    {
      id: nextScheduleId++,
      store_id: null,
      report_type: 'daily',
      timezone: 'Asia/Shanghai',
      enabled: true,
      schedule_hour: 8,
      schedule_minute: 0,
      schedule_weekday: 0,
      last_run_at: isoMinus(480),
      last_period_key: 'daily:2026-12-07',
    },
    {
      id: nextScheduleId++,
      store_id: null,
      report_type: 'weekly',
      timezone: 'Asia/Shanghai',
      enabled: false,
      schedule_hour: 9,
      schedule_minute: 0,
      schedule_weekday: 0,
      last_run_at: null,
      last_period_key: null,
    },
  ];
}

export function mockGetSchedules(orgRef: string): ReportSchedule[] {
  if (!schedulesByOrg[orgRef]) schedulesByOrg[orgRef] = defaultSchedules();
  return clone(schedulesByOrg[orgRef]);
}

export function mockUpsertSchedule(
  orgRef: string,
  body: {
    report_type: string;
    enabled: boolean;
    timezone: string;
    schedule_hour: number;
    schedule_minute: number;
    schedule_weekday: number;
    store_id?: number | null;
  },
  role: string | null,
): ReportSchedule {
  if (role === 'viewer') throw new ApiError(403, '当前角色为 viewer（只读），无权修改报告调度。', 'forbidden');
  if (!schedulesByOrg[orgRef]) schedulesByOrg[orgRef] = defaultSchedules();
  const list = schedulesByOrg[orgRef];
  let found = list.find((s) => s.report_type === body.report_type && (s.store_id ?? null) === (body.store_id ?? null));
  if (!found) {
    found = {
      id: nextScheduleId++,
      store_id: body.store_id ?? null,
      report_type: body.report_type,
      timezone: body.timezone,
      enabled: body.enabled,
      schedule_hour: body.schedule_hour,
      schedule_minute: body.schedule_minute,
      schedule_weekday: body.schedule_weekday,
      last_run_at: null,
      last_period_key: null,
    };
    list.push(found);
  } else {
    found.enabled = body.enabled;
    found.timezone = body.timezone;
    found.schedule_hour = body.schedule_hour;
    found.schedule_minute = body.schedule_minute;
    found.schedule_weekday = body.schedule_weekday;
  }
  return clone(found);
}

function buildReport(
  orgRef: string,
  reportType: string,
  storeId: number | null,
  opts: { status: OperationReportStatus; version: number; trigger: string; periodLabel: string; forceStale?: boolean; errorCode?: string | null },
): OperationReport {
  const overview = buildMockOverview(orgRef, storeId);
  const dataCutoff = opts.forceStale ? null : overview.sync.last_success_at ?? null;
  const analyses: Record<string, AnalysisEnvelope> = {};
  const findings: Array<AnalysisFinding & { analysis_type: string }> = [];
  for (const t of ['product', 'order', 'inventory']) {
    const env = buildMockAnalysisEnvelope(orgRef, t, storeId);
    analyses[t] = env;
    for (const f of env.findings) findings.push({ analysis_type: t, ...f });
  }
  const stale = dataCutoff === null;
  const summaryLines = [
    `${reportType === 'daily' ? '日报' : '周报'} ${opts.periodLabel}（店铺：${storeId ?? '全部'}；时区：Asia/Shanghai）`,
    dataCutoff ? `数据截止：${dataCutoff}` : '数据截止：无成功同步（数据过期）',
  ];
  if (stale) summaryLines.push('⚠ 无成功同步记录，报告标记为 STALE（数据过期，不提供结论性数据解读）。');
  summaryLines.push(`商品总数 ${overview.products.total}，在架 ${overview.products.active}；订单 ${overview.orders.total} 笔；低库存 ${overview.inventory.low_stock_count} 项。`);
  if (findings.length) summaryLines.push('规则结论：' + findings.map((f) => `[${f.severity}] ${f.title}`).join('；'));

  return {
    id: nextReportId++,
    store_id: storeId,
    report_type: reportType,
    status: opts.errorCode ? 'failed' : stale ? 'stale' : 'ready',
    trigger: opts.trigger,
    timezone: 'Asia/Shanghai',
    period_start: null,
    period_end: null,
    period_label: opts.periodLabel,
    period_key: `${reportType}:${opts.periodLabel}`,
    data_cutoff: dataCutoff,
    data_source: 'stats_api',
    is_mock: true,
    version: opts.version,
    attempt: 1,
    idempotency_key: `${reportType}:${storeId ?? 'all'}:${opts.periodLabel}:v${opts.version}`,
    summary: opts.errorCode ? '' : summaryLines.join('\n'),
    content: opts.errorCode
      ? null
      : {
          store_id: storeId,
          overview,
          analyses,
          findings,
          data_cutoff: dataCutoff,
        },
    warnings: overview.sync.failure_count ? [`存在 ${overview.sync.failure_count} 个失败同步任务，数据可能不完整。`] : [],
    limitations: [
      '指标全部来自后端 stats API（本地镜像聚合），非实时平台直连。',
      '数据来源为本地镜像（可能来自 Mock 同步）；真实平台数据核验 = NOT VERIFIED。',
      '报告只读，不执行任何写操作，不进入 Phase 3。',
      ...(stale ? ['无成功同步记录，报告标记 STALE（数据过期），不伪造数据。'] : []),
    ],
    error_code: opts.errorCode ?? null,
    generated_at: opts.errorCode ? null : NOW_ISO,
    created_at: NOW_ISO,
  };
}

function reportList(orgRef: string): OperationReport[] {
  if (!reportsByOrg[orgRef]) {
    reportsByOrg[orgRef] = [
      buildReport(orgRef, 'daily', null, { status: 'ready', version: 1, trigger: 'scheduled', periodLabel: '2026-12-07' }),
      buildReport(orgRef, 'weekly', null, { status: 'stale', version: 1, trigger: 'scheduled', periodLabel: '2026-W49', forceStale: true }),
      buildReport(orgRef, 'daily', null, { status: 'failed', version: 1, trigger: 'manual', periodLabel: '2026-12-06', errorCode: 'generation_failed' }),
    ];
  }
  return reportsByOrg[orgRef];
}

export function mockListReports(
  orgRef: string,
  filter: { report_type?: string; store_id?: number; limit?: number } = {},
): OperationReport[] {
  let items = [...reportList(orgRef)];
  if (filter.report_type) items = items.filter((r) => r.report_type === filter.report_type);
  if (filter.store_id !== undefined) items = items.filter((r) => r.store_id === filter.store_id);
  items.sort((a, b) => b.id - a.id);
  return clone(items.slice(0, Math.max(1, Math.min(filter.limit ?? 50, 200))));
}

export function mockGetReport(orgRef: string, reportId: number): OperationReport {
  const found = reportList(orgRef).find((r) => r.id === reportId);
  if (!found) throw new ApiError(404, `报告不存在：${reportId}`, 'not_found');
  return clone(found);
}

export function mockGenerateReport(
  orgRef: string,
  reportType: string,
  storeId: number | null,
  role: string | null,
): OperationReport {
  if (role === 'viewer') throw new ApiError(403, '当前角色为 viewer（只读），无权生成报告。', 'forbidden');
  const periodLabel = reportType === 'daily' ? '2026-12-08' : '2026-W50';
  const list = reportList(orgRef);
  const maxVersion = Math.max(0, ...list.filter((r) => r.report_type === reportType && (r.store_id ?? null) === storeId).map((r) => r.version));
  const report = buildReport(orgRef, reportType, storeId, {
    status: 'ready',
    version: maxVersion + 1,
    trigger: 'manual',
    periodLabel,
  });
  list.push(report);
  return clone(report);
}

export function mockRegenerateReport(orgRef: string, reportId: number, role: string | null): OperationReport {
  if (role === 'viewer') throw new ApiError(403, '当前角色为 viewer（只读），无权重新生成报告。', 'forbidden');
  const found = reportList(orgRef).find((r) => r.id === reportId);
  if (!found) throw new ApiError(404, `报告不存在：${reportId}`, 'not_found');
  const report = buildReport(orgRef, String(found.report_type), found.store_id, {
    status: 'ready',
    version: found.version + 1,
    trigger: 'regenerate',
    periodLabel: found.period_label ?? '2026-12-08',
  });
  reportList(orgRef).push(report);
  return clone(report);
}
