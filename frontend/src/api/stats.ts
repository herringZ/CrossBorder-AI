import type {
  DataQualityReport,
  StatLowStock,
  StatOrderStats,
  StatProductStats,
  StatsOverview,
  StatSync,
} from '../types';
import { httpGet } from './client';
import type { ApiContext } from './client';
import {
  buildMockDataQuality,
  buildMockLowStockStats,
  buildMockOrderStats,
  buildMockOverview,
  buildMockProductStats,
  buildMockSyncStats,
} from '../data/workbenchMock';

/**
 * 业务统计 / 数据质量 API（P2.9-06 后端，P2.9-07 Web 观测）。
 *
 * Live 端点（前缀 `/api/v1/stats`，全部**只读**、租户隔离）：
 * - GET /overview               总览（商品/SKU/订单/低库存/同步 聚合）
 * - GET /products               商品统计（总数/在架/软删/按状态）
 * - GET /orders                 订单统计（总数/状态分布/金额按币种隔离）
 * - GET /inventory/low-stock    低库存统计（阈值店铺默认 + SKU 覆盖；未设/缺失不误判）
 * - GET /sync                   同步任务统计（按状态/失败数/最近成功/最近任务）
 * - GET /data-quality           数据质量体检（唯一键/孤儿/负库存/必填/软删观测）
 *
 * Mock 模式：从 `data/workbenchMock.ts` 的演示集确定性聚合（醒目 Mock 标识；生产禁用）。
 * Live 失败显式报错，绝不静默回退 Mock（与 config.ts / 全局约定一致）。
 *
 * 安全：令牌仅经统一客户端传输；本模块不写日志、不持久化任何凭证。
 */

const LATENCY = 200;

function delay<T>(value: T): Promise<T> {
  return new Promise((resolve) => setTimeout(() => resolve(JSON.parse(JSON.stringify(value)) as T), LATENCY));
}

export function getOverview(ctx: ApiContext, storeId?: number | null): Promise<StatsOverview> {
  if (ctx.dataSource === 'live') {
    return httpGet<StatsOverview>(ctx, '/api/v1/stats/overview', { store_id: storeId ?? undefined });
  }
  return delay(buildMockOverview(ctx.orgRef, storeId ?? null));
}

export function getProductStats(ctx: ApiContext, storeId?: number | null): Promise<StatProductStats> {
  if (ctx.dataSource === 'live') {
    return httpGet<StatProductStats>(ctx, '/api/v1/stats/products', { store_id: storeId ?? undefined });
  }
  return delay(buildMockProductStats(ctx.orgRef, storeId ?? null));
}

export function getOrderStats(ctx: ApiContext, storeId?: number | null): Promise<StatOrderStats> {
  if (ctx.dataSource === 'live') {
    return httpGet<StatOrderStats>(ctx, '/api/v1/stats/orders', { store_id: storeId ?? undefined });
  }
  return delay(buildMockOrderStats(ctx.orgRef, storeId ?? null));
}

export function getLowStockStats(ctx: ApiContext, storeId?: number | null): Promise<StatLowStock> {
  if (ctx.dataSource === 'live') {
    return httpGet<StatLowStock>(ctx, '/api/v1/stats/inventory/low-stock', { store_id: storeId ?? undefined });
  }
  return delay(buildMockLowStockStats(ctx.orgRef, storeId ?? null));
}

export function getSyncStats(ctx: ApiContext, storeId?: number | null, recentLimit = 10): Promise<StatSync> {
  if (ctx.dataSource === 'live') {
    return httpGet<StatSync>(ctx, '/api/v1/stats/sync', {
      store_id: storeId ?? undefined,
      recent_limit: recentLimit,
    });
  }
  return delay(buildMockSyncStats(ctx.orgRef, storeId ?? null));
}

export function getDataQuality(ctx: ApiContext, storeId?: number | null): Promise<DataQualityReport> {
  if (ctx.dataSource === 'live') {
    return httpGet<DataQualityReport>(ctx, '/api/v1/stats/data-quality', { store_id: storeId ?? undefined });
  }
  return delay(buildMockDataQuality(ctx.orgRef, storeId ?? null));
}
