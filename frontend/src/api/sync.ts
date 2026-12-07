import type { SyncConfig, SyncJob, SyncJobType, SyncResource } from '../types';
import { ApiError, httpGet, httpPatch, httpPost } from './client';
import type { ApiContext } from './client';
import { mockSyncConfigsByOrg, mockSyncJobsByOrg } from '../data/workbenchMock';

/**
 * 同步配置 / 任务 API（P2.8-03）。
 *
 * Live 端点（前缀 `/api/v1/sync`）：
 * - 配置：GET/POST /configs；PATCH /configs/{id}；POST /configs/{id}/run|pause|resume
 * - 任务：POST/GET /jobs；GET /jobs/{id}；POST /jobs/{id}/run|cancel
 * 所有写/触发端点要求 owner/admin/operator；读取任一有效成员即可。
 * Mock 模式：本地内存模拟（仅演示 UI 交互与状态机；不伪造真实平台同步）。
 */

const nowIso = () => new Date().toISOString();

/* ------------------------------- 配置 ------------------------------- */

export function listSyncConfigs(ctx: ApiContext): Promise<{ items: SyncConfig[] }> {
  if (ctx.dataSource === 'live') {
    return httpGet<{ items: SyncConfig[] }>(ctx, '/api/v1/sync/configs');
  }
  const items = mockSyncConfigsByOrg[ctx.orgRef] || [];
  return Promise.resolve({ items: JSON.parse(JSON.stringify(items)) as SyncConfig[] });
}

export interface SyncConfigInput {
  store_id: number;
  resource: SyncResource;
  enabled: boolean;
  interval_minutes: number;
  scope?: Record<string, unknown>;
  job_type?: SyncJobType;
}

export function upsertSyncConfig(ctx: ApiContext, payload: SyncConfigInput): Promise<SyncConfig> {
  if (ctx.dataSource === 'live') {
    return httpPost<SyncConfig>(ctx, '/api/v1/sync/configs', payload);
  }
  const list = mockSyncConfigsByOrg[ctx.orgRef] || (mockSyncConfigsByOrg[ctx.orgRef] = []);
  const existing = list.find((c) => c.store_id === payload.store_id && c.resource === payload.resource);
  if (existing) {
    existing.enabled = payload.enabled;
    existing.interval_minutes = payload.interval_minutes;
    existing.scope = payload.scope || {};
    existing.job_type = payload.job_type || 'incremental';
    existing.sync_type = existing.job_type;
    return Promise.resolve(JSON.parse(JSON.stringify(existing)) as SyncConfig);
  }
  const cfg: SyncConfig = {
    id: Math.max(0, ...list.map((c) => c.id)) + 1,
    store_id: payload.store_id,
    resource: payload.resource,
    enabled: payload.enabled,
    interval_minutes: payload.interval_minutes,
    scope: payload.scope || {},
    job_type: payload.job_type || 'incremental',
    sync_type: payload.job_type || 'incremental',
    last_status: null,
    last_count: 0,
    next_run_at: payload.enabled ? nowIso() : null,
  };
  list.push(cfg);
  return Promise.resolve(JSON.parse(JSON.stringify(cfg)) as SyncConfig);
}

export function updateSyncConfig(
  ctx: ApiContext,
  configId: number,
  patch: { enabled?: boolean; interval_minutes?: number; scope?: Record<string, unknown> },
): Promise<SyncConfig> {
  if (ctx.dataSource === 'live') {
    return httpPatch<SyncConfig>(ctx, `/api/v1/sync/configs/${configId}`, patch);
  }
  const list = mockSyncConfigsByOrg[ctx.orgRef] || [];
  const cfg = list.find((c) => c.id === configId);
  if (!cfg) throw new ApiError(404, '同步配置不存在', 'not_found');
  if (patch.enabled !== undefined) {
    cfg.enabled = patch.enabled;
    cfg.next_run_at = patch.enabled ? nowIso() : null;
  }
  if (patch.interval_minutes !== undefined) cfg.interval_minutes = patch.interval_minutes;
  if (patch.scope !== undefined) cfg.scope = patch.scope;
  return Promise.resolve(JSON.parse(JSON.stringify(cfg)) as SyncConfig);
}

export function setSyncConfigEnabled(ctx: ApiContext, configId: number, enabled: boolean): Promise<SyncConfig> {
  if (ctx.dataSource === 'live') {
    return httpPost<SyncConfig>(ctx, `/api/v1/sync/configs/${configId}/${enabled ? 'resume' : 'pause'}`);
  }
  return updateSyncConfig(ctx, configId, { enabled });
}

export function runSyncConfig(ctx: ApiContext, configId: number): Promise<SyncJob> {
  if (ctx.dataSource === 'live') {
    return httpPost<SyncJob>(ctx, `/api/v1/sync/configs/${configId}/run`);
  }
  const cfgList = mockSyncConfigsByOrg[ctx.orgRef] || [];
  const cfg = cfgList.find((c) => c.id === configId);
  if (!cfg) throw new ApiError(404, '同步配置不存在', 'not_found');
  cfg.last_run_at = nowIso();
  cfg.last_status = 'success';
  cfg.last_count = 12;
  cfg.next_run_at = nowIso();
  const job = mockCreateJob(ctx, cfg.store_id, cfg.resource);
  job.status = 'success';
  job.started_at = nowIso();
  job.finished_at = nowIso();
  job.stats = { resource: cfg.resource, fetched: 12, created: 2, updated: 10, skipped: 0, pages: 1, truncated: false, errors: [], duration_ms: 520 };
  return Promise.resolve(job);
}

/* ------------------------------- 任务 ------------------------------- */

function mockCreateJob(ctx: ApiContext, storeId: number, resource: SyncResource): SyncJob {
  const list = mockSyncJobsByOrg[ctx.orgRef] || (mockSyncJobsByOrg[ctx.orgRef] = []);
  const job: SyncJob = {
    id: Math.max(40, ...list.map((j) => j.id)) + 1,
    store_id: storeId,
    resource,
    job_type: 'incremental',
    sync_type: 'incremental',
    status: 'pending',
    attempts: 0,
    started_at: null,
    finished_at: null,
    error: null,
    stats: null,
  };
  list.unshift(job);
  return job;
}

export function listSyncJobs(
  ctx: ApiContext,
  opts: { store_id?: number; limit?: number } = {},
): Promise<{ items: SyncJob[] }> {
  if (ctx.dataSource === 'live') {
    return httpGet<{ items: SyncJob[] }>(ctx, '/api/v1/sync/jobs', {
      store_id: opts.store_id,
      limit: opts.limit,
    });
  }
  let items = (mockSyncJobsByOrg[ctx.orgRef] || []).slice();
  if (opts.store_id !== undefined) items = items.filter((j) => j.store_id === opts.store_id);
  if (opts.limit) items = items.slice(0, opts.limit);
  return Promise.resolve({ items: JSON.parse(JSON.stringify(items)) as SyncJob[] });
}

export function getSyncJob(ctx: ApiContext, jobId: number): Promise<SyncJob> {
  if (ctx.dataSource === 'live') {
    return httpGet<SyncJob>(ctx, `/api/v1/sync/jobs/${jobId}`);
  }
  const found = (mockSyncJobsByOrg[ctx.orgRef] || []).find((j) => j.id === jobId);
  if (!found) throw new ApiError(404, '同步任务不存在', 'not_found');
  return Promise.resolve(JSON.parse(JSON.stringify(found)) as SyncJob);
}

export interface SyncJobsCreateInput {
  store_id: number;
  resources: SyncResource[];
  job_type?: SyncJobType;
  scope?: Record<string, unknown>;
  run_immediately?: boolean;
}

export function createSyncJobs(ctx: ApiContext, payload: SyncJobsCreateInput): Promise<{ items: SyncJob[] }> {
  if (ctx.dataSource === 'live') {
    return httpPost<{ items: SyncJob[] }>(ctx, '/api/v1/sync/jobs', payload);
  }
  const created = payload.resources.map((r) => mockCreateJob(ctx, payload.store_id, r));
  if (payload.run_immediately) {
    for (const job of created) {
      job.status = 'success';
      job.started_at = nowIso();
      job.finished_at = nowIso();
      job.stats = { resource: job.resource, fetched: 8, created: 1, updated: 7, skipped: 0, pages: 1, truncated: false, errors: [], duration_ms: 300 };
    }
  }
  return Promise.resolve({ items: JSON.parse(JSON.stringify(created)) as SyncJob[] });
}

function findMockJob(ctx: ApiContext, jobId: number): SyncJob {
  const found = (mockSyncJobsByOrg[ctx.orgRef] || []).find((j) => j.id === jobId);
  if (!found) throw new ApiError(404, '同步任务不存在', 'not_found');
  return found;
}

export function runSyncJob(ctx: ApiContext, jobId: number): Promise<SyncJob> {
  if (ctx.dataSource === 'live') {
    return httpPost<SyncJob>(ctx, `/api/v1/sync/jobs/${jobId}/run`);
  }
  const job = findMockJob(ctx, jobId);
  job.status = 'success';
  job.attempts = (job.attempts || 0) + 1;
  job.started_at = nowIso();
  job.finished_at = nowIso();
  job.error = null;
  job.stats = { resource: job.resource, fetched: 8, created: 1, updated: 7, skipped: 0, pages: 1, truncated: false, errors: [], duration_ms: 300 };
  return Promise.resolve(JSON.parse(JSON.stringify(job)) as SyncJob);
}

export function cancelSyncJob(ctx: ApiContext, jobId: number): Promise<SyncJob> {
  if (ctx.dataSource === 'live') {
    return httpPost<SyncJob>(ctx, `/api/v1/sync/jobs/${jobId}/cancel`);
  }
  const job = findMockJob(ctx, jobId);
  job.status = 'cancelled';
  job.finished_at = nowIso();
  return Promise.resolve(JSON.parse(JSON.stringify(job)) as SyncJob);
}
