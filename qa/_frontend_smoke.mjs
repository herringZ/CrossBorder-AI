// P2.9 TASK-11 · 前端 Mock 聚合运行时冒烟（真实运行 workbenchMock.ts 的聚合函数）。
// 用法：node qa/_frontend_smoke.mjs <bundled-workbenchMock.mjs>
// 断言：订单金额按币种隔离（绝不跨币种求和）、商品/同步/低库存/数据质量聚合一致性、多组织隔离。
import { pathToFileURL } from 'node:url';

const modPath = process.argv[2];
const m = await import(pathToFileURL(modPath).href);

let failures = 0;
const assert = (cond, msg) => {
  if (!cond) {
    console.error('FAIL: ' + msg);
    failures += 1;
  }
};
const approx = (a, b) => Math.abs(a - b) < 1e-6;

const ids = m.mockStoreIdsForOrg('starlight');

// --- 商品统计一致性 ---
const ps = m.buildMockProductStats('starlight');
let expProd = 0;
for (const id of ids) expProd += (m.mockProductsByStore[id] || []).length;
assert(ps.total > 0, 'product total > 0');
assert(ps.total === expProd, `product total ${ps.total} == sum ${expProd}`);

// --- 订单统计：金额按币种隔离（绝不跨币种求和）---
const os = m.buildMockOrderStats('starlight');
const curMap = new Map();
for (const id of ids) {
  for (const o of (m.mockOrdersByStore[id] || [])) {
    const c = o.currency ?? null;
    const e = curMap.get(c) || { n: 0, s: 0 };
    e.n += 1;
    e.s += (o.total_amount || 0);
    curMap.set(c, e);
  }
}
assert(os.total === [...curMap.values()].reduce((a, e) => a + e.n, 0), 'order total == sum per-currency counts');
assert(os.amount_by_currency.length === curMap.size, `currency groups ${os.amount_by_currency.length} == distinct ${curMap.size} (no cross-currency merge)`);
for (const row of os.amount_by_currency) {
  const e = curMap.get(row.currency);
  assert(Boolean(e), `currency ${row.currency} present`);
  if (e) {
    assert(row.order_count === e.n, `order_count per currency ${row.currency}`);
    assert(approx(row.total_amount, Math.round(e.s * 100) / 100), `total_amount per currency ${row.currency}`);
  }
}
// 若存在多币种，必须分别成组（隔离而非合并）
assert(curMap.size >= 1, 'at least one currency group');

// --- 低库存统计 ---
const ls = m.buildMockLowStockStats('starlight');
assert(ls.low_stock_count >= 0, 'low_stock_count >= 0');
assert(ls.evaluated_count >= ls.low_stock_count, 'evaluated >= low');
assert(ls.no_available_count >= 0, 'no_available_count >= 0');

// --- 同步统计一致性 ---
const ss = m.buildMockSyncStats('starlight');
assert(ss.total_jobs === (m.mockSyncJobsByOrg['starlight'] || []).length, 'sync total_jobs matches dataset');
let byStatusSum = 0;
for (const k of Object.keys(ss.by_status || {})) byStatusSum += ss.by_status[k];
assert(byStatusSum === ss.total_jobs, 'by_status sums to total_jobs');

// --- 数据质量体检：固定 8 规则 ---
const dq = m.buildMockDataQuality('starlight');
assert(dq.checks.length === 8, 'data quality has 8 rules');
assert(dq.summary.total === 8, 'summary.total == 8');
assert(dq.summary.passed + dq.summary.warnings + dq.summary.failed === 8, 'summary buckets sum to 8');

// --- 多组织隔离：不同 org 店铺集合不同 ---
const a = JSON.stringify(m.mockStoreIdsForOrg('starlight'));
const b = JSON.stringify(m.mockStoreIdsForOrg('global-trade'));
assert(a !== b, 'different orgs have different store sets');

if (failures > 0) {
  console.error(`SMOKE FAILED: ${failures} assertion(s)`);
  process.exit(1);
}
console.log('FRONTEND_MOCK_SMOKE_OK');
