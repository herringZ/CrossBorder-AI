import { useState } from 'react';
import {
  Button,
  Card,
  Descriptions,
  Drawer,
  Input,
  Select,
  Space,
  Statistic,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import type { TableColumnsType } from 'antd';
import { SearchOutlined } from '@ant-design/icons';
import { useSession } from '../context/SessionContext';
import { useAsync } from '../hooks/useAsync';
import { getInventory, listInventory, listStores } from '../api/workbench';
import {
  DataSourceTag,
  EmptyBlock,
  ErrorBlock,
  LoadingBlock,
  PageHeader,
  ReadOnlyAlert,
} from '../components/PageState';
import type { InventoryRow } from '../types';

const STATUS_OPTIONS = [
  { value: 'ALL', label: '全部状态' },
  { value: 'NORMAL', label: 'NORMAL（正常）' },
  { value: 'BANNED', label: 'BANNED（已下架）' },
];

export default function Inventory() {
  const session = useSession();
  const { activeOrgRef, dataSource, token, orgEpoch } = session;

  const stores = useAsync(
    () => listStores({ dataSource, token, orgRef: activeOrgRef || '' }),
    [activeOrgRef, dataSource, orgEpoch],
  );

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
      if (effectiveStoreId === null) {
        return Promise.resolve({ items: [], page: { total_count: 0, mock: true } });
      }
      return listInventory(
        { dataSource, token, orgRef: activeOrgRef || '' },
        effectiveStoreId,
        { offset: (page - 1) * pageSize, page_size: pageSize, keyword, item_status: status },
      );
    },
    [effectiveStoreId, page, pageSize, keyword, status, activeOrgRef, dataSource, orgEpoch],
  );

  const openDetail = async (itemId: number) => {
    if (effectiveStoreId === null) return;
    setDetailOpen(true);
    setDetailLoading(true);
    setDetail(null);
    try {
      const d = await getInventory({ dataSource, token, orgRef: activeOrgRef || '' }, effectiveStoreId, itemId);
      setDetail(d);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '加载库存详情失败');
    } finally {
      setDetailLoading(false);
    }
  };

  const columns: TableColumnsType<InventoryRow> = [
    { title: '商品ID', dataIndex: 'item_id', key: 'item_id', width: 140 },
    {
      title: '状态',
      dataIndex: 'item_status',
      key: 'item_status',
      width: 110,
      render: (v: string | null) => (
        <Tag color={v === 'NORMAL' ? 'green' : v === 'BANNED' ? 'red' : 'default'}>{v || '-'}</Tag>
      ),
    },
    {
      title: '可用库存',
      dataIndex: 'available',
      key: 'available',
      width: 120,
      render: (v: number | null) => <b style={{ color: (v ?? 0) <= 5 ? '#cf1322' : undefined }}>{v ?? '-'}</b>,
    },
    { title: '预留库存', dataIndex: 'reserved', key: 'reserved', width: 120, render: (v: number | null) => v ?? '-' },
    { title: '最后同步', dataIndex: 'last_sync_at', key: 'last_sync_at', width: 170, render: (v: string | null) => v || '-' },
    {
      title: '操作',
      key: 'op',
      width: 90,
      render: (_: unknown, row) => <a onClick={() => openDetail(row.item_id)}>详情</a>,
    },
  ];

  const total = inventory.data?.page?.total_count ?? inventory.data?.items?.length ?? 0;
  const totalAvailable = (inventory.data?.items || []).reduce((sum, r) => sum + (r.available ?? 0), 0);

  return (
    <div>
      <PageHeader title="库存管理" sub="库存只读列表 / 搜索 / 筛选 / 分页 / 详情（可用 / 预留 / 最后同步）" extra={<DataSourceTag dataSource={dataSource} />} />
      <ReadOnlyAlert />

      <Card size="small" style={{ marginBottom: 16 }}>
        <Space wrap align="center">
          <span>店铺</span>
          <Select
            style={{ width: 200 }}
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

      <Card size="small" title={`库存列表${total ? `（共 ${total}）` : ''}`}>
        {stores.loading || inventory.loading ? (
          <LoadingBlock tip="加载库存…" />
        ) : stores.error ? (
          <ErrorBlock message={stores.error} onRetry={stores.reload} />
        ) : inventory.error ? (
          <ErrorBlock message={inventory.error} onRetry={inventory.reload} />
        ) : !inventory.data || inventory.data.items.length === 0 ? (
          <EmptyBlock description="暂无库存数据（可尝试切换店铺或调整筛选）" />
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

      <Drawer
        open={detailOpen}
        title={detail ? `库存详情 · ${detail.item_id}` : '库存详情'}
        width={460}
        onClose={() => setDetailOpen(false)}
      >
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
            <Descriptions.Item label="最后同步">{detail.last_sync_at || '-'}</Descriptions.Item>
          </Descriptions>
        ) : (
          <Typography.Text type="secondary">无详情</Typography.Text>
        )}
      </Drawer>
    </div>
  );
}
