import { Navigate, Route, Routes, useLocation } from 'react-router-dom';
import AppLayout from './layouts/AppLayout';
import Overview from './pages/Overview';
import Stores from './pages/Stores';
import PlatformCredentials from './pages/PlatformCredentials';
import Products from './pages/Products';
import Orders from './pages/Orders';
import Inventory from './pages/Inventory';
import SyncTasks from './pages/SyncTasks';
import DataFreshness from './pages/DataFreshness';
import Placeholder from './pages/Placeholder';
import Architecture from './pages/Architecture';
import Account from './pages/Account';
import Login from './pages/Login';
import Register from './pages/Register';
import AiHome from './pages/ai/AiHome';
import AiChat from './pages/ai/AiChat';
import AiAnalysis from './pages/ai/AiAnalysis';
import AiSuggestions from './pages/ai/AiSuggestions';
import AiReports from './pages/ai/AiReports';
import { useSession } from './context/SessionContext';

/** 鉴权守卫：未登录跳转登录页。 */
function RequireAuth({ children }: { children: JSX.Element }) {
  const { authenticated } = useSession();
  const location = useLocation();
  if (!authenticated) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }
  return children;
}

/**
 * 路由结构（P2.8-04）：
 * - /login、/register 为独立全屏页（无左侧导航）。
 * - 其余页面挂在 AppLayout 下（含菜单 / 顶栏），需真实登录。
 */
export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/register" element={<Register />} />

      <Route
        path="/"
        element={
          <RequireAuth>
            <AppLayout />
          </RequireAuth>
        }
      >
        <Route index element={<Navigate to="/overview" replace />} />
        <Route path="overview" element={<Overview />} />
        {/* P2.10-10 AI 运营工作台 */}
        <Route path="ai" element={<AiHome />} />
        <Route path="ai/chat" element={<AiChat />} />
        <Route path="ai/analysis" element={<AiAnalysis />} />
        <Route path="ai/suggestions" element={<AiSuggestions />} />
        <Route path="ai/reports" element={<AiReports />} />
        <Route path="stores" element={<Stores />} />
        <Route path="platform-credentials" element={<PlatformCredentials />} />
        <Route path="products" element={<Products />} />
        <Route path="orders" element={<Orders />} />
        <Route path="inventory" element={<Inventory />} />
        <Route path="sync-tasks" element={<SyncTasks />} />
        <Route path="data-freshness" element={<DataFreshness />} />
        <Route path="account" element={<Account />} />
        <Route
          path="agent-tasks"
          element={
            <Placeholder
              title="Agent 任务"
              description="可追踪、可重试的运营任务（后续阶段接入 MCP / Service 层，本页占位）"
            />
          }
        />
        <Route
          path="approvals"
          element={
            <Placeholder
              title="审批中心"
              description="敏感操作人工审批（后续阶段实现完整审批工作流，本页占位）"
            />
          }
        />
        <Route path="architecture" element={<Architecture />} />
        <Route path="settings" element={<Navigate to="/account" replace />} />
      </Route>

      <Route path="*" element={<Navigate to="/overview" replace />} />
    </Routes>
  );
}
