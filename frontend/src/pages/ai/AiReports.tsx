import { useEffect, useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Col,
  Collapse,
  Descriptions,
  Drawer,
  Empty,
  Input,
  InputNumber,
  Popconfirm,
  Row,
  Select,
  Space,
  Switch,
  Table,
  Tabs,
  Tag,
  Typography,
  message,
} from 'antd';
import type { TableColumnsType } from 'antd';
import { ReloadOutlined, ThunderboltOutlined } from '@ant-design/icons';
import { useSession } from '../../context/SessionContext';
import { useAsync } from '../../hooks/useAsync';
import { listStores } from '../../api/workbench';
import {
  errorStatus,
  generateReport,
  getReport,
  getReportSchedules,
  listReports,
  regenerateReport,
  upsertReportSchedule,
} from '../../api/ai';
import { DataSourceTag, EmptyBlock, ErrorBlock, LoadingBlock, PageHeader } from '../../components/PageState';
import { AiSourceTag, EvidencePanel, FindingList, MetricsTable, ReportStatusTag, SubTitle } from '../../components/ai/AiShared';
import { fmtIso } from '../../utils/format';
import type { OperationReport } from '../../types';

interface ScheduleEdit {
  enabled: boolean;
  hour: number;
  minute: number;
  weekday: number;
  timezone: string;
}

const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];

/** 日报 / 周报（P2.10-08）：调度/历史/手动/详情/失败重生成/STALE 过期。 */
export default function AiReports() {
  const session = useSession();
  const { api, dataSource, orgEpoch, activeOrgRef, role } = session;
  const canWrite = role !== 'viewer';

  const [tab, setTab] = useState('all');
  const [storeId, setStoreId] = useState<number>(0);
  const [detail, setDetail] = useState<OperationReport | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [accessDenied, setAccessDenied] = useState<string | null>(null);
  const [edits, setEdits] = useState<Record<string, ScheduleEdit>>({});

  const stores = useAsync(() => listStores(api), [dataSource, orgEpoch, activeOrgRef]);
  const schedulesQ = useAsync(() => getReportSchedules(api), [dataSource, orgEpoch, activeOrgRef]);
  const reportsQ = useAsync(
    () => listReports(api, { report_type: tab === 'all' ? undefined : tab, store_id: storeId || undefined, limit: 100 }),
    [dataSource, orgEpoch, activeOrgRef, tab, storeId],
  );

  useEffect(() => {
    const data = schedulesQ.data;
    if (data) {
      const m: Record<string, ScheduleEdit> = {};
      for (const s of data) {
        m[s.report_type] = {
          enabled: s.enabled,
          hour: s.schedule_hour,
          minute: s.schedule_minute,
          weekday: s.schedule_weekday,
          timezone: s.timezone,
        };
      }
      // 保证 daily / weekly 两张卡片都存在。
      if (!m.daily) m.daily = { enabled: true, hour: 8, minute: 0, weekday: 0, timezone: 'Asia/Shanghai' };
      if (!m.weekly) m.weekly = { enabled: false, hour: 9, minute: 0, weekday: 0, timezone: 'Asia/Shanghai' };
      setEdits(m);
    }
  }, [schedulesQ.data]);

  const storeNameMap: Record<number, string> = {};
  for (const s of stores.data || []) storeNameMap[s.id] = s.name;

  const handleError = (err: unknown, fallback: string) => {
    if (errorStatus(err) === 403) setAccessDenied(err instanceof Error ? err.message : '无权限');
    else message.error(err instanceof Error ? err.message : fallback);
  };

  const saveSchedule = async (reportType: string) => {
    const e = edits[reportType];
    if (!e) return;
    setBusy(true);
    setAccessDenied(null);
    try {
      await upsertReportSchedule(
        api,
        {
          report_type: reportType,
          enabled: e.enabled,
          timezone: e.timezone,
          schedule_hour: e.hour,
          schedule_minute: e.minute,
          schedule_weekday: e.weekday,
          store_id: null,
        },
        role,
      );
      message.success('调度已保存');
      schedulesQ.reload();
    } catch (err) {
      handleError(err, '保存失败');
    } finally {
      setBusy(false);
    }
  };

  const openDetail = async (id: number) => {
    setDetailLoading(true);
    setDetail(null);
    try {
      const r = await getReport(api, id);
      setDetail(r);
    } catch (err) {
      handleError(err, '加载详情失败');
    } finally {
      setDetailLoading(false);
    }
  };

  const doGenerate = async (reportType: string) => {
    setBusy(true);
    setAccessDenied(null);
    try {
      const r = await generateReport(api, reportType, storeId || null, role, false);
      message.success(`已生成${reportType === 'daily' ? '日报' : '周报'} v${r.version}`);
      reportsQ.reload();
      openDetail(r.id);
    } catch (err) {
      handleError(err, '生成失败');
    } finally {
      setBusy(false);
    }
  };

  const doRegenerate = async (id: number) => {
    setBusy(true);
    setAccessDenied(null);
    try {
      const r = await regenerateReport(api, id, role);
      message.success(`已重新生成 v${r.version}（保留历史）`);
      reportsQ.reload();
      openDetail(r.id);
    } catch (err) {
      handleError(err, '重新生成失败');
    } finally {
      setBusy(false);
    }
  };

  const columns: TableColumnsType<OperationReport> = [
    { title: '类型', dataIndex: 'report_type', key: 'report_type', width: 80, render: (v: string) => <Tag color={v === 'daily' ? 'blue' : 'purple'}>{v === 'daily' ? '日报' : '周报'}</Tag> },
    { title: '期间', dataIndex: 'period_label', key: 'period_label', width: 120 },
    { title: '状态', dataIndex: 'status', key: 'status', width: 130, render: (v: string) => <ReportStatusTag status={v} /> },
    { title: '版本', dataIndex: 'version', key: 'version', width: 70, render: (v: number) => `v${v}` },
    { title: '触发', dataIndex: 'trigger', key: 'trigger', width: 100, render: (v: string) => <Tag>{v}</Tag> },
    {
      title: '数据截止',
      dataIndex: 'data_cutoff',
      key: 'data_cutoff',
      width: 180,
      render: (v: string | null) => (v ? fmtIso(v) : <Typography.Text type="danger">未知/过期</Typography.Text>),
    },
    { title: '生成时间', dataIndex: 'generated_at', key: 'generated_at', width: 180, render: (v: string | null) => (v ? fmtIso(v) : '-') },
    {
      title: '操作',
      key: 'actions',
      width: 180,
      render: (_: unknown, row) => (
        <Space size={4}>
          <Button size="small" type="link" onClick={() => openDetail(row.id)}>
            详情
          </Button>
          <Popconfirm title="重新生成？" description="将生成新版本，保留历史。" onConfirm={() => doRegenerate(row.id)} okText="确认" cancelText="取消" disabled={!canWrite}>
            <Button size="small" disabled={!canWrite}>
              重新生成
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const renderScheduleCard = (reportType: string, title: string) => {
    const e = edits[reportType];
    if (!e) return <LoadingBlock tip="加载调度…" />;
    const set = (patch: Partial<ScheduleEdit>) => setEdits((prev) => ({ ...prev, [reportType]: { ...prev[reportType], ...patch } }));
    return (
      <Card
        size="small"
        title={`${title}调度`}
        extra={<Switch checked={e.enabled} onChange={(v) => set({ enabled: v })} disabled={!canWrite} checkedChildren="启用" unCheckedChildren="停用" />}
      >
        <Space wrap align="center">
          <span style={{ color: '#8c8c8c' }}>时区</span>
          <Input size="small" style={{ width: 160 }} value={e.timezone} onChange={(ev) => set({ timezone: ev.target.value })} disabled={!canWrite} />
          <span style={{ color: '#8c8c8c' }}>时刻</span>
          <InputNumber size="small" min={0} max={23} value={e.hour} onChange={(v) => set({ hour: Number(v ?? 0) })} disabled={!canWrite} />
          <span>:</span>
          <InputNumber size="small" min={0} max={59} value={e.minute} onChange={(v) => set({ minute: Number(v ?? 0) })} disabled={!canWrite} />
          {reportType === 'weekly' && (
            <>
              <span style={{ color: '#8c8c8c' }}>星期</span>
              <Select size="small" style={{ width: 100 }} value={e.weekday} onChange={(v) => set({ weekday: v })} options={WEEKDAYS.map((w, i) => ({ value: i, label: w }))} disabled={!canWrite} />
            </>
          )}
          <Button size="small" type="primary" loading={busy} disabled={!canWrite} onClick={() => saveSchedule(reportType)}>
            保存调度
          </Button>
        </Space>
        <div style={{ marginTop: 8 }}>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            无成功同步时报告标记 STALE（数据过期，不伪造结论）。当前角色：{role || '-'}
          </Typography.Text>
        </div>
      </Card>
    );
  };

  return (
    <div>
      <PageHeader
        title="日报 / 周报"
        sub="定时/手动生成；数据截止=最近成功同步；无成功同步=STALE（不伪造）；租户隔离"
        extra={
          <>
            <DataSourceTag dataSource={dataSource} />
            <Select size="small" style={{ width: 180 }} value={storeId} onChange={setStoreId} options={[{ value: 0, label: '全部店铺' }, ...(stores.data || []).map((s) => ({ value: s.id, label: s.name }))]} />
            <Button icon={<ReloadOutlined />} onClick={() => { reportsQ.reload(); schedulesQ.reload(); }}>
              刷新
            </Button>
          </>
        }
      />

      {!canWrite && <Alert type="info" showIcon style={{ marginBottom: 12 }} message="只读角色（viewer）" description="当前组织角色为 viewer，可查看报告但无法修改调度/生成/重新生成。" />}
      {accessDenied && <Alert type="error" showIcon style={{ marginBottom: 12 }} message="无权限" description={accessDenied} closable onClose={() => setAccessDenied(null)} />}

      {schedulesQ.error && <ErrorBlock message={schedulesQ.error} onRetry={schedulesQ.reload} />}
      <Row gutter={[16, 16]} style={{ marginBottom: 12 }}>
        <Col xs={24} lg={12}>{renderScheduleCard('daily', '日报')}</Col>
        <Col xs={24} lg={12}>{renderScheduleCard('weekly', '周报')}</Col>
      </Row>

      <Card size="small" title="手动生成" style={{ marginBottom: 12 }}>
        <Space wrap>
          <Popconfirm title="立即生成日报？" onConfirm={() => doGenerate('daily')} okText="生成" cancelText="取消" disabled={!canWrite}>
            <Button type="primary" icon={<ThunderboltOutlined />} loading={busy} disabled={!canWrite}>
              生成日报
            </Button>
          </Popconfirm>
          <Popconfirm title="立即生成周报？" onConfirm={() => doGenerate('weekly')} okText="生成" cancelText="取消" disabled={!canWrite}>
            <Button icon={<ThunderboltOutlined />} loading={busy} disabled={!canWrite}>
              生成周报
            </Button>
          </Popconfirm>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            范围：{storeId ? storeNameMap[storeId] || `#${storeId}` : '全部店铺'}
          </Typography.Text>
        </Space>
      </Card>

      <Card size="small" title="报告历史">
        <Tabs
          activeKey={tab}
          onChange={setTab}
          items={[
            { key: 'all', label: '全部' },
            { key: 'daily', label: '日报' },
            { key: 'weekly', label: '周报' },
          ]}
        />
        {reportsQ.loading ? (
          <LoadingBlock tip="加载报告…" />
        ) : reportsQ.error ? (
          <ErrorBlock message={reportsQ.error} onRetry={reportsQ.reload} />
        ) : (reportsQ.data || []).length === 0 ? (
          <EmptyBlock description="暂无报告（可手动生成日报/周报）" />
        ) : (
          <Table rowKey="id" size="small" columns={columns} dataSource={reportsQ.data || []} pagination={{ pageSize: 10, hideOnSinglePage: true }} />
        )}
      </Card>

      <Drawer
        title={detail ? `${detail.report_type === 'daily' ? '日报' : '周报'} · ${detail.period_label}` : '报告详情'}
        width={680}
        open={!!detail || detailLoading}
        onClose={() => setDetail(null)}
      >
        {detailLoading ? (
          <LoadingBlock tip="加载报告详情…" />
        ) : detail ? (
          <div>
            <Space wrap style={{ marginBottom: 8 }}>
              <ReportStatusTag status={detail.status} />
              <Tag>v{detail.version}</Tag>
              <Tag>{detail.trigger}</Tag>
              <AiSourceTag isMock={detail.is_mock} dataSource={detail.data_source} />
            </Space>

            {detail.status === 'stale' && (
              <Alert type="warning" showIcon style={{ marginBottom: 8 }} message="STALE · 数据过期" description="无成功同步记录，报告不提供结论性数据解读（不伪造）。" />
            )}
            {detail.status === 'failed' && (
              <Alert
                type="error"
                showIcon
                style={{ marginBottom: 8 }}
                message="FAILED · 生成失败"
                description={`错误码：${detail.error_code || 'generation_failed'}`}
                action={
                  canWrite ? (
                    <Button size="small" onClick={() => doRegenerate(detail.id)}>
                      重试生成
                    </Button>
                  ) : undefined
                }
              />
            )}

            <Descriptions size="small" column={2} bordered style={{ marginBottom: 8 }}>
              <Descriptions.Item label="数据截止">{detail.data_cutoff ? fmtIso(detail.data_cutoff) : <Typography.Text type="danger">未知/过期</Typography.Text>}</Descriptions.Item>
              <Descriptions.Item label="生成时间">{detail.generated_at ? fmtIso(detail.generated_at) : '-'}</Descriptions.Item>
              <Descriptions.Item label="时区">{detail.timezone}</Descriptions.Item>
              <Descriptions.Item label="店铺">{detail.store_id ? storeNameMap[detail.store_id] || `#${detail.store_id}` : '全部店铺'}</Descriptions.Item>
            </Descriptions>

            <SubTitle>摘要</SubTitle>
            <pre style={{ whiteSpace: 'pre-wrap', background: '#f6f6f6', padding: 8, borderRadius: 6, fontSize: 12, margin: 0 }}>{detail.summary || '（无摘要）'}</pre>

            {detail.content?.findings && detail.content.findings.length > 0 && (
              <div style={{ marginTop: 12 }}>
                <SubTitle>规则结论</SubTitle>
                <FindingList findings={detail.content.findings} />
              </div>
            )}

            {detail.content?.analyses && (
              <div style={{ marginTop: 12 }}>
                <SubTitle>分项分析（指标来自后端 stats API）</SubTitle>
                <Collapse
                  size="small"
                  items={Object.entries(detail.content.analyses).map(([k, env]) => ({
                    key: k,
                    label: `${k === 'product' ? '商品' : k === 'order' ? '订单' : '库存'}分析 · 数据充足=${env.data_sufficiency.sufficient ? '是' : '否'}`,
                    children: (
                      <div>
                        <MetricsTable metrics={env.metrics} />
                        <div style={{ marginTop: 8 }}>
                          <FindingList findings={env.findings} />
                        </div>
                      </div>
                    ),
                  }))}
                />
              </div>
            )}

            <div style={{ marginTop: 12 }}>
              <SubTitle>证据 / 告警 / 限制</SubTitle>
              <EvidencePanel
                dataAsOf={detail.data_cutoff}
                dataSource={detail.data_source}
                isMock={detail.is_mock}
                verified={true}
                warnings={detail.warnings}
                limitations={detail.limitations}
              />
            </div>

            {canWrite && detail.status !== 'failed' && (
              <div style={{ marginTop: 12 }}>
                <Popconfirm title="重新生成？" description="生成新版本并保留历史。" onConfirm={() => doRegenerate(detail.id)} okText="确认" cancelText="取消">
                  <Button>重新生成（新版本）</Button>
                </Popconfirm>
              </div>
            )}

            {!detail.content && detail.status !== 'failed' && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="无报告内容" />}
          </div>
        ) : null}
      </Drawer>
    </div>
  );
}
