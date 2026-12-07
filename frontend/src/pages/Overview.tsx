import { Alert, Card, Col, Row, Space, Statistic, Table, Tag, Typography } from 'antd';
import type { TableColumnsType } from 'antd';
import { CloudServerOutlined, ExperimentOutlined } from '@ant-design/icons';
import { Link } from 'react-router-dom';
import { useSession } from '../context/SessionContext';
import { useAsync } from '../hooks/useAsync';
import { listStores } from '../api/workbench';
import { listSyncJobs } from '../api/sync';
import { DataSourceTag, ErrorBlock, LoadingBlock } from '../components/PageState';
import { countsText } from '../utils/syncFormat';
import { fmtIso } from '../utils/format';
import type { SyncJob, SyncJobStatus, WorkbenchStore } from '../types';

const jobStatusColor: Record<SyncJobStatus, string> = {
  pending: 'default',
  running: 'processing',
  success: 'green',
  partial_success: 'orange',
  failed: 'red',
  cancelled: 'default',
};

export default function Overview() {
  const session = useSession();
  const { dataSource } = session;

  const stores = useAsync(() => listStores(session.api), [dataSource, session.orgEpoch, session.activeOrgRef]);
  const jobs = useAsync(() => listSyncJobs(session.api, { limit: 8 }), [dataSource, session.orgEpoch, session.activeOrgRef]);

  const storeList: WorkbenchStore[] = stores.data || [];
  const jobList: SyncJob[] = jobs.data?.items || [];
  const authorized = storeList.filter((s) => s.status === 'authorized').length;
  const failedJobs = jobList.filter((j) => j.status === 'failed').length;

  const storeColumns: TableColumnsType<WorkbenchStore> = [
    { title: '店铺', dataIndex: 'name', key: 'name', render: (text: string, row) => <Link to="/stores">{text} <Typography.Text type="secondary" style={{ fontSize: 12 }}>#{row.external_store_id}</Typography.Text></Link> },
    { title: '平台', dataIndex: 'platform', key: 'platform', width: 90 },
    { title: '站点', dataIndex: 'region', key: 'region', width: 90, render: (v: string | null | undefined) => v || '-' },
    { title: '授权状态', dataIndex: 'status', key: 'status', width: 120, render: (s: string) => <Tag color={s === 'authorized' ? 'green' : s === 'authorizing' ? 'processing' : 'red'}>{s}</Tag> },
  ];

  const jobColumns: TableColumnsType<SyncJob> = [
    { title: '#', dataIndex: 'id', key: 'id', width: 70 },
    { title: '店铺', dataIndex: 'store_id', key: 'store_id', width: 80 },
    { title: '资源', dataIndex: 'resource', key: 'resource', width: 100, render: (v: string) => <Tag>{v}</Tag> },
    { title: '状态', dataIndex: 'status', key: 'status', width: 110, render: (s: SyncJobStatus) => <Tag color={jobStatusColor[s]}>{s}</Tag> },
    { title: '成功/跳过/失败', key: 'counts', render: (_: unknown, j) => countsText(j) },
    { title: '结束', dataIndex: 'finished_at', key: 'finished_at', width: 170, render: (v: string | null) => fmtIso(v) },
  ];

  return (
    <div>
      <div className="page-header">
        <h2>运营总览</h2>
        <div className="sub">跨店铺经营概览 · 数据来源以顶部标识为准</div>
      </div>

      <Space style={{ marginBottom: 16 }} wrap>
        <DataSourceTag dataSource={dataSource} />
        {dataSource === 'mock' && (
          <Alert
            type="warning"
            showIcon
            icon={<ExperimentOutlined />}
            message="Mock 演示模式"
            description="当前为演示数据（生产默认禁用 Mock）。请通过真实登录（Live）连接后端。"
            style={{ padding: '2px 10px' }}
          />
        )}
        {dataSource === 'live' && (
          <Alert type="info" showIcon icon={<CloudServerOutlined />} message="Live 真实后端" style={{ padding: '2px 10px' }} />
        )}
      </Space>

      <Row gutter={[16, 16]}>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic title="店铺总数" value={storeList.length} suffix="家" />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              授权有效 {authorized} 家
            </Typography.Text>
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic title="最近同步任务" value={jobList.length} suffix="条" />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic title="同步失败" value={failedJobs} suffix="条" valueStyle={{ color: failedJobs ? '#cf1322' : undefined }} />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic title="当前组织" value={session.activeOrg?.name || '-'} valueStyle={{ fontSize: 18 }} />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              角色：{session.role || '-'}
            </Typography.Text>
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col xs={24} lg={12}>
          <Card size="small" title="店铺授权状态" extra={<Link to="/stores">店铺管理 →</Link>}>
            {stores.loading ? (
              <LoadingBlock tip="加载店铺…" />
            ) : stores.error ? (
              <ErrorBlock message={stores.error} onRetry={stores.reload} />
            ) : (
              <Table rowKey="id" size="small" columns={storeColumns} dataSource={storeList} pagination={false} locale={{ emptyText: '暂无店铺' }} />
            )}
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="最近同步任务" extra={<Link to="/sync-tasks">同步任务 →</Link>}>
            {jobs.loading ? (
              <LoadingBlock tip="加载同步任务…" />
            ) : jobs.error ? (
              <ErrorBlock message={jobs.error} onRetry={jobs.reload} />
            ) : (
              <Table rowKey="id" size="small" columns={jobColumns} dataSource={jobList} pagination={false} locale={{ emptyText: '暂无同步任务' }} />
            )}
          </Card>
        </Col>
      </Row>
    </div>
  );
}
