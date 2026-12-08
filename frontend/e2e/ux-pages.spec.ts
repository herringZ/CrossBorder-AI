import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';

/**
 * P2.12-04 Web UX 验收 · 核心页面状态 E2E（Mock 演示模式）。
 *
 * 覆盖复用页面：运营总览 / 商品管理 / 订单管理 / 库存管理 / 同步中心。
 * 说明：
 * - 认证令牌仅内存持有，刷新即失效，全程通过 SPA 内点击菜单导航（不整页 reload）。
 * - Mock 演示模式下数据来自前端确定性演示集（非真实业务数据），生产构建默认禁用 Mock；
 *   本用例断言每个页面都醒目展示「Mock 演示（生产禁用）」数据源标识（Mock 明标，不冒充实测）。
 * - 状态覆盖：Success/有数据（表格行 > 0）、Mock 明标、Empty（商品页用不存在的关键词搜索得到空态）；
 *   Loading/Error/Stale 见 docs/P2.12_WEB_UX_ACCEPTANCE.md（代码级覆盖 + AI 工作台用例的 STALE/FAILED 断言）。
 */

async function demoLogin(page: Page) {
  await page.goto('/login');
  await page.getByRole('button', { name: /演示模式浏览/ }).click();
  await expect(page).toHaveURL(/\/overview/);
}

async function gotoMenu(page: Page, label: string) {
  await page.getByRole('menuitem', { name: label }).click();
}

/** 数据源 Mock 明标：全局顶栏 + 页头各一处，取第一处断言可见。 */
function expectMockLabel(page: Page) {
  return expect(page.getByText('Mock 演示（生产禁用）').first()).toBeVisible();
}

test('Web UX 核心页面状态（运营总览 / 商品 / 订单 / 库存 / 同步中心 · Mock 演示）', async ({ page }) => {
  await demoLogin(page);

  // ---- 运营总览 ----
  await gotoMenu(page, '运营总览');
  await expect(page).toHaveURL(/\/overview$/);
  await expect(page.getByRole('heading', { name: '运营总览' })).toBeVisible();
  await expectMockLabel(page);
  await expect(page.getByText('商品总数')).toBeVisible();
  await expect(page.getByText('数据质量体检')).toBeVisible();

  // ---- 商品管理（有数据 + 空态）----
  await gotoMenu(page, '商品管理');
  await expect(page).toHaveURL(/\/products$/);
  await expect(page.getByRole('heading', { name: '商品管理' })).toBeVisible();
  await expectMockLabel(page);
  await expect(page.getByText('商品统计（来自 /api/v1/stats/products）')).toBeVisible();
  // Success/有数据：列表表格存在数据行（确定性 Mock：店铺含商品）。
  await expect(page.locator('.ant-table-tbody tr').first()).toBeVisible();
  // Empty：用不存在的关键词搜索 -> 空态（EmptyBlock 文案）。
  // 注：AntD 对「两汉字且无图标」按钮会自动插入空格（可访问名为「搜 索」），故用输入框回车触发搜索更稳健。
  const searchInput = page.getByPlaceholder('按名称或商品ID搜索');
  await searchInput.fill('ZZZZ不存在的商品ZZZZ');
  await searchInput.press('Enter');
  await expect(page.getByText('暂无商品（可切换店铺、调整筛选，或先执行同步）')).toBeVisible();

  // ---- 订单管理 ----
  await gotoMenu(page, '订单管理');
  await expect(page).toHaveURL(/\/orders$/);
  await expect(page.getByRole('heading', { name: '订单管理' })).toBeVisible();
  await expectMockLabel(page);
  await expect(page.getByText('订单统计（来自 /api/v1/stats/orders · 金额按币种隔离）')).toBeVisible();
  await expect(page.locator('.ant-table-tbody tr').first()).toBeVisible();

  // ---- 库存管理 ----
  await gotoMenu(page, '库存管理');
  await expect(page).toHaveURL(/\/inventory$/);
  await expect(page.getByRole('heading', { name: '库存管理' })).toBeVisible();
  await expectMockLabel(page);
  await expect(page.getByText('低库存（阈值：店铺默认 + SKU 覆盖；未设/缺失不误判）')).toBeVisible();
  await expect(page.locator('.ant-table-tbody tr').first()).toBeVisible();

  // ---- 同步中心 ----
  await gotoMenu(page, '同步中心');
  await expect(page).toHaveURL(/\/sync-tasks$/);
  await expect(page.getByRole('heading', { name: '同步中心' })).toBeVisible();
  await expectMockLabel(page);
  await expect(page.getByText('新增 / 更新同步配置')).toBeVisible();
  await expect(page.getByRole('tab', { name: /同步配置/ })).toBeVisible();
  await expect(page.getByRole('tab', { name: /同步记录/ })).toBeVisible();
});
