# CrossBorder AI — Web SaaS 原型（frontend/）

> 阶段 0 · 任务 **T007**（Frontend Agent 交付）
> 规则来源：[`docs/PROJECT_BRIEF.md`](../docs/PROJECT_BRIEF.md) / [`docs/PRD.md`](../docs/PRD.md)。

面向跨境电商卖家的 AI 运营工作台的 **Web 前端**。阶段 0 交付「信息架构 + 关键页面原型 + 可运行工程骨架」；P2.7/P2.8 增量扩展为**真实 API 工作台**（身份 / 店铺 / 凭证 / 商品 / 订单 / 库存 / 同步）。当前工作台支持 **Live（真实后端）** 与开发环境 **Mock 演示**，生产构建默认禁用 Mock。详见 [`docs/P2.8_WEB.md`](../docs/P2.8_WEB.md)。

---

## 一、技术选型与取舍

| 方案 | 取舍 |
|---|---|
| ✅ **可运行 React + TS + Vite 脚手架 + Ant Design 5**（本次采用） | 能真实执行 `npm i && npm run build` 验证工程可编译；复用成熟组件，避免过度设计；为后续接入真实 API 打骨架 |
| ⬜ 纯静态高保真设计稿 | 无法验证工程可编译，后续仍需重搭工程 |

- React 18 + TypeScript 5 + Vite 5
- UI：**Ant Design 5**（Table / Card / Statistic / Steps / Drawer / Form / Tabs / Tree 等）
- 路由：react-router-dom 6
- 图标：@ant-design/icons
- 未引入状态管理库（阶段 0 无跨页共享状态需求，保持轻量）

---

## 二、页面信息架构（IA）

```
CrossBorder AI（Web SaaS）
├─ 运营总览 /overview           ✅ 已实现
│   ├─ 关键指标卡片（店铺数/今日订单/待审批/运行中任务）
│   ├─ 店铺同步状态
│   ├─ 店铺数据健康度
│   ├─ 最近 Agent 任务
│   └─ 待审批事项
├─ 店铺管理 /stores             ✅ 已实现
│   ├─ 店铺列表（授权状态 / Token 到期 / 最近同步）
│   ├─ 新增 / 重新授权（Shopee OAuth 流程 Steps）
│   └─ 店铺详情抽屉
├─ 商品管理 /products           ○ 占位（依赖 T004 商品 API）
├─ 订单管理 /orders             ○ 占位（依赖 T004 订单 API）
├─ Agent 任务 /agent-tasks      ○ 占位（依赖 MCP / Service 层）
├─ 审批中心 /approvals          ○ 占位（PRD 明确不实现完整审批工作流 UI）
├─ 系统
│   ├─ 产品信息架构 /architecture ✅ 已实现（IA 树 + 菜单结构表 + 设计取舍）
│   └─ 系统设置 /settings        ○ 占位（组织/成员/凭据）
└─ 独立页（无左侧菜单）
    ├─ 登录 /login               ✅ 已实现
    └─ 激活 /activate            ✅ 已实现
```

> 说明：`○ 占位` 页面用于呈现完整信息架构，内容为占位提示，不是已实现功能。

## 三、菜单结构

主框架为「左侧可折叠菜单 + 顶部面包屑/通知/用户区 + 内容卡片区」；登录/激活为全屏独立页。菜单项与路由一一对应：

| 路由 | 菜单分组 | 状态 | 说明 |
|---|---|---|---|
| `/overview` | 主菜单 | 已实现 | 运营总览 |
| `/stores` | 主菜单 | 已实现 | 店铺管理 |
| `/products` | 主菜单 | 占位 | 商品管理 |
| `/orders` | 主菜单 | 占位 | 订单管理 |
| `/agent-tasks` | 主菜单 | 占位 | Agent 任务 |
| `/approvals` | 主菜单 | 占位 | 审批中心 |
| `/architecture` | 系统 | 已实现 | 产品信息架构 |
| `/settings` | 系统 | 占位 | 系统设置 |
| `/login` | 独立页 | 已实现 | 登录原型 |
| `/activate` | 独立页 | 已实现 | 激活原型 |

---

## 四、目录结构

```
frontend/
├─ index.html
├─ package.json
├─ tsconfig.json
├─ vite.config.ts
├─ .gitignore
└─ src/
   ├─ main.tsx              # 入口：ConfigProvider(zhCN,主题) + Router
   ├─ App.tsx               # 路由表
   ├─ theme.ts              # AntD 主题 token
   ├─ styles.css            # 全局与登录/激活背景样式
   ├─ types.ts              # 视图模型类型
   ├─ data/mock.ts          # Mock 示例数据（明确标注非真实数据）
   ├─ layouts/AppLayout.tsx # 左侧菜单 + 顶栏 + 内容区
   └─ pages/
      ├─ Overview.tsx       # 运营总览
      ├─ Stores.tsx         # 店铺管理
      ├─ Architecture.tsx   # 产品信息架构
      ├─ Placeholder.tsx    # 占位页
      ├─ Login.tsx          # 登录
      └─ Activate.tsx       # 激活
```

---

## 五、运行与构建

```bash
cd frontend
npm install
npm run dev      # 本地开发 http://localhost:5173
npm run build    # 类型检查 + 生产构建，产物在 dist/
npm run preview  # 预览 dist 产物
```

---

## 六、边界与约束（与工程约束一致）

- **不持有 Shopee Token**：前端不展示、不落库 Token 明文；「重新授权」仅跳转 OAuth，Token 由后端加密保存。
- **不直连业务数据库**：所有数据应经后端 Service 层与多租户服务端校验（本阶段未接入后端）。
- **敏感操作需审批**：审批中心在信息架构中预留；本阶段仅做机制原型，不做完整审批工作流。
- **禁止编造测试结果**：下方「构建实测」为真实执行输出；页面内业务数字均为 Mock 示例。

---

## 七、构建实测（真实执行，2026-12-03）

环境：Node v24.15.0 / npm 11.12.1（无 pnpm，使用 npm）。

- `npm install`：成功，`added 137 packages`。
- `npm run build`（=`tsc --noEmit && vite build`）：**退出码 0**，`3042 modules transformed`，构建成功。
  - 产物：`dist/index.html`、`dist/assets/index-*.js`（27.5 kB）、`react-*.js`（162 kB）、`antd-*.js`（1019 kB，已拆分 vendor chunk）、`index-*.css`。
- `npm run preview`（端口 4173）：HTTP **200**，返回页面包含 `<div id="root">` 与标题 `CrossBorder AI`。

> 已验证「工程可编译 + 构建产物可被静态服务正常返回」；尚未接入真实后端/API，故不含接口联调测试。

---

## 八、未实现 / 后续

- 占位页（Agent 任务/审批）待后续阶段接入真实功能。
- 未接入真实鉴权（登录/激活为交互演示）。
- 未做响应式深度适配与国际化（仅 zhCN）。

---

## 九、P2.7-004 Web 业务工作台（增量扩展）

在既有工程上**增量扩展**了 Web 业务工作台，未重建项目、未新增依赖。详见 [`docs/P2.7_WEB_WORKBENCH.md`](../docs/P2.7_WEB_WORKBENCH.md)。

新增/扩展页面：

- 登录 `/login`（Mock 演示）、邀请制注册 `/register`。
- 账号与组织 `/account`：个人资料 · 多组织列表与切换 · 成员角色 · 数据接入（Mock/Demo 后端）。
- 店铺管理 `/stores`：列表 / 新增（平台·类型 Local|CB·ShopID·站点）/ **凭证安全输入** / 测试连接 / 授权状态 / 更新 / 解绑 / 详情。
- 商品 `/products`、订单 `/orders`（≤15 天、PII 脱敏）、库存 `/inventory`：**只读**列表 / 搜索 / 筛选 / 分页 / 详情。

设计与安全要点：

- 统一 Loading / Empty / Error / 无权限（403）状态；顶栏常驻**组织切换**与**数据源/Mock 标识**。
- **Mock 数据显式标识**（`Mock 数据（演示）`）；数据源集中在 `src/data/workbenchMock.ts`。
- **禁止明文 Secret 入 LocalStorage / 日志**：令牌仅存内存；凭证仅 `Input.Password` 用于测试连接，不保存、不发送、不落日志。
- 组织切换后各数据页按 `activeOrgRef/orgEpoch` 自动刷新，体现多租户隔离与角色权限差异。

真实鉴权、邀请码核销、成员管理写、店铺真实 OAuth、真实 Shopee 数据等属 **NOT VERIFIED**（见工作台文档 §10）。

---

## 十、P2.8-04 Live 工作台（真实 API 接线）

在既有工程上**增量**接入真实后端（不重建）。详见 [`docs/P2.8_WEB.md`](../docs/P2.8_WEB.md)。

- **真实身份**：登录 / 邀请制注册 / 组织切换 / 成员与角色 / 设备轮换撤销 / 改密 / 登出（无假登录态）。
- **店铺与凭证**：列表 / OAuth 授权接入 / 凭证安全输入（`Input.Password`）/ 测试连接 / 重授权 / 解绑。
- **商品 / 订单 / 库存**：只读，来自本地同步镜像（含「最后同步」、订单 PII 脱敏、≤15 天时间窗）。
- **同步任务**：配置启停 / 频率 / 范围 / 手动只读触发 / 重试 / 取消 / 进度与成功失败数。
- **Mock/Live 严格隔离**：生产构建默认禁 Mock（`src/config.ts`）；Live 后端不可用显式报错、不回退 Mock。
- **安全**：令牌仅内存（不写 LocalStorage/日志）；凭证只写不可回读、不入库前端。

验证：`npm run typecheck`、`npm run build` 均通过（详见文档 §9）。真实后端 E2E / 真实 Shopee 联调 = NOT VERIFIED。

---

## 十一、P2.9-07 Web 工作台升级（真实 API + 同步中心 + 数据新鲜度）

在既有工程上**增量升级（不重建、不新增依赖）**，接入 P2.9-06 真实统计/数据质量 API（`/api/v1/stats/*`）。详见 [`docs/P2.9_WEB_WORKBENCH.md`](../docs/P2.9_WEB_WORKBENCH.md)。

- **运营总览** `/overview`：KPI（店铺/商品/SKU/订单/低库存/最近成功同步/同步失败/数据质量异常）来自 `/api/v1/stats/overview`；新增「订单金额（按币种隔离）」「低库存明细（阈值样本）」「数据质量体检」。
- **商品 / 订单 / 库存**：各页新增统计条（`/stats/products`、`/stats/orders` 金额按币种隔离、`/stats/inventory/low-stock`）；库存页新增阈值列与低库存标记（未设/缺失不误判）。
- **同步中心** `/sync-tasks`：新增/更新/跳过/失败分列 + 任务级对账（守恒校验）、`job_ref`、心跳、错误码；保留暂停/恢复、手动只读触发、重试、进度、错误。
- **数据新鲜度** `/data-freshness`（新增）：最近成功/失败/同步中/过期店铺；时间戳全部来自后端，**不以本地时间冒充**；另含数据质量体检。
- **Mock/Live 严格隔离**：生产默认禁 Mock；Live 失败显式报错、不回退 Mock。
- **L5 收口**：令牌仅内存（不写 LocalStorage/日志），登录页明示「刷新需重新登录」，作为安全权衡收敛 UX。

验证：`tsc --noEmit` 退出码 0；`vite build` 退出码 0（3059 modules transformed）。真实后端 E2E / 真实 Shopee 联调 = NOT VERIFIED（本机无部署后端）。
