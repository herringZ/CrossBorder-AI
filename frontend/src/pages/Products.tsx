import { useState } from 'react';
import {
  Button,
  Card,
  Descriptions,
  Drawer,
  Input,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import type { TableColumnsType } from 'antd';
import { SearchOutlined } from '@ant-design/icons';
import { useSession } from '../context/SessionContext';
import { useAsync } from '../hooks/useAsync';
import { getProduct, listProducts, listStores } from '../api/workbench';
import {
  DataSourceTag,
  EmptyBlock,
  ErrorBlock,
  LoadingBlock,
  PageHeader,
  ReadOnlyAlert,
} from '../components/PageState';
import type { ProductDetail, ProductRow } from '../types';

const STATUS_OPTIONS = [
  { value: 'ALL', label: '全部状态' },
  { value: 'NORMAL', label: 'NORMAL（正常）' },
  { value: 'BANNED', label: 'BANNED（已下架）' },
];

function fmtTime(epochSeconds?: number | null): string {
  if (!epochSeconds) return '-';
  const d = new Date(epochSeconds * 1000);
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

export default function Products() {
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
  const [detail, setDetail] = useState<ProductDetail | null>(null);

  const products = useAsync(
    () => {
      if (effectiveStoreId === null) {
        return Promise.resolve({ items: [], page: { total_count: 0, mock: true } });
      }
      return listProducts(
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
      const d = await getProduct({ dataSource, token, orgRef: activeOrgRef || '' }, effectiveStoreId, itemId);
      setDetail(d);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '加载详情失败');
    } finally {
      setDetailLoading(false);
    }
  };

  const columns: TableColumnsType<ProductRow> = [
    { title: '商品ID', dataIndex: 'item_id', key: 'item_id', width: 140 },
    {
      title: '状态',
      dataIndex: 'item_status',
      key: 'item_status',
      width: 110,
      render: (v: string) => <Tag color={v === 'NORMAL' ? 'green' : v === 'BANNED' ? 'red' : 'default'}>{v}</Tag>,
    },
    { title: '名称', dataIndex: 'item_name', key: 'item_name', render: (v: string | null) => v || '-' },
    {
      title: '更新时间',
      dataIndex: 'update_time',
      key: 'update_time',
      width: 170,
      render: (v: number | null) => fmtTime(v),
    },
    {
      title: '操作',
      key: 'op',
      width: 90,
      render: (_: unknown, row) => (
        <a onClick={() => openDetail(row.item_id)}>详情</a>
      ),
    },
  ];

  const total = products.data?.page?.total_count ?? products.data?.items?.length ?? 0;

  return (
    <div>
      <PageHeader title="商品管理" sub="商品只读列表 / 搜索 / 筛选 / 分页 / 详情" extra={<DataSourceTag dataSource={dataSource} />} />
      <ReadOnlyAlert />

      <Card size="small" style={{ marginBottom: 16 }}>
        <Space wrap>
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
            style={{ width: 240 }}
            placeholder="按名称或商品ID搜索"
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
        </Space>
      </Card>

      <Card size="small" title={`商品列表${total ? `（共 ${total}）` : ''}`}>
        {stores.loading || products.loading ? (
          <LoadingBlock tip="加载商品…" />
        ) : stores.error ? (
          <ErrorBlock message={stores.error} onRetry={stores.reload} />
        ) : products.error ? (
          <ErrorBlock message={products.error} onRetry={products.reload} />
        ) : !products.data || products.data.items.length === 0 ? (
          <EmptyBlock description="暂无商品（可尝试切换店铺或调整筛选）" />
        ) : (
          <Table
            rowKey="item_id"
            size="middle"
            columns={columns}
            dataSource={products.data.items}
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
        title={detail ? `商品详情 · ${detail.item_id}` : '商品详情'}
        width={520}
        onClose={() => setDetailOpen(false)}
      >
        {detailLoading ? (
          <LoadingBlock tip="加载详情…" />
        ) : detail ? (
          <Descriptions column={1} bordered size="small">
            <Descriptions.Item label="商品ID">{detail.item_id}</Descriptions.Item>
            <Descriptions.Item label="名称">{detail.item_name || '-'}</Descriptions.Item>
            <Descriptions.Item label="SKU">{detail.item_sku || '-'}</Descriptions.Item>
            <Descriptions.Item label="分类ID">{detail.category_id ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="状态">
              <Tag color={detail.item_status === 'NORMAL' ? 'green' : 'red'}>{detail.item_status}</Tag>
            </Descriptions.Item>
            <Descriptions.Item label="价格">
              {(detail.price_info || []).length
                ? (detail.price_info || [])
                    .map((p) => `${p.currency || ''} ${p.current_price ?? p.original_price ?? '-'}`)
                    .join(' / ')
                : '-'}
            </Descriptions.Item>
            <Descriptions.Item label="重量">{detail.weight || '-'}</Descriptions.Item>
            <Descriptions.Item label="是否多规格">{detail.has_model ? '是' : '否'}</Descriptions.Item>
            <Descriptions.Item label="可用库存">
              {detail.stock_info_v2?.summary_info?.total_available_stock ?? '-'}
            </Descriptions.Item>
            <Descriptions.Item label="预留库存">
              {detail.stock_info_v2?.summary_info?.total_reserved_stock ?? '-'}
            </Descriptions.Item>
          </Descriptions>
        ) : (
          <Typography.Text type="secondary">无详情</Typography.Text>
        )}
      </Drawer>
    </div>
  );
}
