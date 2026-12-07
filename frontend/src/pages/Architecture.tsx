import { Card, Col, Row, Table, Tag, Tree, Typography } from 'antd';
import type { TableColumnsType } from 'antd';
import type { DataNode } from 'antd/es/tree';

/** 页面信息架构树（与左侧菜单一致，P2.8-04）。 */
const iaTree: DataNode[] = [
  {
    title: '运营总览 /overview',
    key: 'overview',
    children: [
      { title: '关键指标卡片（店铺/同步）', key: 'kpi' },
      { title: '店铺授权状态', key: 'stores' },
      { title: '最近同步任务', key: 'jobs' },
    ],
  },
  {
    title: '店铺管理 /stores',
    key: 'stores',
    children: [
      { title: '店铺列表', key: 'store-list' },
      { title: '授权接入（Shopee OAuth）', key: 'store-oauth' },
      { title: '凭证安全输入 / 测试连接', key: 'store-cred' },
      { title: '重授权 / 解绑 / 详情', key: 'store-detail' },
    ],
  },
  { title: '商品管理 /products', key: 'products' },
  { title: '订单管理 /orders', key: 'orders' },
  { title: '库存管理 /inventory', key: 'inventory' },
  { title: '数据工具', key: 'tools', children: [
    { title: '同步任务 /sync-tasks', key: 'sync' },
    { title: 'Agent 任务 /agent-tasks（占位）', key: 'agent-tasks' },
    { title: '审批中心 /approvals（占位）', key: 'approvals' },
  ] },
  {
    title: '系统',
    key: 'system',
    children: [
      { title: '账号与组织 /account', key: 'account' },
      { title: '产品信息架构 /architecture', key: 'architecture' },
    ],
  },
  {
    title: '独立页（无左侧菜单）',
    key: 'standalone',
    children: [
      { title: '登录 /login', key: 'login' },
      { title: '注册 /register', key: 'register' },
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
  { key: '1', path: '/overview', group: '主菜单', status: '已实现', note: '运营总览（Live/Mock 数据源标识）' },
  { key: '2', path: '/stores', group: '主菜单', status: '已实现', note: '店铺管理（列表/授权接入/凭证/测试/重授权/解绑）' },
  { key: '3', path: '/products', group: '主菜单', status: '已实现', note: '商品只读（本地同步镜像 + 最后同步）' },
  { key: '4', path: '/orders', group: '主菜单', status: '已实现', note: '订单只读（≤15 天，PII 脱敏）' },
  { key: '5', path: '/inventory', group: '主菜单', status: '已实现', note: '库存只读（可用/预留/最后同步）' },
  { key: '6', path: '/sync-tasks', group: '数据工具', status: '已实现', note: '同步配置/任务（进度/成功失败数/手动触发/重试/取消）' },
  { key: '7', path: '/agent-tasks', group: '数据工具', status: '占位', note: '依赖 MCP / Service 层' },
  { key: '8', path: '/approvals', group: '数据工具', status: '占位', note: 'PRD 明确不实现完整审批工作流 UI' },
  { key: '9', path: '/account', group: '系统', status: '已实现', note: '账号与组织（资料/组织/成员/设备/安全）' },
  { key: '10', path: '/architecture', group: '系统', status: '已实现', note: '本页：信息架构说明' },
  { key: '11', path: '/login', group: '独立页', status: '已实现', note: '真实登录（+开发演示入口）' },
  { key: '12', path: '/register', group: '独立页', status: '已实现', note: '邀请制注册' },
];

const columns: TableColumnsType<MenuRow> = [
  { title: '路由', dataIndex: 'path', key: 'path', width: 180 },
  { title: '分组', dataIndex: 'group', key: 'group', width: 100 },
  {
    title: '状态',
    dataIndex: 'status',
    key: 'status',
    width: 100,
    render: (s: MenuRow['status']) => <Tag color={s === '已实现' ? 'green' : 'default'}>{s}</Tag>,
  },
  { title: '说明', dataIndex: 'note', key: 'note' },
];

export default function Architecture() {
  return (
    <div>
      <div className="page-header">
        <h2>产品信息架构</h2>
        <div className="sub">Web 工作台页面信息架构与菜单结构说明（P2.8-04 Live 工作台）</div>
      </div>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={10}>
          <Card title="页面信息架构（IA）" size="small">
            <Tree treeData={iaTree} defaultExpandAll showLine />
          </Card>
        </Col>
        <Col xs={24} lg={14}>
          <Card title="菜单结构（路由一览）" size="small">
            <Table rowKey="key" size="small" columns={columns} dataSource={menuRows} pagination={false} />
          </Card>
        </Col>
      </Row>

      <Card title="设计与安全要点" size="small" style={{ marginTop: 16 }}>
        <Typography.Paragraph>
          <b>技术选型：</b>沿用可运行 React + TypeScript + Vite + Ant Design 5 工程，增量扩展真实 API 接线，不重建。
        </Typography.Paragraph>
        <Typography.Paragraph>
          <b>Mock/Live 严格隔离：</b>生产构建默认禁用 Mock（<Typography.Text code>import.meta.env.PROD</Typography.Text>）；
          Live 后端不可用显式报错，绝不静默回退 Mock。
        </Typography.Paragraph>
        <Typography.Paragraph style={{ marginBottom: 0 }}>
          <b>安全边界：</b>前端不持有 Shopee Token 明文，不直连业务数据库；凭证仅以密码框安全输入并提交后端加密保存，
          不写 LocalStorage、不记录日志；所有数据请求经后端 Service 层与多租户校验。
        </Typography.Paragraph>
      </Card>
    </div>
  );
}
