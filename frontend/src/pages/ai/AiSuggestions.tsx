import { useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Drawer,
  Popconfirm,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
  message,
} from 'antd';
import type { TableColumnsType } from 'antd';
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons';
import { Link } from 'react-router-dom';
import { useSession } from '../../context/SessionContext';
import { useAsync } from '../../hooks/useAsync';
import { listStores } from '../../api/workbench';
import { decideSuggestion, errorStatus, generateSuggestions, listSuggestions } from '../../api/ai';
import { DataSourceTag, EmptyBlock, ErrorBlock, LoadingBlock, PageHeader } from '../../components/PageState';
import { PriorityTag, SuggestionStatusTag } from '../../components/ai/AiShared';
import { fmtIso } from '../../utils/format';
import type { OperationSuggestion } from '../../types';

const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'pending', label: '待处理' },
  { value: 'accepted', label: '已接受' },
  { value: 'completed', label: '已完成' },
  { value: 'dismissed', label: '已忽略' },
];
const PRIORITY_OPTIONS = [
  { value: '', label: '全部优先级' },
  { value: 'critical', label: 'critical' },
  { value: 'high', label: 'high' },
  { value: 'medium', label: 'medium' },
  { value: 'low', label: 'low' },
];
const ANALYSIS_OPTIONS = [
  { value: 'product', label: '商品分析' },
  { value: 'order', label: '订单分析' },
  { value: 'inventory', label: '库存分析' },
];

/** 运营建议 / 待办（P2.10-07）：只记录决策，不执行任何业务写；依据可追溯。 */
export default function AiSuggestions() {
  const session = useSession();
  const { api, dataSource, orgEpoch, activeOrgRef, role } = session;
  const canWrite = role !== 'viewer';

  const [status, setStatus] = useState('');
  const [priority, setPriority] = useState('');
  const [storeId, setStoreId] = useState<number>(0);
  const [detail, setDetail] = useState<OperationSuggestion | null>(null);
  const [actingId, setActingId] = useState<number | null>(null);
  const [accessDenied, setAccessDenied] = useState<string | null>(null);
  const [genType, setGenType] = useState('inventory');
  const [generating, setGenerating] = useState(false);

  const stores = useAsync(() => listStores(api), [dataSource, orgEpoch, activeOrgRef]);
  const list = useAsync(
    () =>
      listSuggestions(api, {
        status: status || undefined,
        priority: priority || undefined,
        store_id: storeId || undefined,
        limit: 200,
      }),
    [dataSource, orgEpoch, activeOrgRef, status, priority, storeId],
  );

  const storeNameMap: Record<number, string> = {};
  for (const s of stores.data || []) storeNameMap[s.id] = s.name;

  const doDecide = async (row: OperationSuggestion, action: 'accept' | 'dismiss' | 'complete' | 'reopen') => {
    setActingId(row.id);
    setAccessDenied(null);
    try {
      await decideSuggestion(api, row.id, action, role);
      message.success('已记录决策（仅记录，不执行任何业务写）');
      setDetail(null);
      list.reload();
    } catch (err) {
      if (errorStatus(err) === 403) {
        setAccessDenied(err instanceof Error ? err.message : '无权限');
      } else {
        message.error(err instanceof Error ? err.message : '操作失败');
      }
    } finally {
      setActingId(null);
    }
  };

  const doGenerate = async () => {
    setGenerating(true);
    setAccessDenied(null);
    try {
      const res = await generateSuggestions(api, genType, storeId || null, role);
      message.success(`已生成建议：新增 ${res.created_count} 条，跳过 ${res.skipped_count} 条（幂等）`);
      list.reload();
    } catch (err) {
      if (errorStatus(err) === 403) {
        setAccessDenied(err instanceof Error ? err.message : '无权限');
      } else {
        message.error(err instanceof Error ? err.message : '生成失败');
      }
    } finally {
      setGenerating(false);
    }
  };

  const renderActions = (row: OperationSuggestion) => {
    const actions: Array<{ key: 'accept' | 'dismiss' | 'complete' | 'reopen'; label: string }> = [];
    if (row.status === 'pending') {
      actions.push({ key: 'accept', label: '接受' }, { key: 'dismiss', label: '忽略' });
    } else if (row.status === 'accepted') {
      actions.push({ key: 'complete', label: '完成' }, { key: 'dismiss', label: '忽略' });
    } else if (row.status === 'dismissed' || row.status === 'completed') {
      actions.push({ key: 'reopen', label: '重开' });
    }
    return (
      <Space size={4}>
        {actions.map((a) => (
          <Popconfirm
            key={a.key}
            title={`确认「${a.label}」？`}
            description="仅记录处理意向，不执行任何业务写操作。"
            onConfirm={() => doDecide(row, a.key)}
            okText="确认"
            cancelText="取消"
            disabled={!canWrite}
          >
            <Button size="small" type={a.key === 'accept' || a.key === 'complete' ? 'primary' : 'default'} disabled={!canWrite} loading={actingId === row.id && a.key === 'accept'}>
              {a.label}
            </Button>
          </Popconfirm>
        ))}
        <Button size="small" type="link" onClick={() => setDetail(row)}>
          详情
        </Button>
      </Space>
    );
  };

  const columns: TableColumnsType<OperationSuggestion> = [
    { title: '优先级', dataIndex: 'priority', key: 'priority', width: 96, render: (v: string) => <PriorityTag priority={v} /> },
    { title: '状态', dataIndex: 'status', key: 'status', width: 100, render: (v: string) => <SuggestionStatusTag status={v} /> },
    {
      title: '建议',
      dataIndex: 'title',
      key: 'title',
      render: (v: string, row) => (
        <div>
          <Typography.Text strong>{v}</Typography.Text>
          <div style={{ color: '#8c8c8c', fontSize: 12 }}>{row.detail}</div>
        </div>
      ),
    },
    { title: '来源', dataIndex: 'source', key: 'source', width: 100, render: (v: string, row) => <Tag>{row.analysis_type ? `分析·${row.analysis_type}` : v}</Tag> },
    {
      title: '依据（metric_refs）',
      dataIndex: 'metric_refs',
      key: 'metric_refs',
      width: 200,
      render: (v: string[]) =>
        (v || []).length === 0 ? (
          <Typography.Text type="secondary">（无）</Typography.Text>
        ) : (
          <Space wrap size={2}>
            {(v || []).map((m) => (
              <Tag key={m} style={{ fontFamily: 'monospace' }}>
                {m}
              </Tag>
            ))}
          </Space>
        ),
    },
    { title: '店铺', dataIndex: 'store_id', key: 'store_id', width: 110, render: (v: number | null) => (v ? storeNameMap[v] || `#${v}` : '全组织') },
    { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 170, render: (v: string | null) => fmtIso(v) },
    { title: '操作', key: 'actions', width: 240, render: (_: unknown, row) => renderActions(row) },
  ];

  return (
    <div>
      <PageHeader
        title="运营建议 / 待办"
        sub="由后端分析结论生成或人工录入；处理仅记录决策，不执行任何业务写、不进入 Phase 3"
        extra={
          <>
            <DataSourceTag dataSource={dataSource} />
            <Button icon={<ReloadOutlined />} onClick={list.reload}>
              刷新
            </Button>
          </>
        }
      />

      {!canWrite && (
        <Alert type="info" showIcon style={{ marginBottom: 12 }} message="只读角色（viewer）" description="当前组织角色为 viewer，可查看建议但无法处理（接受/忽略/完成/重开）。" />
      )}
      {accessDenied && <Alert type="error" showIcon style={{ marginBottom: 12 }} message="无权限" description={accessDenied} closable onClose={() => setAccessDenied(null)} />}

      <Card size="small" style={{ marginBottom: 12 }}>
        <Space wrap>
          <span style={{ color: '#8c8c8c' }}>筛选</span>
          <Select size="small" style={{ width: 130 }} value={status} onChange={setStatus} options={STATUS_OPTIONS} />
          <Select size="small" style={{ width: 140 }} value={priority} onChange={setPriority} options={PRIORITY_OPTIONS} />
          <Select
            size="small"
            style={{ width: 200 }}
            value={storeId}
            onChange={setStoreId}
            options={[{ value: 0, label: '全部店铺' }, ...(stores.data || []).map((s) => ({ value: s.id, label: s.name }))]}
          />
          <span style={{ borderLeft: '1px solid #f0f0f0', height: 20 }} />
          <span style={{ color: '#8c8c8c' }}>从分析生成</span>
          <Select size="small" style={{ width: 130 }} value={genType} onChange={setGenType} options={ANALYSIS_OPTIONS} />
          <Tooltip title={canWrite ? '从后端分析结论生成建议（幂等）' : '当前角色无权限'}>
            <Button size="small" type="primary" icon={<PlusOutlined />} loading={generating} disabled={!canWrite} onClick={doGenerate}>
              生成
            </Button>
          </Tooltip>
        </Space>
      </Card>

      {list.loading ? (
        <LoadingBlock tip="加载运营建议…" />
      ) : list.error ? (
        <ErrorBlock message={list.error} onRetry={list.reload} />
      ) : (list.data || []).length === 0 ? (
        <EmptyBlock description="暂无运营建议（可切换筛选或从分析生成）" />
      ) : (
        <Table rowKey="id" size="small" columns={columns} dataSource={list.data || []} pagination={{ pageSize: 10, hideOnSinglePage: true }} />
      )}

      <Drawer title="运营建议详情" width={560} open={!!detail} onClose={() => setDetail(null)}>
        {detail && (
          <div>
            <Space wrap style={{ marginBottom: 8 }}>
              <PriorityTag priority={detail.priority} />
              <SuggestionStatusTag status={detail.status} />
              <Tag>{detail.source === 'analysis' ? `分析·${detail.analysis_type}` : '人工录入'}</Tag>
              {detail.code && <Tag style={{ fontFamily: 'monospace' }}>{detail.code}</Tag>}
            </Space>
            <Typography.Title level={5}>{detail.title}</Typography.Title>
            <Typography.Paragraph>{detail.detail}</Typography.Paragraph>
            <Descriptions size="small" column={1} bordered>
              <Descriptions.Item label="建议动作">{detail.recommended_action || '（无）'}</Descriptions.Item>
              <Descriptions.Item label="依据（metric_refs）">
                {(detail.metric_refs || []).length === 0 ? '（无）' : (detail.metric_refs || []).map((m) => <Tag key={m} style={{ fontFamily: 'monospace' }}>{m}</Tag>)}
              </Descriptions.Item>
              <Descriptions.Item label="店铺">{detail.store_id ? storeNameMap[detail.store_id] || `#${detail.store_id}` : '全组织'}</Descriptions.Item>
              <Descriptions.Item label="创建时间">{fmtIso(detail.created_at)}</Descriptions.Item>
              <Descriptions.Item label="决策时间">{detail.decided_at ? fmtIso(detail.decided_at) : '（未处理）'}</Descriptions.Item>
              <Descriptions.Item label="决策备注">{detail.decision_note || '（无）'}</Descriptions.Item>
            </Descriptions>
            {detail.analysis_type && (
              <div style={{ marginTop: 12 }}>
                <Link to={`/ai/analysis?type=${detail.analysis_type}${detail.store_id ? `&storeId=${detail.store_id}` : ''}`}>查看来源分析详情 →</Link>
              </div>
            )}
            {detail.payload && (
              <Card size="small" title="生成上下文（payload）" style={{ marginTop: 12 }}>
                <pre style={{ maxHeight: 220, overflow: 'auto', background: '#f6f6f6', padding: 8, borderRadius: 6, fontSize: 12, margin: 0 }}>
                  {JSON.stringify(detail.payload, null, 2)}
                </pre>
              </Card>
            )}
            <div style={{ marginTop: 16 }}>
              <Space wrap>{canWrite ? renderActions(detail) : <Typography.Text type="secondary">当前角色只读，无法处理。</Typography.Text>}</Space>
            </div>
          </div>
        )}
      </Drawer>
    </div>
  );
}
