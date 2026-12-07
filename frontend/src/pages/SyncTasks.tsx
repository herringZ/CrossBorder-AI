import { useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Drawer,
  Form,
  Input,
  InputNumber,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
  message,
} from 'antd';
import type { TableColumnsType } from 'antd';
import { PlayCircleOutlined, ReloadOutlined, SyncOutlined } from '@ant-design/icons';
import { useSession } from '../context/SessionContext';
import { useAsync } from '../hooks/useAsync';
import { listStores } from '../api/workbench';
import {
  cancelSyncJob,
  listSyncConfigs,
  listSyncJobs,
  runSyncConfig,
  runSyncJob,
  setSyncConfigEnabled,
  upsertSyncConfig,
} from '../api/sync';
import { DataSourceTag, ErrorBlock, LoadingBlock, PageHeader } from '../components/PageState';
import { fmtDuration, fmtIso } from '../utils/format';
import { countsText, jobCounts, progressText } from '../utils/syncFormat';
import type { SyncConfig, SyncJob, SyncJobStatus, SyncJobType, SyncResource } from '../types';

const RESOURCE_OPTIONS: Array<{ value: SyncResource; label: string }> = [
  { value: 'products', label: '商品 products' },
  { value: 'orders', label: '订单 orders' },
  { value: 'inventory', label: '库存 inventory' },
];

const JOBTYPE_OPTIONS: Array<{ value: SyncJobType; label: string }> = [
  { value: 'incremental', label: '增量 incremental' },
  { value: 'full', label: '全量 full' },
];

const jobStatusMeta: Record<SyncJobStatus, { color: string; text: string }> = {
  pending: { color: 'default', text: '待执行' },
  running: { color: 'processing', text: '执行中' },
  success: { color: 'green', text: '成功' },
  partial_success: { color: 'orange', text: '部分成功' },
  failed: { color: 'red', text: '失败' },
  cancelled: { color: 'default', text: '已取消' },
};

function jobStatusTag(s: SyncJobStatus) {
  const m = jobStatusMeta[s] || { color: 'default', text: s };
  return <Tag color={m.color}>{m.text}</Tag>;
}

export default function SyncTasks() {
  const session = useSession();
  const { dataSource, role } = session;
  const canTrigger = role === 'owner' || role === 'admin' || role === 'operator';

  const stores = useAsync(() => listStores(session.api), [dataSource, session.orgEpoch, session.activeOrgRef]);
  const storeNameMap: Record<number, string> = {};
  for (const s of stores.data || []) storeNameMap[s.id] = s.name;

  const configs = useAsync(() => listSyncConfigs(session.api), [dataSource, session.orgEpoch, session.activeOrgRef]);
  const jobs = useAsync(() => listSyncJobs(session.api, { limit: 50 }), [dataSource, session.orgEpoch, session.activeOrgRef]);

  const [form] = Form.useForm<{
    store_id: number;
    resource: SyncResource;
    interval_minutes: number;
    job_type: SyncJobType;
    scope: string;
    enabled: boolean;
  }>();
  const [creating, setCreating] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);

  const refreshAll = () => {
    configs.reload();
    jobs.reload();
  };

  const onCreateConfig = async (values: {
    store_id: number;
    resource: SyncResource;
    interval_minutes: number;
    job_type: SyncJobType;
    scope: string;
    enabled: boolean;
  }) => {
    let scope: Record<string, unknown>;
    try {
      scope = values.scope ? JSON.parse(values.scope) : {};
    } catch {
      message.error('抓取范围（scope）不是合法 JSON');
      return;
    }
    setCreating(true);
    try {
      await upsertSyncConfig(session.api, {
        store_id: values.store_id,
        resource: values.resource,
        interval_minutes: values.interval_minutes,
        job_type: values.job_type,
        scope,
        enabled: values.enabled,
      });
      message.success('同步配置已保存');
      form.resetFields();
      configs.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '保存配置失败');
    } finally {
      setCreating(false);
    }
  };

  const onToggle = async (cfg: SyncConfig, enabled: boolean) => {
    try {
      await setSyncConfigEnabled(session.api, cfg.id, enabled);
      message.success(enabled ? '已启用' : '已暂停');
      configs.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '更新失败');
    }
  };

  const onRunConfig = async (cfg: SyncConfig) => {
    setBusyId(cfg.id);
    try {
      const job = await runSyncConfig(session.api, cfg.id);
      message.success(`已触发执行：${jobStatusMeta[job.status]?.text || job.status}`);
      refreshAll();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '触发执行失败');
    } finally {
      setBusyId(null);
    }
  };

  const onRunJob = async (job: SyncJob) => {
    setBusyId(job.id);
    try {
      const res = await runSyncJob(session.api, job.id);
      message.success(`执行完成：${jobStatusMeta[res.status]?.text || res.status}`);
      refreshAll();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '执行失败');
    } finally {
      setBusyId(null);
    }
  };

  const onCancelJob = async (job: SyncJob) => {
    setBusyId(job.id);
    try {
      await cancelSyncJob(session.api, job.id);
      message.success('任务已取消');
      refreshAll();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '取消失败');
    } finally {
      setBusyId(null);
    }
  };

  /* ----------------------------- 任务详情 ----------------------------- */
  const [detail, setDetail] = useState<SyncJob | null>(null);

  const configColumns: TableColumnsType<SyncConfig> = [
    { title: '店铺', dataIndex: 'store_id', key: 'store_id', width: 90, render: (v: number) => storeNameMap[v] || `#${v}` },
    { title: '资源', dataIndex: 'resource', key: 'resource', width: 110, render: (v: string) => <Tag color="geekblue">{v}</Tag> },
    {
      title: '启用',
      dataIndex: 'enabled',
      key: 'enabled',
      width: 90,
      render: (v: boolean, cfg) => <Switch checked={v} disabled={!canTrigger} onChange={(e) => onToggle(cfg, e)} />,
    },
    { title: '间隔(分)', dataIndex: 'interval_minutes', key: 'interval_minutes', width: 90 },
    { title: '类型', dataIndex: 'job_type', key: 'job_type', width: 110, render: (v: string | undefined) => v || 'incremental' },
    { title: '上次状态', dataIndex: 'last_status', key: 'last_status', width: 120, render: (v: string | null) => (v ? <Tag color={v === 'success' ? 'green' : v === 'partial_success' ? 'orange' : 'red'}>{v}</Tag> : <Tag>未运行</Tag>) },
    { title: '上次条数', dataIndex: 'last_count', key: 'last_count', width: 90, render: (v: number | null) => v ?? '-' },
    { title: '上次运行', dataIndex: 'last_run_at', key: 'last_run_at', width: 170, render: (v: string | null) => fmtIso(v) },
    { title: '下次运行', dataIndex: 'next_run_at', key: 'next_run_at', width: 170, render: (v: string | null) => fmtIso(v) },
    {
      title: '操作',
      key: 'op',
      width: 130,
      render: (_: unknown, cfg) => (
        <Tooltip title={canTrigger ? '手动只读触发一次同步' : '需要 owner/admin/operator 权限'}>
          <Button size="small" type="primary" icon={<PlayCircleOutlined />} loading={busyId === cfg.id} disabled={!canTrigger} onClick={() => onRunConfig(cfg)}>
            立即执行
          </Button>
        </Tooltip>
      ),
    },
  ];

  const jobColumns: TableColumnsType<SyncJob> = [
    { title: '#', dataIndex: 'id', key: 'id', width: 70 },
    { title: '店铺', dataIndex: 'store_id', key: 'store_id', width: 90, render: (v: number) => storeNameMap[v] || `#${v}` },
    { title: '资源', dataIndex: 'resource', key: 'resource', width: 100, render: (v: string) => <Tag>{v}</Tag> },
    { title: '状态', dataIndex: 'status', key: 'status', width: 110, render: (s: SyncJobStatus) => jobStatusTag(s) },
    { title: '进度', key: 'progress', width: 130, render: (_: unknown, j) => progressText(j) },
    { title: '新增', key: 'created', width: 70, render: (_: unknown, j) => jobCounts(j).created },
    { title: '更新', key: 'updated', width: 70, render: (_: unknown, j) => jobCounts(j).updated },
    { title: '跳过', key: 'skipped', width: 70, render: (_: unknown, j) => jobCounts(j).skipped },
    {
      title: '失败',
      key: 'failed',
      width: 70,
      render: (_: unknown, j) => {
        const n = jobCounts(j).failed;
        return <span style={{ color: n ? '#cf1322' : undefined }}>{n}</span>;
      },
    },
    { title: '尝试', dataIndex: 'attempts', key: 'attempts', width: 70 },
    { title: '开始', dataIndex: 'started_at', key: 'started_at', width: 165, render: (v: string | null) => fmtIso(v) },
    { title: '结束', dataIndex: 'finished_at', key: 'finished_at', width: 165, render: (v: string | null) => fmtIso(v) },
    {
      title: '操作',
      key: 'op',
      width: 220,
      render: (_: unknown, j) => (
        <Space>
          <Button size="small" type="link" onClick={() => setDetail(j)}>
            详情
          </Button>
          {(j.status === 'failed' || j.status === 'pending' || j.status === 'partial_success') && (
            <Button size="small" icon={<SyncOutlined />} loading={busyId === j.id} disabled={!canTrigger} onClick={() => onRunJob(j)}>
              {j.status === 'failed' ? '重试' : '执行'}
            </Button>
          )}
          {(j.status === 'pending' || j.status === 'running') && (
            <Popconfirm title="取消该任务？" okText="取消任务" cancelText="保留" onConfirm={() => onCancelJob(j)} disabled={!canTrigger}>
              <Button size="small" danger disabled={!canTrigger}>
                取消
              </Button>
            </Popconfirm>
          )}
        </Space>
      ),
    },
  ];

  return (
    <div>
      <PageHeader
        title="同步中心"
        sub="按店铺 × 资源（商品/订单/库存）配置定时同步：启停（暂停/恢复）/ 频率 / 范围 / 手动只读触发 / 重试 / 进度 / 新增·更新·失败 / 任务级对账"
        extra={
          <Space>
            <DataSourceTag dataSource={dataSource} />
            <Button icon={<ReloadOutlined />} onClick={refreshAll}>
              刷新
            </Button>
          </Space>
        }
      />

      {!canTrigger && (
        <Alert style={{ marginBottom: 16 }} type="warning" showIcon message="当前角色无同步写/触发权限" description="手动触发 / 启停 / 重试需 owner / admin / operator 角色；读取不受限。" />
      )}

      <Card size="small" title="新增 / 更新同步配置" style={{ marginBottom: 16 }}>
        <Form
          form={form}
          layout="inline"
          onFinish={onCreateConfig}
          initialValues={{ resource: 'products', interval_minutes: 60, job_type: 'incremental', scope: '{"page_size":50}', enabled: true }}
        >
          <Form.Item name="store_id" label="店铺" rules={[{ required: true, message: '请选择店铺' }]}>
            <Select style={{ width: 200 }} placeholder="选择店铺" options={(stores.data || []).map((s) => ({ value: s.id, label: `${s.name} (#${s.external_store_id})` }))} />
          </Form.Item>
          <Form.Item name="resource" label="资源">
            <Select style={{ width: 150 }} options={RESOURCE_OPTIONS} />
          </Form.Item>
          <Form.Item name="job_type" label="类型">
            <Select style={{ width: 150 }} options={JOBTYPE_OPTIONS} />
          </Form.Item>
          <Form.Item name="interval_minutes" label="间隔(分)">
            <InputNumber min={1} max={1440} />
          </Form.Item>
          <Form.Item name="scope" label="范围(JSON)">
            <Input style={{ width: 190 }} />
          </Form.Item>
          <Form.Item name="enabled" label="启用" valuePropName="checked">
            <Switch />
          </Form.Item>
          <Form.Item>
            <Button type="primary" htmlType="submit" loading={creating} disabled={!canTrigger}>
              保存并启用
            </Button>
          </Form.Item>
        </Form>
      </Card>

      <Tabs
        items={[
          {
            key: 'configs',
            label: `同步配置 (${configs.data?.items?.length ?? 0})`,
            children: configs.loading ? (
              <LoadingBlock tip="加载配置…" />
            ) : configs.error ? (
              <ErrorBlock message={configs.error} onRetry={configs.reload} />
            ) : (
              <Table rowKey="id" size="small" columns={configColumns} dataSource={configs.data?.items || []} pagination={false} />
            ),
          },
          {
            key: 'jobs',
            label: `同步记录 (${jobs.data?.items?.length ?? 0})`,
            children: jobs.loading ? (
              <LoadingBlock tip="加载任务…" />
            ) : jobs.error ? (
              <ErrorBlock message={jobs.error} onRetry={jobs.reload} />
            ) : (
              <Table rowKey="id" size="small" columns={jobColumns} dataSource={jobs.data?.items || []} pagination={{ pageSize: 10 }} />
            ),
          },
        ]}
      />

      <Drawer open={detail !== null} title={detail ? `同步任务详情 · #${detail.id}` : '同步任务详情'} width={520} onClose={() => setDetail(null)}>
        {detail && (
          <>
            <Descriptions column={1} bordered size="small" style={{ marginBottom: 16 }}>
              <Descriptions.Item label="任务ID">{detail.id}</Descriptions.Item>
              <Descriptions.Item label="job_ref">{detail.job_ref || '-'}</Descriptions.Item>
              <Descriptions.Item label="店铺">{storeNameMap[detail.store_id] || `#${detail.store_id}`}</Descriptions.Item>
              <Descriptions.Item label="资源">{detail.resource}</Descriptions.Item>
              <Descriptions.Item label="类型">{detail.job_type || detail.sync_type || 'incremental'}</Descriptions.Item>
              <Descriptions.Item label="状态">{jobStatusTag(detail.status)}</Descriptions.Item>
              <Descriptions.Item label="尝试次数">{detail.attempts ?? 0}</Descriptions.Item>
              <Descriptions.Item label="进度">{progressText(detail)}</Descriptions.Item>
              <Descriptions.Item label="成功/跳过/失败">{countsText(detail)}</Descriptions.Item>
              <Descriptions.Item label="耗时">{fmtDuration(detail.stats?.duration_ms)}</Descriptions.Item>
              <Descriptions.Item label="开始">{fmtIso(detail.started_at)}</Descriptions.Item>
              <Descriptions.Item label="结束">{fmtIso(detail.finished_at)}</Descriptions.Item>
              <Descriptions.Item label="是否截断">{detail.stats?.truncated ? '是（触及范围/分页上限）' : '否'}</Descriptions.Item>
              <Descriptions.Item label="幂等键">{detail.idempotency_key || '-'}</Descriptions.Item>
              <Descriptions.Item label="心跳">{fmtIso(detail.heartbeat_at)}</Descriptions.Item>
              <Descriptions.Item label="错误">{detail.error || '-'}</Descriptions.Item>
              <Descriptions.Item label="错误码">{detail.error_code || '-'}</Descriptions.Item>
            </Descriptions>
            {detail.reconciliation && (
              <>
                <Typography.Title level={5} style={{ marginTop: 0 }}>任务级对账</Typography.Title>
                <Descriptions column={2} bordered size="small" style={{ marginBottom: 16 }}>
                  <Descriptions.Item label="平台返回">{detail.reconciliation.platform_returned ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="本地总数">{detail.reconciliation.local_total ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="新增">{detail.reconciliation.created ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="更新">{detail.reconciliation.updated ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="未变">{detail.reconciliation.unchanged ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="失败">{detail.reconciliation.failed ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="守恒校验" span={2}>
                    <Tag color={detail.reconciliation.balanced ? 'green' : 'red'}>
                      {detail.reconciliation.balanced
                        ? '平衡（平台返回 = 新增+更新+未变+失败）'
                        : '不平衡（需核查）'}
                    </Tag>
                  </Descriptions.Item>
                </Descriptions>
              </>
            )}
            {detail.stats?.errors && detail.stats.errors.length > 0 && (
              <Alert type="error" showIcon message="错误明细" description={<ul style={{ margin: 0, paddingLeft: 18 }}>{detail.stats.errors.map((e, i) => <li key={i}>{e}</li>)}</ul>} />
            )}
            <Typography.Paragraph type="secondary" style={{ marginTop: 12, fontSize: 12 }}>
              scope：<code>{JSON.stringify(detail.scope || {})}</code>
            </Typography.Paragraph>
          </>
        )}
      </Drawer>
    </div>
  );
}
