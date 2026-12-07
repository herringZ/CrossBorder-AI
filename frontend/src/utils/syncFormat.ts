import type { SyncJob } from '../types';

/** 同步任务进度文本（页/条） */
export function progressText(job: SyncJob): string {
  const st = job.stats || {};
  const pages = st.progress?.pages ?? st.pages ?? 0;
  const fetched = st.progress?.fetched ?? st.fetched ?? 0;
  return `页 ${pages} · 条 ${fetched}`;
}

/** 同步任务成功/跳过/失败计数文本 */
export function countsText(job: SyncJob): string {
  const st = job.stats || {};
  const ok = (st.created || 0) + (st.updated || 0);
  const skipped = st.skipped || 0;
  const errors = (st.errors || []).length;
  return `成功 ${ok} · 跳过 ${skipped} · 失败 ${errors}`;
}
