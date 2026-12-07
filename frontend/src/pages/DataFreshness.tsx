import { Alert, Button, Card, Col, Row, Space, Statistic, Table, Tag, Typography } from 'antd';
import type { TableColumnsType } from 'antd';
import { ClockCircleOutlined, ReloadOutlined, SyncOutlined, WarningOutlined } from '@ant-design/icons';
import { useSession } from '../context/SessionContext';
import { useAsync } from '../hooks/useAsync';
import { listStores } from '../api/workbench';
import { listSyncConfigs, listSyncJobs } from '../api/sync';
import { getDataQuality, getSyncStats } from '../api/stats';
import { DataSourceTag, ErrorBlock, LoadingBlock, PageHeader } from '../components/PageState';
import { fmtIso } from '../utils/format';
import type { DataQualityCheck, SyncJob, WorkbenchStore } from '../types';

/**
 * 数据新鲜度（P2.9-07）。
 *
 * 口径与「不冒充」约束：
 * - 所有时间戳均**来自后端**（jobs.finished_at / stats.sync.last_success_at / store.last_sync_at）。
 * - 无后端成功记录时显示「未知」，**绝不用浏览器本地时间冒充**「刚刚同步」。
 * - 本地时钟仅用于计算「相对时差」以判定过期（阈值 = 该店已启用同步配置最大间隔 × 2，缺省 48h），
 *   并在页面明确标注该判定依据。
 */

type FreshStatus = 'fresh' | 'stale' | 'running' | 'unknown';

const freshMeta: Record<FreshStatus, { color: string; text: string }> = {
  fresh: { color: 'green', text: '新鲜' },
  stale: { color: 'red', text: '已过期' },
  running: { color: 'processing', text: '同步中' },
  unknown: { color: 'default', text: '未知（无成功记录）' },
};

const jobStatusColor: Record<string, string> = {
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

const DEFAULT_INTERVAL_MIN = 1440; // 缺省：一天

/** 相对时差（秒）。仅用于「过期」判定；无有效后端时间戳时返回 null。 */
function ageSeconds(iso?: string | null): number | null {
  if (!iso) return null;
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return null;
  return Math.max(0, Math.floor((Date.now() - t) / 1000));
}

interface StoreFreshness {
  store: WorkbenchStore;
  lastSuccessAt: string | null;
  latestJob: SyncJob | null;
  lastSyncAt: string | null;
  status: FreshStatus;
  ageSec: number | null;
  thresholdSec: number;
}

export default function DataFreshness() {
  const session = useSession();
  const { dataSource } = session;

  const stores = useAsync(() => listStores(session.api), [dataSource, session.orgEpoch, session.activeOrgRef]);
  const jobs = useAsync(() => listSyncJobs(session.api, { limit: 50 }), [dataSource, session.orgEpoch, session.activeOrgRef]);
  const configs = useAsync(() => listSyncConfigs(session.api), [dataSource, session.orgEpoch, session.activeOrgRef]);
  const syncStat = useAsync(() => getSyncStats(session.api), [dataSource, session.orgEpoch, session.activeOrgRef]);
  const dq = useAsync(() => getDataQuality(session.api), [dataSource, session.orgEpoch, session.activeOrgRef]);

  const storeList: WorkbenchStore[] = stores.data || [];
  const jobList: SyncJob[] = jobs.data?.items || [];

  // 每店已启用同步配置的最大间隔（分钟），用于过期阈值（×2 容错）。
  const intervalByStore: Record<number, number> = {};
  for (const c of configs.data?.items || []) {
    if (!c.enabled) continue;
    intervalByStore[c.store_id] = Math.max(intervalByStore[c.store_id] || 0, c.interval_minutes || 0);
  }

  const storeFreshness: StoreFreshness[] = storeList.map((store) => {
    const storeJobs = jobList.filter((j) => j.store_id === store.id); // 已按 id 倒序
    const runningJob = storeJobs.find((j) => j.status === 'running' || j.status === 'pending') || null;
    const latestSuccess = storeJobs.find((j) => j.status === 'success' || j.status === 'partial_success') || null;
    const latestJob = storeJobs[0] || null;
    const lastSuccessAt = latestSuccess?.finished_at || null;
    const thresholdSec = Math.max(intervalByStore[store.id] || DEFAULT_INTERVAL_MIN, 1) * 60 * 2;
    const age = ageSeconds(lastSuccessAt);
    let status: FreshStatus;
    if (runningJob) status = 'running';
    else if (!lastSuccessAt || age === null) status = 'unknown';
    else status = age > thresholdSec ? 'stale' : 'fresh';
    return {
      store,
      lastSuccessAt,
      latestJob,
      lastSyncAt: store.last_sync_at || null,
      status,
      ageSec: age,
      thresholdSec,
    };
  });

  const runningCount = storeFreshness.filter((r) => r.status === 'running').length;
  const staleCount = storeFreshness.filter((r) => r.status === 'stale').length;
  const failedJobs = jobList.filter((j) => j.status === 'failed').length;

  const columns: TableColumnsType<StoreFreshness> = [
    { title: '店铺', key: 'store', render: (_: unknown, r) => `${r.store.name} (#${r.store.external_store_id})` },
    {
      title: '最近成功同步',
      key: 'lastSuccessAt',
      width: 190,
      render: (_: unknown, r) => (r.lastSuccessAt ? fmtIso(r.lastSuccessAt) : <Tag>未知</Tag>),
    },
    {
      title: '最近任务状态',
      key: 'latestJob',
      width: 130,
      render: (_: unknown, r) =>
        r.latestJob ? <Tag color={jobStatusColor[r.latestJob.status] || 'default'}>{r.latestJob.status}</Tag> : <Tag>无任务</Tag>,
    },
    {
      title: '数据源最后同步(last_sync_at)',
      key: 'lastSyncAt',
      width: 200,
      render: (_: unknown, r) => (r.lastSyncAt ? fmtIso(r.lastSyncAt) : '-'),
    },
    {
      title: '新鲜度',
      key: 'status',
      width: 160,
      render: (_: unknown, r) => (
        <Space size={4}>
          <Tag color={freshMeta[r.status].color}>{freshMeta[r.status].text}</Tag>
          {r.status === 'stale' && r.ageSec !== null && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {Math.round(r.ageSec / 3600)}h 前
            </Typography.Text>
          )}
        </Space>
      ),
    },
    {
      title: '过期阈值（配置间隔×2）',
      key: 'threshold',
      width: 180,
      render: (_: unknown, r) => `${(r.thresholdSec / 3600).toFixed(1)}h`,
    },
  ];

  const dqColumns: TableColumnsType<DataQualityCheck> = [
    { title: '规则', dataIndex: 'rule', key: 'rule', width: 240 },
    { title: '状态', dataIndex: 'status', key: 'status', width: 100, render: (s: DataQualityCheck['status']) => <Tag color={dqStatusColor[s]}>{s}</Tag> },
    { title: '计数', dataIndex: 'count', key: 'count', width: 80 },
    { title: '说明', dataIndex: 'detail', key: 'detail' },
  ];

  const refreshAll = () => {
    stores.reload();
    jobs.reload();
    configs.reload();
    syncStat.reload();
    dq.reload();
  };

  return (
    <div>
      <PageHeader
        title="数据新鲜度"
        sub="最近成功 / 失败 / 过期 / 同步中 · 时间戳全部来自后端，不以本地时间冒充"
        extra={
          <Space>
            <DataSourceTag dataSource={dataSource} />
            <Button icon={<ReloadOutlined />} onClick={refreshAll}>
              刷新
            </Button>
          </Space>
        }
      />

      <Alert
        type="info"
        showIcon
        icon={<ClockCircleOutlined />}
        style={{ marginBottom: 16 }}
        message="新鲜度口径"
        description="最近成功时间来自后端同步任务完成时间 / 统计 API；无成功记录显示「未知」，绝不以浏览器本地时间冒充。过期判定 = 最近成功时间距现在超过该店启用配置最大间隔×2（缺省 48h），浏览器时钟仅用于计算相对时差。"
      />

      {syncStat.error && <ErrorBlock message={syncStat.error} onRetry={syncStat.reload} />}

      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title="最近成功同步"
              value={syncStat.data?.last_success_at ? fmtIso(syncStat.data.last_success_at) : '无记录'}
              valueStyle={{ fontSize: 16 }}
            />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>后端 /stats/sync.last_success_at</Typography.Text>
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title="失败任务"
              value={syncStat.data?.failure_count ?? failedJobs}
              suffix="条"
              valueStyle={{ color: (syncStat.data?.failure_count ?? failedJobs) ? '#cf1322' : undefined }}
            />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>FAILED 状态计数</Typography.Text>
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic title="同步中" value={runningCount} suffix="家" prefix={<SyncOutlined />} />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>running / pending 任务</Typography.Text>
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title="过期店铺"
              value={staleCount}
              suffix="家"
              valueStyle={{ color: staleCount ? '#cf1322' : '#3f8600' }}
              prefix={staleCount ? <WarningOutlined /> : undefined}
            />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>超过阈值未成功同步</Typography.Text>
          </Card>
        </Col>
      </Row>

      <Card size="small" title="各店铺同步新鲜度">
        {stores.loading || jobs.loading || configs.loading ? (
          <LoadingBlock tip="加载新鲜度…" />
        ) : stores.error ? (
          <ErrorBlock message={stores.error} onRetry={stores.reload} />
        ) : jobs.error ? (
          <ErrorBlock message={jobs.error} onRetry={jobs.reload} />
        ) : (
          <Table
            rowKey={(r) => r.store.id}
            size="small"
            columns={columns}
            dataSource={storeFreshness}
            pagination={false}
            locale={{ emptyText: '暂无店铺' }}
          />
        )}
      </Card>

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
