import { Alert, Card, Col, List, Progress, Row, Space, Statistic, Table, Tag, Typography } from 'antd';
import type { TableColumnsType } from 'antd';
import {
  AlertOutlined,
  CheckCircleOutlined,
  ClockCircleOutlined,
  CloseCircleOutlined,
  SyncOutlined,
} from '@ant-design/icons';
import { mockAgentTasks, mockApprovals, mockStores } from '../data/mock';
import type { AgentTaskRow, ApprovalRow, AuthStatus, StoreRow } from '../types';

const authStatusMeta: Record<AuthStatus, { color: string; text: string }> = {
  active: { color: 'green', text: '授权有效' },
  expiring: { color: 'orange', text: '即将过期' },
  expired: { color: 'red', text: '已失效' },
};

const taskStatusMeta: Record<
  AgentTaskRow['status'],
  { color: string; text: string; icon: JSX.Element }
> = {
  running: { color: 'processing', text: '运行中', icon: <SyncOutlined spin /> },
  waiting_approval: { color: 'warning', text: '待审批', icon: <ClockCircleOutlined /> },
  done: { color: 'success', text: '已完成', icon: <CheckCircleOutlined /> },
  failed: { color: 'error', text: '失败', icon: <CloseCircleOutlined /> },
};

const riskMeta: Record<ApprovalRow['risk'], { color: string; text: string }> = {
  low: { color: 'green', text: '低风险' },
  medium: { color: 'orange', text: '中风险' },
  high: { color: 'red', text: '高风险' },
};

const storeColumns: TableColumnsType<StoreRow> = [
  { title: '店铺', dataIndex: 'name', key: 'name' },
  { title: '平台', dataIndex: 'platform', key: 'platform', width: 90 },
  { title: '站点', dataIndex: 'region', key: 'region', width: 120 },
  {
    title: '授权状态',
    dataIndex: 'authStatus',
    key: 'authStatus',
    width: 110,
    render: (s: AuthStatus) => <Tag color={authStatusMeta[s].color}>{authStatusMeta[s].text}</Tag>,
  },
  { title: '最近同步', dataIndex: 'lastSyncAt', key: 'lastSyncAt', width: 160 },
  { title: '商品数', dataIndex: 'productCount', key: 'productCount', width: 90 },
];

const taskColumns: TableColumnsType<AgentTaskRow> = [
  { title: '任务', dataIndex: 'title', key: 'title' },
  { title: '类型', dataIndex: 'type', key: 'type', width: 100 },
  {
    title: '状态',
    dataIndex: 'status',
    key: 'status',
    width: 110,
    render: (s: AgentTaskRow['status']) => (
      <Tag icon={taskStatusMeta[s].icon} color={taskStatusMeta[s].color}>
        {taskStatusMeta[s].text}
      </Tag>
    ),
  },
  { title: '更新时间', dataIndex: 'updatedAt', key: 'updatedAt', width: 160 },
];

export default function Overview() {
  const activeStores = mockStores.filter((s) => s.authStatus === 'active').length;
  const totalOrdersToday = mockStores.reduce((sum, s) => sum + s.orderCountToday, 0);
  const runningTasks = mockAgentTasks.filter((t) => t.status === 'running').length;

  return (
    <div>
      <div className="page-header">
        <h2>运营总览</h2>
        <div className="sub">跨店铺经营概览 · 数据为阶段 0 原型示例（Mock），非真实业务数据</div>
      </div>

      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="原型说明"
        description="本页用于展示 Web SaaS 信息架构与关键页面形态。所有数值、店铺、任务均为示例数据，尚未接入后端与 Shopee Open Platform。"
      />

      <Row gutter={[16, 16]}>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic title="店铺总数" value={mockStores.length} suffix="家" />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              授权有效 {activeStores} 家
            </Typography.Text>
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic title="今日订单（示例）" value={totalOrdersToday} suffix="单" />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title="待处理审批"
              value={mockApprovals.length}
              suffix="项"
              valueStyle={{ color: '#faad14' }}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title="运行中 Agent 任务"
              value={runningTasks}
              suffix="个"
              valueStyle={{ color: '#1677ff' }}
            />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col xs={24} lg={14}>
          <Card title="店铺同步状态" size="small">
            <Table
              rowKey="key"
              size="small"
              columns={storeColumns}
              dataSource={mockStores}
              pagination={false}
            />
          </Card>
        </Col>
        <Col xs={24} lg={10}>
          <Card title="店铺数据健康度（示例）" size="small">
            <Space direction="vertical" style={{ width: '100%' }} size="middle">
              {mockStores.map((s) => {
                const percent =
                  s.authStatus === 'active' ? 100 : s.authStatus === 'expiring' ? 72 : 20;
                return (
                  <div key={s.key}>
                    <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                      <span>{s.name}</span>
                      <span style={{ color: '#8c8c8c' }}>{percent}%</span>
                    </div>
                    <Progress
                      percent={percent}
                      size="small"
                      status={
                        s.authStatus === 'expired'
                          ? 'exception'
                          : s.authStatus === 'expiring'
                            ? 'active'
                            : 'success'
                      }
                      showInfo={false}
                    />
                  </div>
                );
              })}
            </Space>
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col xs={24} lg={14}>
          <Card title="最近 Agent 任务" size="small">
            <Table
              rowKey="key"
              size="small"
              columns={taskColumns}
              dataSource={mockAgentTasks}
              pagination={false}
            />
          </Card>
        </Col>
        <Col xs={24} lg={10}>
          <Card title="待审批事项（敏感操作）" size="small">
            <List
              dataSource={mockApprovals}
              renderItem={(item: ApprovalRow) => (
                <List.Item>
                  <List.Item.Meta
                    avatar={<AlertOutlined style={{ color: '#faad14' }} />}
                    title={
                      <Space>
                        <span>{item.action}</span>
                        <Tag color={riskMeta[item.risk].color}>{riskMeta[item.risk].text}</Tag>
                      </Space>
                    }
                    description={`${item.target} · ${item.requestedBy} · ${item.createdAt}`}
                  />
                </List.Item>
              )}
            />
          </Card>
        </Col>
      </Row>
    </div>
  );
}
