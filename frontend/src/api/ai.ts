import type {
  AgentExecution,
  AgentMessage,
  AgentSession,
  AgentToolSpec,
  AgentTurnResult,
  AnalysisEnvelope,
  OperationReport,
  OperationSuggestion,
  ReportSchedule,
} from '../types';
import { httpDelete, httpGet, httpPost, httpPut } from './client';
import type { ApiContext } from './client';
import { ApiError } from './client';
import {
  AGENT_TOOLS,
  buildMockAnalysisEnvelope,
  mockCreateSession,
  mockDecideSuggestion,
  mockDeleteSession,
  mockGenerateReport,
  mockGenerateSuggestions,
  mockGetMessages,
  mockGetReport,
  mockGetSchedules,
  mockListExecutions,
  mockListReports,
  mockListSessions,
  mockListSuggestions,
  mockRegenerateReport,
  mockSendMessage,
  mockUpsertSchedule,
} from '../data/aiWorkbenchMock';

/**
 * P2.10-10 AI 运营工作台 · 数据访问层（Mock / Live 双模式）。
 *
 * - **Live**：真实后端（P2.10 Agent Runtime / 运营建议 / 日报周报）。
 *   - 对话：`/api/v1/agent/tools|sessions|sessions/{id}/messages|executions`（只读工具 + 会话审计）。
 *   - 建议：`/api/v1/operation-suggestions`（列表/决策/生成；决策仅记录，不执行写）。
 *   - 报告：`/api/v1/operation-reports`（调度/历史/生成/详情/重新生成）。
 * - **Mock**：确定性演示（`data/aiWorkbenchMock.ts`），生产构建默认禁用（见 config.ts）。
 * - Live 失败显式报错，**绝不静默回退 Mock**。安全：本模块不写日志/不持久化任何令牌。
 */

const LATENCY = 180;

function delay<T>(value: T): Promise<T> {
  return new Promise((resolve) => setTimeout(() => resolve(JSON.parse(JSON.stringify(value)) as T), LATENCY));
}

type AnyRec = Record<string, unknown>;

/* ============================================================================
 * Agent 对话
 * ========================================================================== */

export async function listAgentTools(ctx: ApiContext): Promise<AgentToolSpec[]> {
  if (ctx.dataSource === 'live') {
    const data = await httpGet<{ tools: AgentToolSpec[] }>(ctx, '/api/v1/agent/tools');
    return data.tools || [];
  }
  return delay(AGENT_TOOLS);
}

export async function listAgentSessions(ctx: ApiContext): Promise<AgentSession[]> {
  if (ctx.dataSource === 'live') {
    const data = await httpGet<{ sessions: AgentSession[] }>(ctx, '/api/v1/agent/sessions');
    return data.sessions || [];
  }
  return delay(mockListSessions(ctx.orgRef));
}

export async function createAgentSession(
  ctx: ApiContext,
  payload: { title?: string | null; store_id?: number | null; time_range?: Record<string, unknown> | null },
): Promise<AgentSession> {
  if (ctx.dataSource === 'live') {
    return httpPost<AgentSession>(ctx, '/api/v1/agent/sessions', payload);
  }
  return delay(mockCreateSession(ctx.orgRef, payload));
}

export async function getAgentSession(
  ctx: ApiContext,
  sessionId: number,
): Promise<{ session: AgentSession; messages: AgentMessage[] }> {
  if (ctx.dataSource === 'live') {
    return httpGet<{ session: AgentSession; messages: AgentMessage[] }>(ctx, `/api/v1/agent/sessions/${sessionId}`);
  }
  // Mock：从会话列表取会话 + 消息。
  const session = mockListSessions(ctx.orgRef).find((s) => s.id === sessionId);
  if (!session) throw new ApiError(404, `会话不存在：${sessionId}`, 'not_found');
  return delay({ session, messages: mockGetMessages(ctx.orgRef, sessionId) });
}

export async function deleteAgentSession(ctx: ApiContext, sessionId: number): Promise<{ deleted: boolean; session_id: number }> {
  if (ctx.dataSource === 'live') {
    return httpDelete<{ deleted: boolean; session_id: number }>(ctx, `/api/v1/agent/sessions/${sessionId}`);
  }
  return delay(mockDeleteSession(ctx.orgRef, sessionId));
}

export async function listAgentExecutions(ctx: ApiContext, sessionId: number): Promise<AgentExecution[]> {
  if (ctx.dataSource === 'live') {
    const data = await httpGet<{ executions: AgentExecution[] }>(ctx, `/api/v1/agent/sessions/${sessionId}/executions`);
    return data.executions || [];
  }
  return delay(mockListExecutions(ctx.orgRef, sessionId));
}

export async function sendAgentMessage(ctx: ApiContext, sessionId: number, content: string): Promise<AgentTurnResult> {
  if (ctx.dataSource === 'live') {
    return httpPost<AgentTurnResult>(ctx, `/api/v1/agent/sessions/${sessionId}/messages`, { content });
  }
  return delay(mockSendMessage(ctx.orgRef, sessionId, content));
}

const ANALYSIS_LABEL: Record<string, string> = { product: '商品', order: '订单', inventory: '库存' };

/**
 * 运行一次分析（返回 AnalysisEnvelope）。
 *
 * Live：通过 Agent Runtime（分析意图 → analysis.* 工具）取得后端分析信封，用完即删临时会话，
 *       不新增后端路由（analytics 服务路由未接线，属既有约定）。
 * Mock：本地确定性构建。
 */
export async function runAnalysis(ctx: ApiContext, analysisType: string, storeId: number | null = null): Promise<AnalysisEnvelope> {
  if (ctx.dataSource === 'live') {
    const label = ANALYSIS_LABEL[analysisType] || analysisType;
    const session = await createAgentSession(ctx, { title: `${label}分析`, store_id: storeId });
    try {
      const turn = await sendAgentMessage(ctx, session.id, `${label}分析`);
      const env = turn.data as AnalysisEnvelope | null;
      if (!env || typeof env !== 'object' || !('analysis_type' in env)) {
        throw new ApiError(502, '分析结果为空（工具未返回分析信封）', 'empty_analysis');
      }
      return env;
    } finally {
      await deleteAgentSession(ctx, session.id).catch(() => undefined);
    }
  }
  return delay(buildMockAnalysisEnvelope(ctx.orgRef, analysisType, storeId));
}

/* ============================================================================
 * 运营建议 / 待办
 * ========================================================================== */

export interface SuggestionQuery {
  status?: string;
  store_id?: number;
  priority?: string;
  limit?: number;
}

export async function listSuggestions(ctx: ApiContext, query: SuggestionQuery = {}): Promise<OperationSuggestion[]> {
  if (ctx.dataSource === 'live') {
    const data = await httpGet<{ items: OperationSuggestion[]; total: number }>(ctx, '/api/v1/operation-suggestions', {
      status: query.status,
      store_id: query.store_id,
      priority: query.priority,
      limit: query.limit ?? 100,
    });
    return data.items || [];
  }
  return delay(mockListSuggestions(ctx.orgRef, query));
}

export async function decideSuggestion(
  ctx: ApiContext,
  suggestionId: number,
  action: 'accept' | 'dismiss' | 'complete' | 'reopen',
  role: string | null,
  note?: string | null,
): Promise<OperationSuggestion> {
  if (ctx.dataSource === 'live') {
    return httpPost<OperationSuggestion>(ctx, `/api/v1/operation-suggestions/${suggestionId}/decision`, { action, note });
  }
  return delay(mockDecideSuggestion(ctx.orgRef, suggestionId, action, role, note));
}

export async function generateSuggestions(
  ctx: ApiContext,
  analysisType: string,
  storeId: number | null,
  role: string | null,
): Promise<{ created_count: number; skipped_count: number; items: OperationSuggestion[] }> {
  if (ctx.dataSource === 'live') {
    return httpPost(ctx, '/api/v1/operation-suggestions/generate', {
      analysis_type: analysisType,
      store_id: storeId,
      only_actionable: true,
    });
  }
  return delay(mockGenerateSuggestions(ctx.orgRef, analysisType, storeId, role));
}

/* ============================================================================
 * 日报 / 周报
 * ========================================================================== */

export async function getReportSchedules(ctx: ApiContext): Promise<ReportSchedule[]> {
  if (ctx.dataSource === 'live') {
    const data = await httpGet<{ schedules: ReportSchedule[]; total: number }>(ctx, '/api/v1/operation-reports/schedules');
    return data.schedules || [];
  }
  return delay(mockGetSchedules(ctx.orgRef));
}

export interface ScheduleUpsertPayload {
  report_type: string;
  enabled: boolean;
  timezone: string;
  schedule_hour: number;
  schedule_minute: number;
  schedule_weekday: number;
  store_id?: number | null;
}

export async function upsertReportSchedule(
  ctx: ApiContext,
  payload: ScheduleUpsertPayload,
  role: string | null,
): Promise<ReportSchedule> {
  if (ctx.dataSource === 'live') {
    return httpPut<ReportSchedule>(ctx, '/api/v1/operation-reports/schedules', payload);
  }
  return delay(mockUpsertSchedule(ctx.orgRef, payload, role));
}

export interface ReportQuery {
  report_type?: string;
  store_id?: number;
  limit?: number;
}

export async function listReports(ctx: ApiContext, query: ReportQuery = {}): Promise<OperationReport[]> {
  if (ctx.dataSource === 'live') {
    const data = await httpGet<{ reports: OperationReport[]; total: number }>(ctx, '/api/v1/operation-reports', {
      report_type: query.report_type,
      store_id: query.store_id,
      limit: query.limit ?? 50,
    });
    return data.reports || [];
  }
  return delay(mockListReports(ctx.orgRef, query));
}

export async function generateReport(
  ctx: ApiContext,
  reportType: string,
  storeId: number | null,
  role: string | null,
  force = false,
): Promise<OperationReport> {
  if (ctx.dataSource === 'live') {
    return httpPost<OperationReport>(ctx, '/api/v1/operation-reports/generate', {
      report_type: reportType,
      store_id: storeId,
      force,
    });
  }
  return delay(mockGenerateReport(ctx.orgRef, reportType, storeId, role));
}

export async function getReport(ctx: ApiContext, reportId: number): Promise<OperationReport> {
  if (ctx.dataSource === 'live') {
    return httpGet<OperationReport>(ctx, `/api/v1/operation-reports/${reportId}`);
  }
  return delay(mockGetReport(ctx.orgRef, reportId));
}

export async function regenerateReport(ctx: ApiContext, reportId: number, role: string | null): Promise<OperationReport> {
  if (ctx.dataSource === 'live') {
    return httpPost<OperationReport>(ctx, `/api/v1/operation-reports/${reportId}/regenerate`);
  }
  return delay(mockRegenerateReport(ctx.orgRef, reportId, role));
}

/** 供页面读取任意错误码（403 -> 无权限等）。 */
export function errorStatus(err: unknown): number | null {
  if (err instanceof ApiError) return err.status;
  return null;
}

export type { AnyRec };
