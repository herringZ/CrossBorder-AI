import { Alert, Button, Card, Col, Empty, Row, Space, Statistic, Table, Tag, Typography } from 'antd';
import type { TableColumnsType } from 'antd';
import {
  ExperimentOutlined,
  MessageOutlined,
  RobotOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { Link } from 'react-router-dom';
import { useSession } from '../../context/SessionContext';
import { useAsync } from '../../hooks/useAsync';
import { listStores } from '../../api/workbench';
import { getDataQuality, getOverview, getSyncStats } from '../../api/stats';
import { listReports, listSuggestions } from '../../api/ai';
import { DataSourceTag, ErrorBlock, LoadingBlock, PageHeader } from '../../components/PageState';
import { ReportStatusTag, SeverityTag, SuggestionStatusTag, PriorityTag } from '../../components/ai/AiShared';
import { fmtIso } from '../../utils/format';
import type { AnalysisFinding, OperationReport, OperationSuggestion, WorkbenchStore } from '../../types';

/** 最近报告表格列 */
const reportColumns: TableColumnsType<OperationReport> = [
  {
    title: '期间',
    dataIndex: 'period_label',
    key: 'period_label',
    render: (v: string | null, r) => `${r.report_type === 'daily' ? '日报' : '周报'} ${v ?? '-'}`,
  },
  { title: '状态', dataIndex: 'status', key: 'status', width: 130, render: (s: string) => <ReportStatusTag status={s} /> },
  { title: '数据截止', dataIndex: 'data_cutoff', key: 'data_cutoff', render: (v: string | null) => (v ? fmtIso(v) : <Typography.Text type="danger">未知/过期</Typography.Text>) },
  { title: '版本', dataIndex: 'version', key: 'version', width: 70, render: (v: number) => `v${v}` },
];

/** AI 运营工作台首页（P2.10-10）：KPI 来自后端 stats API；AI 发现来自最近报告的确定性结论。 */
export default function AiHome() {
  const session = useSession();
  const { dataSource, orgEpoch, activeOrgRef, api, role } = session;

  const stores = useAsync(() => listStores(api), [dataSource, orgEpoch, activeOrgRef]);
  const overview = useAsync(() => getOverview(api), [dataSource, orgEpoch, activeOrgRef]);
  const dq = useAsync(() => getDataQuality(api), [dataSource, orgEpoch, activeOrgRef]);
  const sync = useAsync(() => getSyncStats(api, undefined, 5), [dataSource, orgEpoch, activeOrgRef]);
  const pendingSuggestions = useAsync(() => listSuggestions(api, { status: 'pending', limit: 6 }), [dataSource, orgEpoch, activeOrgRef]);
  const reports = useAsync(() => listReports(api, { limit: 5 }), [dataSource, orgEpoch, activeOrgRef]);

  const storeList: WorkbenchStore[] = stores.data || [];
  const storeNameMap: Record<number, string> = {};
  for (const s of storeList) storeNameMap[s.id] = s.name;

  const ov = overview.data;
  const latestReport = (reports.data || []).find((r) => r.content) || (reports.data || [])[0] || null;
  const aiFindings: AnalysisFinding[] = latestReport?.content?.findings || [];
  const todos: OperationSuggestion[] = pendingSuggestions.data || [];
  const canWrite = role !== 'viewer';

  const productStatusTags = Object.entries(ov?.products.by_status || {});

  return (
    <div>
      <PageHeader
        title="AI 运营工作台"
        sub="跨店铺经营概览 · KPI 全部来自后端统计 API（/api/v1/stats）；AI 仅理解/解释/建议，不编造指标"
        extra={
          <>
            <DataSourceTag dataSource={dataSource} />
            <Link to="/ai/chat">
              <Button type="primary" icon={<MessageOutlined />}>
                AI 对话
              </Button>
            </Link>
          </>
        }
      />

      {dataSource === 'mock' && (
        <Alert
          type="warning"
          showIcon
          icon={<ExperimentOutlined />}
          style={{ marginBottom: 12 }}
          message="Mock 演示模式"
          description="当前为前端演示数据（生产默认禁用 Mock）。AI 分析/对话/报告均为确定性 Mock，真实模型与真实平台数据 = NOT VERIFIED。"
        />
      )}
      {!canWrite && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="只读角色（viewer）"
          description="当前组织角色为 viewer，可查看 AI 分析/建议/报告，但无法处理建议或生成报告。"
        />
      )}

      {overview.error && <ErrorBlock message={overview.error} onRetry={overview.reload} />}

      {/* KPI 概览（来自后端 stats API） */}
      <Row gutter={[16, 16]}>
        <Col xs={12} sm={8} lg={6}>
          <Card>
            <Statistic title="商品总数" value={ov?.products.total ?? '-'} suffix="件" />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              在架 {ov?.products.active ?? '-'} · 软删 {ov?.products.soft_deleted ?? '-'}
            </Typography.Text>
          </Card>
        </Col>
        <Col xs={12} sm={8} lg={6}>
          <Card>
            <Statistic title="SKU 总数" value={ov?.skus.total ?? '-'} suffix="个" />
          </Card>
        </Col>
        <Col xs={12} sm={8} lg={6}>
          <Card>
            <Statistic title="订单总数" value={ov?.orders.total ?? '-'} suffix="单" />
          </Card>
        </Col>
        <Col xs={12} sm={8} lg={6}>
          <Card>
            <Statistic
              title="低库存（≤阈值）"
              value={ov?.inventory.low_stock_count ?? '-'}
              suffix="项"
              valueStyle={{ color: ov?.inventory.low_stock_count ? '#cf1322' : undefined }}
            />
          </Card>
        </Col>
        <Col xs={12} sm={8} lg={6}>
          <Card>
            <Statistic
              title="同步失败任务"
              value={ov?.sync.failure_count ?? '-'}
              suffix="条"
              valueStyle={{ color: ov?.sync.failure_count ? '#cf1322' : undefined }}
            />
          </Card>
        </Col>
        <Col xs={12} sm={8} lg={6}>
          <Card>
            <Statistic
              title="数据质量异常"
              value={dq.data?.summary.failed ?? '-'}
              suffix="项"
              valueStyle={{ color: dq.data?.summary.failed ? '#cf1322' : '#3f8600' }}
            />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              告警 {dq.data?.summary.warnings ?? '-'}
            </Typography.Text>
          </Card>
        </Col>
        <Col xs={12} sm={8} lg={6}>
          <Card>
            <Statistic title="待处理建议" value={todos.length} suffix="条" valueStyle={{ color: todos.length ? '#d46b08' : undefined }} />
          </Card>
        </Col>
        <Col xs={12} sm={8} lg={6}>
          <Card>
            <Statistic title="数据截止（最近同步）" value={ov?.sync.last_success_at ? fmtIso(ov.sync.last_success_at) : '未知/过期'} valueStyle={{ fontSize: 16, color: ov?.sync.last_success_at ? undefined : '#cf1322' }} />
          </Card>
        </Col>
      </Row>

      {/* 趋势 + 库存风险 */}
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col xs={24} lg={12}>
          <Card size="small" title="运营趋势" extra={<Tag color="blue">快照聚合 · 不编造时序</Tag>}>
            <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
              本地镜像为快照聚合，暂不提供时序趋势数据（避免编造）。以下为当前订单状态结构分布，仅供参考。
            </Typography.Paragraph>
            <Space wrap>
              {Object.entries(ov?.orders.status_distribution || {}).length === 0 ? (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无订单状态数据" />
              ) : (
                Object.entries(ov?.orders.status_distribution || {}).map(([k, v]) => (
                  <Tag key={k} color="geekblue">
                    {k}：{v}
                  </Tag>
                ))
              )}
            </Space>
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="库存风险" extra={<Link to="/ai/analysis?type=inventory">库存分析 →</Link>}>
            {overview.loading ? (
              <LoadingBlock tip="加载库存风险…" />
            ) : (ov?.inventory.samples || []).length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无低库存（或未配置阈值/库存）" />
            ) : (
              <Space direction="vertical" style={{ width: '100%' }}>
                {(ov?.inventory.samples || []).slice(0, 6).map((s, i) => (
                  <div key={`${s.store_id}-${s.item_id}-${s.model_id ?? i}`} style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <span>
                      {storeNameMap[s.store_id] || `#${s.store_id}`} · 商品 {s.item_id ?? '-'}
                    </span>
                    <span>
                      可用 <b style={{ color: '#cf1322' }}>{s.available ?? '-'}</b> / 阈值 {s.threshold ?? '-'}
                    </span>
                  </div>
                ))}
              </Space>
            )}
          </Card>
        </Col>
      </Row>

      {/* 商品 + 同步健康 */}
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col xs={24} lg={12}>
          <Card size="small" title="商品结构" extra={<Link to="/ai/analysis?type=product">商品分析 →</Link>}>
            {productStatusTags.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无商品状态数据" />
            ) : (
              <Space wrap>
                {productStatusTags.map(([k, v]) => (
                  <Tag key={k} color={k === 'BANNED' ? 'red' : 'green'}>
                    {k}：{v as number}
                  </Tag>
                ))}
              </Space>
            )}
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="同步健康" extra={<Link to="/sync-tasks">同步中心 →</Link>}>
            {sync.loading ? (
              <LoadingBlock tip="加载同步健康…" />
            ) : sync.error ? (
              <ErrorBlock message={sync.error} onRetry={sync.reload} />
            ) : (
              <Space direction="vertical">
                <div>
                  任务总数 {sync.data?.total_jobs ?? '-'} · 失败{' '}
                  <b style={{ color: sync.data?.failure_count ? '#cf1322' : undefined }}>{sync.data?.failure_count ?? '-'}</b>
                </div>
                <div>最近成功：{sync.data?.last_success_at ? fmtIso(sync.data.last_success_at) : '无记录'}</div>
                <Space wrap>
                  {Object.entries(sync.data?.by_status || {}).map(([k, v]) => (
                    <Tag key={k} color={k === 'failed' ? 'red' : k === 'success' ? 'green' : 'default'}>
                      {k}：{v}
                    </Tag>
                  ))}
                </Space>
              </Space>
            )}
          </Card>
        </Col>
      </Row>

      {/* AI 发现 + 待办 */}
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col xs={24} lg={12}>
          <Card size="small" title="AI 发现（来自最近报告规则结论）" extra={<Link to="/ai/reports">报告 →</Link>}>
            {reports.loading ? (
              <LoadingBlock tip="加载 AI 发现…" />
            ) : !latestReport ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无报告，生成日报/周报后可查看 AI 发现" />
            ) : aiFindings.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="最近报告无规则结论" />
            ) : (
              <Space direction="vertical" style={{ width: '100%' }}>
                {aiFindings.slice(0, 6).map((f, i) => (
                  <div key={`${f.code}-${i}`}>
                    <Space wrap>
                      <SeverityTag severity={f.severity} />
                      <Typography.Text strong>{f.title}</Typography.Text>
                    </Space>
                    <div style={{ color: '#8c8c8c', fontSize: 12 }}>{f.detail}</div>
                  </div>
                ))}
              </Space>
            )}
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="待办（待处理运营建议）" extra={<Link to="/ai/suggestions">运营建议 →</Link>}>
            {pendingSuggestions.loading ? (
              <LoadingBlock tip="加载待办…" />
            ) : pendingSuggestions.error ? (
              <ErrorBlock message={pendingSuggestions.error} onRetry={pendingSuggestions.reload} />
            ) : todos.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无待处理建议" />
            ) : (
              <Space direction="vertical" style={{ width: '100%' }}>
                {todos.map((t) => (
                  <div key={t.id} style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                    <Space wrap>
                      <PriorityTag priority={t.priority} />
                      <SuggestionStatusTag status={t.status} />
                      <span>{t.title}</span>
                    </Space>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {t.store_id ? storeNameMap[t.store_id] || `#${t.store_id}` : '全组织'}
                    </Typography.Text>
                  </div>
                ))}
              </Space>
            )}
          </Card>
        </Col>
      </Row>

      {/* 最近报告 */}
      <Card size="small" title="最近报告" style={{ marginTop: 16 }} extra={<Link to="/ai/reports">全部报告 →</Link>}>
        {reports.loading ? (
          <LoadingBlock tip="加载报告…" />
        ) : reports.error ? (
          <ErrorBlock message={reports.error} onRetry={reports.reload} />
        ) : (reports.data || []).length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无报告" />
        ) : (
          <Table rowKey="id" size="small" columns={reportColumns} dataSource={reports.data || []} pagination={false} />
        )}
      </Card>

      <Card size="small" title="快速开始" style={{ marginTop: 16 }}>
        <Space wrap>
          <Link to="/ai/chat">
            <Button icon={<MessageOutlined />}>自然语言对话</Button>
          </Link>
          <Link to="/ai/analysis?type=product">
            <Button icon={<ThunderboltOutlined />}>商品分析</Button>
          </Link>
          <Link to="/ai/analysis?type=order">
            <Button icon={<ThunderboltOutlined />}>订单分析</Button>
          </Link>
          <Link to="/ai/analysis?type=inventory">
            <Button icon={<ThunderboltOutlined />}>库存分析</Button>
          </Link>
          <Link to="/ai/suggestions">
            <Button icon={<RobotOutlined />}>运营建议</Button>
          </Link>
        </Space>
      </Card>
    </div>
  );
}
