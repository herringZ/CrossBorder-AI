import type { SyncJob } from '../types';

/** 同步任务进度文本（页/条） */
export function progressText(job: SyncJob): string {
  const st = job.stats || {};
  const pages = st.progress?.pages ?? st.pages ?? 0;
  const fetched = st.progress?.fetched ?? st.fetched ?? 0;
  return `页 ${pages} · 条 ${fetched}`;
}

/** 同步任务计数字段（新增/更新/跳过/失败），供「新增·更新·失败」分列展示。 */
export interface JobCounts {
  created: number;
  updated: number;
  skipped: number;
  failed: number;
}

export function jobCounts(job: SyncJob): JobCounts {
  const st = job.stats || {};
  return {
    created: st.created || 0,
    updated: st.updated || 0,
    skipped: st.skipped || 0,
    failed: (st.errors || []).length,
  };
}

/** 同步任务成功/跳过/失败计数文本（兼容旧表格）。 */
export function countsText(job: SyncJob): string {
  const c = jobCounts(job);
  const ok = c.created + c.updated;
  return `成功 ${ok} · 跳过 ${c.skipped} · 失败 ${c.failed}`;
}
