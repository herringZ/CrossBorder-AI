/**
 * 运行期配置（P2.8-04 Web Live 工作台）。
 *
 * Mock / Live 严格隔离（fail-closed）：
 * - **生产构建（`import.meta.env.PROD === true`）默认禁用 Mock**，数据源强制为 Live。
 * - 仅当显式设置 `VITE_ALLOW_MOCK=true` 时才允许 Mock（用于本地开发/演示）。
 * - Live 模式后端不可用时，页面**显式报错**，绝不静默回退 Mock。
 *
 * 这些开关在构建期被内联（tree-shaking 友好），不会在运行时被篡改。
 */

/** 生产构建？ */
export const IS_PROD = Boolean(import.meta.env.PROD);

/**
 * 是否允许 Mock 数据源。
 * - 生产：默认 false（除非 VITE_ALLOW_MOCK=true 显式开启）。
 * - 非生产：默认 true（便于无后端时演示），也可用 VITE_ALLOW_MOCK=false 关闭。
 */
export const MOCK_ALLOWED: boolean =
  import.meta.env.VITE_ALLOW_MOCK === 'true' ? true : !IS_PROD;

/** Live 后端 API 基地址（空字符串=同源，由 vite proxy 转发）。 */
export const API_BASE: string = (import.meta.env.VITE_API_BASE || '').replace(/\/$/, '');

/** 默认数据源：生产 → live；非生产且允许 Mock → mock。 */
export const DEFAULT_DATA_SOURCE: 'mock' | 'live' = MOCK_ALLOWED ? 'mock' : 'live';

/** 版本标识（页面角标展示）。 */
export const APP_VERSION = 'P2.10-10';
