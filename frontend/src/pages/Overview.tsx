import { Alert, Card, Col, Row, Space, Statistic, Table, Tag, Typography } from 'antd';
import type { TableColumnsType } from 'antd';
import { CheckCircleOutlined, CloudServerOutlined, ExperimentOutlined, WarningOutlined } from '@ant-design/icons';
import { Link } from 'react-router-dom';
import { useSession } from '../context/SessionContext';
import { useAsync } from '../hooks/useAsync';
import { listStores } from '../api/workbench';
import { listSyncJobs } from '../api/sync';
import { getDataQuality, getOverview } from '../api/stats';
import { DataSourceTag, ErrorBlock, LoadingBlock } from '../components/PageState';
import { countsText } from '../utils/syncFormat';
import { fmtIso } from '../utils/format';
import type {
  CurrencyAmount,
  DataQualityCheck,
  LowStockSample,
  SyncJob,
  SyncJobStatus,
  WorkbenchStore,
} from '../types';

const jobStatusColor: Record<SyncJobStatus, string> = {
  pending: 'default',
  running: 'processing',
  success: 'green',
  partial_success: 'orange',
  failed: 'red',
  cancelled: 'default',
};

const dqStatusColor: Record<DataQualityCheck['status'], string> = {
  passed: 'green',
  warn: 'orange',
  failed: 'red',
};

/** 运营总览（P2.9-07）：关键指标来自真实统计 API（/api/v1/stats/*），Mock 仅演示。 */
export default function Overview() {
  const session = useSession();
  const { dataSource } = session;

  // 依赖 orgEpoch / activeOrgRef：切换组织后自动刷新（多租户隔离）。
  const stores = useAsync(() => listStores(session.api), [dataSource, session.orgEpoch, session.activeOrgRef]);
  const jobs = useAsync(() => listSyncJobs(session.api, { limit: 8 }), [dataSource, session.orgEpoch, session.activeOrgRef]);
  // 关键指标：统一走业务统计 API（真实聚合：商品/SKU/订单/低库存/同步）。
  const overview = useAsync(() => getOverview(session.api), [dataSource, session.orgEpoch, session.activeOrgRef]);
  const dq = useAsync(() => getDataQuality(session.api), [dataSource, session.orgEpoch, session.activeOrgRef]);

  const storeList: WorkbenchStore[] = stores.data || [];
  const jobList: SyncJob[] = jobs.data?.items || [];
  const authorized = storeList.filter((s) => s.status === 'authorized').length;

  const ov = overview.data;
  const productTotal = ov?.products.total;
  const productActive = ov?.products.active;
  const skuTotal = ov?.skus.total;
  const orderTotal = ov?.orders.total;
  const lowStock = ov?.inventory.low_stock_count;
  const lastSuccess = ov?.sync.last_success_at;
  const failureCount = ov?.sync.failure_count;
  const dqFailed = dq.data?.summary.failed;
  const dqWarnings = dq.data?.summary.warnings;

  const storeNameMap: Record<number, string> = {};
  for (const s of storeList) storeNameMap[s.id] = s.name;

  const storeColumns: TableColumnsType<WorkbenchStore> = [
    { title: '店铺', dataIndex: 'name', key: 'name', render: (text: string, row) => <Link to="/stores">{text} <Typography.Text type="secondary" style={{ fontSize: 12 }}>#{row.external_store_id}</Typography.Text></Link> },
    { title: '平台', dataIndex: 'platform', key: 'platform', width: 90 },
    { title: '站点', dataIndex: 'region', key: 'region', width: 90, render: (v: string | null | undefined) => v || '-' },
    { title: '授权状态', dataIndex: 'status', key: 'status', width: 120, render: (s: string) => <Tag color={s === 'authorized' ? 'green' : s === 'authorizing' ? 'processing' : 'red'}>{s}</Tag> },
  ];

  const jobColumns: TableColumnsType<SyncJob> = [
    { title: '#', dataIndex: 'id', key: 'id', width: 70 },
    { title: '店铺', dataIndex: 'store_id', key: 'store_id', width: 100, render: (v: number) => storeNameMap[v] || `#${v}` },
    { title: '资源', dataIndex: 'resource', key: 'resource', width: 100, render: (v: string) => <Tag>{v}</Tag> },
    { title: '状态', dataIndex: 'status', key: 'status', width: 110, render: (s: SyncJobStatus) => <Tag color={jobStatusColor[s]}>{s}</Tag> },
    { title: '成功/跳过/失败', key: 'counts', render: (_: unknown, j) => countsText(j) },
    { title: '结束', dataIndex: 'finished_at', key: 'finished_at', width: 170, render: (v: string | null) => fmtIso(v) },
  ];

  const currencyColumns: TableColumnsType<CurrencyAmount> = [
    { title: '币种', dataIndex: 'currency', key: 'currency', width: 100, render: (v: string | null) => v || '（未标注）' },
    { title: '订单数', dataIndex: 'order_count', key: 'order_count', width: 100 },
    { title: '金额合计', dataIndex: 'total_amount', key: 'total_amount', render: (v: number) => v.toLocaleString() },
  ];

  const lowStockColumns: TableColumnsType<LowStockSample> = [
    { title: '店铺', dataIndex: 'store_id', key: 'store_id', width: 120, render: (v: number) => storeNameMap[v] || `#${v}` },
    { title: '商品ID', dataIndex: 'item_id', key: 'item_id', width: 120, render: (v: number | null) => v ?? '-' },
    { title: 'Model', dataIndex: 'model_id', key: 'model_id', width: 100, render: (v: number | null) => v ?? '-' },
    { title: '可用', dataIndex: 'available', key: 'available', width: 80, render: (v: number | null) => <b style={{ color: '#cf1322' }}>{v ?? '-'}</b> },
    { title: '阈值', dataIndex: 'threshold', key: 'threshold', width: 80, render: (v: number | null) => (v ?? '-') },
  ];

  const dqColumns: TableColumnsType<DataQualityCheck> = [
    { title: '规则', dataIndex: 'rule', key: 'rule', width: 240 },
    { title: '状态', dataIndex: 'status', key: 'status', width: 100, render: (s: DataQualityCheck['status']) => <Tag color={dqStatusColor[s]}>{s}</Tag> },
    { title: '计数', dataIndex: 'count', key: 'count', width: 80 },
    { title: '说明', dataIndex: 'detail', key: 'detail' },
  ];

  return (
    <div>
      <div className="page-header">
        <h2>运营总览</h2>
        <div className="sub">跨店铺经营概览 · 指标来自业务统计 API（/api/v1/stats）；数据源以顶部标识为准</div>
      </div>

      <Space style={{ marginBottom: 16 }} wrap>
        <DataSourceTag dataSource={dataSource} />
        {dataSource === 'mock' && (
          <Alert
            type="warning"
            showIcon
            icon={<ExperimentOutlined />}
            message="Mock 演示模式"
            description="当前为演示数据（生产默认禁用 Mock）。请通过真实登录（Live）连接后端以获取真实统计。"
            style={{ padding: '2px 10px' }}
          />
        )}
        {dataSource === 'live' && (
          <Alert type="info" showIcon icon={<CloudServerOutlined />} message="Live 真实后端 · 指标来自 /api/v1/stats" style={{ padding: '2px 10px' }} />
        )}
      </Space>

      {overview.error && <ErrorBlock message={overview.error} onRetry={overview.reload} />}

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
            <Statistic title="商品总数" value={productTotal ?? '-'} suffix="件" />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              在架（未软删）{productActive ?? '-'} 件
            </Typography.Text>
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic title="SKU 总数" value={skuTotal ?? '-'} suffix="个" />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic title="订单总数" value={orderTotal ?? '-'} suffix="单" />
          </Card>
        </Col>

        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title="低库存（≤阈值）"
              value={lowStock ?? '-'}
              suffix="项"
              valueStyle={{ color: lowStock ? '#cf1322' : undefined }}
            />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              阈值：店铺默认 + SKU 覆盖（未设不误判）
            </Typography.Text>
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title="最近成功同步"
              value={lastSuccess ? fmtIso(lastSuccess) : '无记录'}
              valueStyle={{ fontSize: 16 }}
            />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              来自后端最近成功时间
            </Typography.Text>
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title="同步失败任务"
              value={failureCount ?? '-'}
              suffix="条"
              valueStyle={{ color: failureCount ? '#cf1322' : undefined }}
            />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              FAILED 状态计数
            </Typography.Text>
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title="数据质量异常"
              value={dqFailed ?? '-'}
              suffix="项"
              valueStyle={{ color: dqFailed ? '#cf1322' : '#3f8600' }}
              prefix={dqFailed ? <WarningOutlined /> : <CheckCircleOutlined />}
            />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              失败规则 {dqFailed ?? '-'} · 告警 {dqWarnings ?? '-'}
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
          <Card size="small" title="最近同步任务" extra={<Link to="/sync-tasks">同步中心 →</Link>}>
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

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col xs={24} lg={12}>
          <Card size="small" title="订单金额（按币种隔离）" extra={<Tag color="blue">不跨币种相加</Tag>}>
            {overview.loading ? (
              <LoadingBlock tip="加载订单统计…" />
            ) : (
              <Table
                rowKey={(r) => String(r.currency ?? 'none')}
                size="small"
                columns={currencyColumns}
                dataSource={ov?.orders.amount_by_currency || []}
                pagination={false}
                locale={{ emptyText: '暂无订单金额数据（需先同步订单）' }}
              />
            )}
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="低库存明细（阈值样本）" extra={<Link to="/inventory">库存管理 →</Link>}>
            {overview.loading ? (
              <LoadingBlock tip="加载低库存…" />
            ) : (
              <Table
                rowKey={(r) => `${r.store_id}-${r.item_id}-${r.model_id ?? 'default'}`}
                size="small"
                columns={lowStockColumns}
                dataSource={ov?.inventory.samples || []}
                pagination={false}
                locale={{ emptyText: '暂无低库存（或未配置阈值/库存）' }}
              />
            )}
          </Card>
        </Col>
      </Row>

      <Card
        size="small"
        title="数据质量体检"
        style={{ marginTop: 16 }}
        extra={dq.data ? <Tag color={dq.data.summary.healthy ? 'green' : 'red'}>{dq.data.summary.healthy ? 'healthy' : 'attention'}</Tag> : null}
      >
        {dq.loading ? (
          <LoadingBlock tip="加载数据质量…" />
        ) : dq.error ? (
          <ErrorBlock message={dq.error} onRetry={dq.reload} />
        ) : (
          <Table
            rowKey="rule"
            size="small"
            columns={dqColumns}
            dataSource={dq.data?.checks || []}
            pagination={false}
            locale={{ emptyText: '暂无数据质量结果' }}
          />
        )}
      </Card>
    </div>
  );
}
