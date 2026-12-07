import { useState } from 'react';
import { Button, Card, Descriptions, Drawer, Input, Select, Space, Statistic, Table, Tag, Typography, message } from 'antd';
import type { TableColumnsType } from 'antd';
import { SearchOutlined } from '@ant-design/icons';
import { useSession } from '../context/SessionContext';
import { useAsync } from '../hooks/useAsync';
import { getInventory, listInventory, listStores } from '../api/workbench';
import { getLowStockStats } from '../api/stats';
import { DataSourceTag, EmptyBlock, ErrorBlock, LoadingBlock, PageHeader, ReadOnlyAlert } from '../components/PageState';
import { fmtIso } from '../utils/format';
import type { InventoryRow } from '../types';

const STATUS_OPTIONS = [
  { value: 'ALL', label: '全部状态' },
  { value: 'NORMAL', label: 'NORMAL（正常）' },
  { value: 'BANNED', label: 'BANNED（已下架）' },
];

export default function Inventory() {
  const session = useSession();
  const { dataSource } = session;

  const stores = useAsync(() => listStores(session.api), [dataSource, session.orgEpoch, session.activeOrgRef]);
  const [storeId, setStoreId] = useState<number | null>(null);
  const effectiveStoreId = storeId ?? stores.data?.[0]?.id ?? null;

  const [status, setStatus] = useState('NORMAL');
  const [keywordInput, setKeywordInput] = useState('');
  const [keyword, setKeyword] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [detailOpen, setDetailOpen] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detail, setDetail] = useState<InventoryRow | null>(null);

  const inventory = useAsync(
    () => {
      if (effectiveStoreId === null) return Promise.resolve({ items: [], page: { total_count: 0 } });
      return listInventory(session.api, effectiveStoreId, {
        offset: (page - 1) * pageSize,
        page_size: pageSize,
        keyword,
        item_status: status,
      });
    },
    [effectiveStoreId, page, pageSize, keyword, status, dataSource, session.orgEpoch, session.activeOrgRef],
  );

  // 低库存统计（阈值店铺默认 + SKU 覆盖；未设/缺失不误判）。用于阈值列与低库存高亮。
  const lowStock = useAsync(
    () => {
      if (effectiveStoreId === null) return Promise.resolve(null);
      return getLowStockStats(session.api, effectiveStoreId);
    },
    [effectiveStoreId, dataSource, session.orgEpoch, session.activeOrgRef],
  );

  // 仅“低库存样本”携带阈值；未在样本中的行无阈值（显示 —，不推断）。
  const thresholdByKey: Record<string, number> = {};
  for (const s of lowStock.data?.samples || []) {
    thresholdByKey[`${s.item_id}-${s.model_id ?? 'default'}`] = s.threshold ?? 0;
  }

  const openDetail = async (itemId: number) => {
    if (effectiveStoreId === null) return;
    setDetailOpen(true);
    setDetailLoading(true);
    setDetail(null);
    try {
      const d = await getInventory(session.api, effectiveStoreId, itemId);
      setDetail(d);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '加载库存详情失败');
    } finally {
      setDetailLoading(false);
    }
  };

  const columns: TableColumnsType<InventoryRow> = [
    { title: '商品ID', dataIndex: 'item_id', key: 'item_id', width: 150 },
    {
      title: '状态',
      dataIndex: 'item_status',
      key: 'item_status',
      width: 110,
      render: (v: string | null) => <Tag color={v === 'NORMAL' ? 'green' : v === 'BANNED' ? 'red' : 'default'}>{v || '-'}</Tag>,
    },
    {
      title: '可用库存',
      dataIndex: 'available',
      key: 'available',
      width: 120,
      render: (v: number | null) => <b style={{ color: (v ?? 0) <= 5 ? '#cf1322' : undefined }}>{v ?? '-'}</b>,
    },
    { title: '预留库存', dataIndex: 'reserved', key: 'reserved', width: 120, render: (v: number | null) => v ?? '-' },
    {
      title: '阈值',
      key: 'threshold',
      width: 90,
      render: (_: unknown, row) => {
        const key = `${row.item_id}-${row.model_id ?? 'default'}`;
        return key in thresholdByKey ? thresholdByKey[key] : <span style={{ color: '#bfbfbf' }}>—</span>;
      },
    },
    {
      title: '低库存',
      key: 'low',
      width: 100,
      render: (_: unknown, row) => {
        const key = `${row.item_id}-${row.model_id ?? 'default'}`;
        return key in thresholdByKey ? <Tag color="red">低库存</Tag> : <span style={{ color: '#bfbfbf' }}>—</span>;
      },
    },
    { title: '最后同步', dataIndex: 'last_sync_at', key: 'last_sync_at', width: 175, render: (v: string | null) => fmtIso(v) },
    { title: '操作', key: 'op', width: 90, render: (_: unknown, row) => <a onClick={() => openDetail(row.item_id)}>详情</a> },
  ];

  const total = inventory.data?.page?.total_count ?? inventory.data?.items?.length ?? 0;
  const totalAvailable = (inventory.data?.items || []).reduce((sum, r) => sum + (r.available ?? 0), 0);

  return (
    <div>
      <PageHeader title="库存管理" sub="库存只读列表 / 搜索 / 筛选 / 分页 / 详情（可用 / 预留 / 最后同步）" extra={<DataSourceTag dataSource={dataSource} />} />
      <ReadOnlyAlert>
        <Typography.Text type="secondary">本页只读，数据来自同步引擎写入的本地镜像（含「最后同步」时间）。</Typography.Text>
      </ReadOnlyAlert>

      <Card size="small" style={{ marginBottom: 16 }}>
        <Space wrap align="center">
          <span>店铺</span>
          <Select
            style={{ width: 220 }}
            value={effectiveStoreId ?? undefined}
            placeholder={stores.loading ? '加载店铺…' : '选择店铺'}
            onChange={(v) => {
              setStoreId(v);
              setPage(1);
            }}
            options={(stores.data || []).map((s) => ({ value: s.id, label: `${s.name} (#${s.external_store_id})` }))}
            notFoundContent={stores.loading ? '加载中…' : '无店铺'}
          />
          <span>状态</span>
          <Select
            style={{ width: 170 }}
            value={status}
            onChange={(v) => {
              setStatus(v);
              setPage(1);
            }}
            options={STATUS_OPTIONS}
          />
          <Input
            style={{ width: 200 }}
            placeholder="按商品ID搜索"
            prefix={<SearchOutlined />}
            value={keywordInput}
            onChange={(e) => setKeywordInput(e.target.value)}
            onPressEnter={() => {
              setKeyword(keywordInput);
              setPage(1);
            }}
          />
          <Button
            type="primary"
            onClick={() => {
              setKeyword(keywordInput);
              setPage(1);
            }}
          >
            搜索
          </Button>
          <Statistic title="本页可用库存合计" value={totalAvailable} />
        </Space>
      </Card>

      <Card size="small" style={{ marginBottom: 16 }} title="低库存（阈值：店铺默认 + SKU 覆盖；未设/缺失不误判）">
        {lowStock.loading ? (
          <LoadingBlock tip="加载低库存统计…" />
        ) : lowStock.error ? (
          <ErrorBlock message={lowStock.error} onRetry={lowStock.reload} />
        ) : (
          <Space size="large" wrap align="center">
            <Statistic
              title="低库存"
              value={lowStock.data?.low_stock_count ?? '-'}
              suffix="项"
              valueStyle={{ color: lowStock.data?.low_stock_count ? '#cf1322' : undefined }}
            />
            <Statistic title="已评估" value={lowStock.data?.evaluated_count ?? '-'} suffix="项" />
            <Statistic title="未设阈值" value={lowStock.data?.no_threshold_count ?? '-'} suffix="项" />
            <Statistic title="库存缺失" value={lowStock.data?.no_available_count ?? '-'} suffix="项" />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              阈值来自后端；缺失≠0，未设阈值不判低（不误判）。
            </Typography.Text>
          </Space>
        )}
      </Card>

      <Card size="small" title={`库存列表${total ? `（共 ${total}）` : ''}`}>
        {stores.loading || inventory.loading ? (
          <LoadingBlock tip="加载库存…" />
        ) : stores.error ? (
          <ErrorBlock message={stores.error} onRetry={stores.reload} />
        ) : inventory.error ? (
          <ErrorBlock message={inventory.error} onRetry={inventory.reload} />
        ) : !inventory.data || inventory.data.items.length === 0 ? (
          <EmptyBlock description="暂无库存数据（可切换店铺、调整筛选，或先执行同步）" />
        ) : (
          <Table
            rowKey={(r) => `${r.item_id}-${r.model_id ?? 'default'}`}
            size="middle"
            columns={columns}
            dataSource={inventory.data.items}
            pagination={{
              current: page,
              pageSize,
              total,
              showSizeChanger: true,
              pageSizeOptions: [10, 20, 50],
              showTotal: (t) => `共 ${t} 条`,
              onChange: (p, ps) => {
                setPage(p);
                setPageSize(ps);
              },
            }}
          />
        )}
      </Card>

      <Drawer open={detailOpen} title={detail ? `库存详情 · ${detail.item_id}` : '库存详情'} width={460} onClose={() => setDetailOpen(false)}>
        {detailLoading ? (
          <LoadingBlock tip="加载库存详情…" />
        ) : detail ? (
          <Descriptions column={1} bordered size="small">
            <Descriptions.Item label="商品ID">{detail.item_id}</Descriptions.Item>
            <Descriptions.Item label="Model ID">{detail.model_id ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="商品状态">
              <Tag color={detail.item_status === 'NORMAL' ? 'green' : 'red'}>{detail.item_status || '-'}</Tag>
            </Descriptions.Item>
            <Descriptions.Item label="Model 状态">{detail.model_status || '-'}</Descriptions.Item>
            <Descriptions.Item label="可用库存">{detail.available ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="预留库存">{detail.reserved ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="最后同步">{fmtIso(detail.last_sync_at)}</Descriptions.Item>
          </Descriptions>
        ) : (
          <Typography.Text type="secondary">无详情</Typography.Text>
        )}
      </Drawer>
    </div>
  );
}
