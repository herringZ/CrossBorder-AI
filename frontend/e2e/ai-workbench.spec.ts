import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';

/**
 * P2.10-10 Web AI 运营工作台 · E2E（Mock 演示模式）。
 *
 * 覆盖：AI 首页 KPI、AI 对话（工具调用摘要 / 结果 / AI 不可用降级）、运营建议（列表 + 详情抽屉）、
 *      日报周报（历史 + STALE 过期）、分析详情（指标）。
 * 说明：认证令牌仅内存持有，页面刷新即失效，因此全程通过 SPA 内点击导航（不整页 reload）。
 */

async function demoLogin(page: Page) {
  await page.goto('/login');
  await page.getByRole('button', { name: /演示模式浏览/ }).click();
  await expect(page).toHaveURL(/\/overview/);
}

async function gotoMenu(page: Page, label: string) {
  await page.getByRole('menuitem', { name: label }).click();
}

test('AI 工作台核心流程（首页 / 对话 / 建议 / 报告 / 分析）', async ({ page }) => {
  await demoLogin(page);

  // ---- AI 首页 ----
  await gotoMenu(page, 'AI 首页');
  await expect(page).toHaveURL(/\/ai$/);
  await expect(page.getByRole('heading', { name: 'AI 运营工作台' })).toBeVisible();
  await expect(page.getByText('商品总数')).toBeVisible();
  await expect(page.getByText('AI 发现（来自最近报告规则结论）')).toBeVisible();
  await expect(page.getByText('Mock 演示（生产禁用）').first()).toBeVisible();

  // ---- AI 对话 ----
  await gotoMenu(page, 'AI 对话');
  await expect(page.getByRole('heading', { name: 'AI 对话' })).toBeVisible();
  await page.getByText('订单分析', { exact: true }).click();
  await page.getByRole('button', { name: /发送/ }).click();
  await expect(page.getByText('意图：order').first()).toBeVisible();
  await expect(page.getByText('最近一次结果')).toBeVisible();
  await expect(page.getByText('结果数据（data，来自后端只读工具）')).toBeVisible();

  // AI 不可用（降级）演示：含意图关键词 + 「不可用」触发后端确定性摘要兜底。
  // 修复 P2.12 断言漂移（保留断言，不删除）：上一轮发送尚未结束时，AntD Button(loading={sending})
  // 会吞掉 onClick，第二次「发送」会被静默丢弃 → 消息根本没发出、降级提示不出现（历史失败根因）。
  // 先等发送按钮退出 loading（即上一轮 send 的 setLastResult→getAgentSession→listAgentExecutions→reload
  // 全链路完成），再填入并发送，确保第二次发送真正触发。
  const sendButton = page.getByRole('button', { name: /发送/ });
  await expect(sendButton).not.toHaveClass(/ant-btn-loading/, { timeout: 20_000 });
  await page.getByPlaceholder(/用自然语言提问/).fill('商品 不可用');
  await sendButton.click();
  await expect(page.getByText('AI 不可用（已降级）')).toBeVisible();

  // ---- 运营建议 ----
  await gotoMenu(page, '运营建议');
  await expect(page.getByRole('heading', { name: '运营建议 / 待办' })).toBeVisible();
  await expect(page.getByText('低库存 SKU 优先补货')).toBeVisible();
  await page.getByRole('button', { name: '详情' }).first().click();
  await expect(page.getByText('运营建议详情')).toBeVisible();
  await page.keyboard.press('Escape');

  // ---- 日报 / 周报 ----
  await gotoMenu(page, '日报 / 周报');
  await expect(page.getByRole('heading', { name: '日报 / 周报' })).toBeVisible();
  await expect(page.getByText('报告历史')).toBeVisible();
  await expect(page.getByText('STALE·过期').first()).toBeVisible();
  await expect(page.getByText('FAILED·失败').first()).toBeVisible();

  // ---- 分析详情（首页快捷入口）----
  await gotoMenu(page, 'AI 首页');
  await page.getByRole('button', { name: '商品分析' }).click();
  await expect(page).toHaveURL(/\/ai\/analysis\?type=product/);
  await expect(page.getByRole('heading', { name: '商品 AI 分析' })).toBeVisible();
  await expect(page.getByText('关键指标（后端 stats API）')).toBeVisible();
  await expect(page.getByText('规则结论（可追溯）')).toBeVisible();
});
