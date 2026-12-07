import { Navigate, Route, Routes } from 'react-router-dom';
import AppLayout from './layouts/AppLayout';
import Overview from './pages/Overview';
import Stores from './pages/Stores';
import DataExplorer from './pages/DataExplorer';
import SyncTasks from './pages/SyncTasks';
import Placeholder from './pages/Placeholder';
import Architecture from './pages/Architecture';
import Login from './pages/Login';
import Activate from './pages/Activate';

/**
 * 路由结构：
 * - /login、/activate 为独立全屏页（无左侧导航）
 * - 其余页面挂在 AppLayout 下（含菜单 / 顶栏）
 */
export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/activate" element={<Activate />} />

      <Route path="/" element={<AppLayout />}>
        <Route index element={<Navigate to="/overview" replace />} />
        <Route path="overview" element={<Overview />} />
        <Route path="stores" element={<Stores />} />
        <Route path="data-explorer" element={<DataExplorer />} />
        <Route path="sync-tasks" element={<SyncTasks />} />
        <Route
          path="products"
          element={
            <Placeholder
              title="商品管理"
              description="商品列表 / 详情 / 批量编辑（阶段 0 仅占位，依赖 T004 商品 API 与 T006 模型）"
            />
          }
        />
        <Route
          path="orders"
          element={
            <Placeholder
              title="订单管理"
              description="订单列表 / 详情 / 异常汇总（阶段 0 仅占位，依赖 T004 订单 API）"
            />
          }
        />
        <Route
          path="agent-tasks"
          element={
            <Placeholder
              title="Agent 任务"
              description="可追踪、可重试的运营任务（阶段 0 仅占位，依赖 MCP / Service 层）"
            />
          }
        />
        <Route
          path="approvals"
          element={
            <Placeholder
              title="审批中心"
              description="敏感操作人工审批（阶段 0 仅做机制原型，PRD 明确不实现完整审批工作流 UI）"
            />
          }
        />
        <Route path="architecture" element={<Architecture />} />
        <Route
          path="settings"
          element={
            <Placeholder
              title="系统设置"
              description="组织 / 成员 / 平台凭据（Token 只在服务端加密保存，前端不展示明文）"
            />
          }
        />
      </Route>

      <Route path="*" element={<Navigate to="/overview" replace />} />
    </Routes>
  );
}
