import { Card, Col, Row, Table, Tag, Tree, Typography } from 'antd';
import type { TableColumnsType } from 'antd';
import type { DataNode } from 'antd/es/tree';

/** 页面信息架构树（与左侧菜单一致）。 */
const iaTree: DataNode[] = [
  {
    title: '运营总览 /overview',
    key: 'overview',
    children: [
      { title: '关键指标卡片', key: 'kpi' },
      { title: '店铺同步状态', key: 'sync' },
      { title: '最近 Agent 任务', key: 'tasks' },
      { title: '待审批事项', key: 'approvals' },
    ],
  },
  {
    title: '店铺管理 /stores',
    key: 'stores',
    children: [
      { title: '店铺列表', key: 'store-list' },
      { title: '新增 / 重新授权（OAuth）', key: 'store-oauth' },
      { title: '店铺详情抽屉', key: 'store-detail' },
    ],
  },
  { title: '商品管理 /products（占位）', key: 'products' },
  { title: '订单管理 /orders（占位）', key: 'orders' },
  { title: 'Agent 任务 /agent-tasks（占位）', key: 'agent-tasks' },
  { title: '审批中心 /approvals（占位）', key: 'approvals' },
  {
    title: '系统',
    key: 'system',
    children: [
      { title: '产品信息架构 /architecture', key: 'architecture' },
      { title: '系统设置 /settings（占位）', key: 'settings' },
    ],
  },
  {
    title: '独立页（无左侧菜单）',
    key: 'standalone',
    children: [
      { title: '登录 /login', key: 'login' },
      { title: '激活 /activate', key: 'activate' },
    ],
  },
];

interface MenuRow {
  key: string;
  path: string;
  group: string;
  status: '已实现' | '占位';
  note: string;
}

const menuRows: MenuRow[] = [
  { key: '1', path: '/overview', group: '主菜单', status: '已实现', note: '运营总览（含 KPI/同步/任务/审批概览）' },
  { key: '2', path: '/stores', group: '主菜单', status: '已实现', note: '店铺管理（列表/授权/详情）' },
  { key: '3', path: '/products', group: '主菜单', status: '占位', note: '依赖 T004 商品 API' },
  { key: '4', path: '/orders', group: '主菜单', status: '占位', note: '依赖 T004 订单 API' },
  { key: '5', path: '/agent-tasks', group: '主菜单', status: '占位', note: '依赖 MCP / Service 层' },
  { key: '6', path: '/approvals', group: '主菜单', status: '占位', note: 'PRD 明确不实现完整审批工作流 UI' },
  { key: '7', path: '/architecture', group: '系统', status: '已实现', note: '本页：信息架构说明' },
  { key: '8', path: '/settings', group: '系统', status: '占位', note: '组织/成员/凭据设置' },
  { key: '9', path: '/login', group: '独立页', status: '已实现', note: '登录原型' },
  { key: '10', path: '/activate', group: '独立页', status: '已实现', note: '激活原型' },
];

const columns: TableColumnsType<MenuRow> = [
  { title: '路由', dataIndex: 'path', key: 'path', width: 180 },
  { title: '分组', dataIndex: 'group', key: 'group', width: 100 },
  {
    title: '状态',
    dataIndex: 'status',
    key: 'status',
    width: 100,
    render: (s: MenuRow['status']) => (
      <Tag color={s === '已实现' ? 'green' : 'default'}>{s}</Tag>
    ),
  },
  { title: '说明', dataIndex: 'note', key: 'note' },
];

export default function Architecture() {
  return (
    <div>
      <div className="page-header">
        <h2>产品信息架构</h2>
        <div className="sub">Web SaaS 页面信息架构与菜单结构说明（阶段 0 · T007 交付物）</div>
      </div>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={10}>
          <Card title="页面信息架构（IA）" size="small">
            <Tree treeData={iaTree} defaultExpandAll showLine />
          </Card>
        </Col>
        <Col xs={24} lg={14}>
          <Card title="菜单结构（路由一览）" size="small">
            <Table
              rowKey="key"
              size="small"
              columns={columns}
              dataSource={menuRows}
              pagination={false}
            />
          </Card>
        </Col>
      </Row>

      <Card title="设计取舍" size="small" style={{ marginTop: 16 }}>
        <Typography.Paragraph>
          <b>技术选型：</b>采用「可运行 React + TypeScript + Vite 脚手架 + Ant Design 5」，
          而非纯静态设计稿。理由：可真实执行 <Typography.Text code>npm run build</Typography.Text> 验证工程可编译，
          复用成熟组件（Table / Card / Steps / Drawer 等）避免过度设计，并为后续接入真实 API 打好骨架。
        </Typography.Paragraph>
        <Typography.Paragraph>
          <b>布局约定：</b>主框架为「左侧可折叠菜单 + 顶部面包屑/通知/用户区 + 内容卡片区」，
          登录与激活为独立全屏页（无左侧菜单）。
        </Typography.Paragraph>
        <Typography.Paragraph style={{ marginBottom: 0 }}>
          <b>边界：</b>前端不持有 Shopee Token、不直连业务数据库；所有数据请求都应经后端 Service 层与多租户校验
          （本阶段仅界面原型，未接入真实后端）。
        </Typography.Paragraph>
      </Card>
    </div>
  );
}
