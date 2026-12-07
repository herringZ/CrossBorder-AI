/// <reference types="vite/client" />

/**
 * Vite 环境变量类型（P2.8-04）。
 *
 * - `VITE_API_BASE`：Live 后端 API 基地址。空字符串表示同源（开发期由 vite proxy 转发到本地后端）。
 * - `VITE_ALLOW_MOCK`：仅开发/预览可用。设为 "true" 时允许 Mock 演示；生产构建默认**禁止** Mock。
 */
interface ImportMetaEnv {
  readonly VITE_API_BASE?: string;
  readonly VITE_ALLOW_MOCK?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
