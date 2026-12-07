import { useState } from 'react';
import { Button, Card, Descriptions, Drawer, Input, Select, Space, Statistic, Table, Tag, Typography, message } from 'antd';
import type { TableColumnsType } from 'antd';
import { SearchOutlined } from '@ant-design/icons';
import { useSession } from '../context/SessionContext';
import { useAsync } from '../hooks/useAsync';
import { getProduct, listProducts, listStores } from '../api/workbench';
import { getProductStats } from '../api/stats';
import { DataSourceTag, EmptyBlock, ErrorBlock, LoadingBlock, PageHeader, ReadOnlyAlert } from '../components/PageState';
import { fmtIso } from '../utils/format';
import type { ProductDetail, ProductRow } from '../types';

const STATUS_OPTIONS = [
  { value: 'ALL', label: '全部状态' },
  { value: 'NORMAL', label: 'NORMAL（正常）' },
  { value: 'BANNED', label: 'BANNED（已下架）' },
];

export default function Products() {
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
  const [detail, setDetail] = useState<ProductDetail | null>(null);

  const products = useAsync(
    () => {
      if (effectiveStoreId === null) return Promise.resolve({ items: [], page: { total_count: 0 } });
      return listProducts(session.api, effectiveStoreId, {
        offset: (page - 1) * pageSize,
        page_size: pageSize,
        keyword,
        item_status: status,
      });
    },
    [effectiveStoreId, page, pageSize, keyword, status, dataSource, session.orgEpoch, session.activeOrgRef],
  );

  // 商品统计（真实 API：/api/v1/stats/products）；用于页头概览指标。
  const productStats = useAsync(
    () => {
      if (effectiveStoreId === null) return Promise.resolve(null);
      return getProductStats(session.api, effectiveStoreId);
    },
    [effectiveStoreId, dataSource, session.orgEpoch, session.activeOrgRef],
  );

  const openDetail = async (itemId: number) => {
    if (effectiveStoreId === null) return;
    setDetailOpen(true);
    setDetailLoading(true);
    setDetail(null);
    try {
      const d = await getProduct(session.api, effectiveStoreId, itemId);
      setDetail(d);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '加载详情失败');
    } finally {
      setDetailLoading(false);
    }
  };

  const columns: TableColumnsType<ProductRow> = [
    { title: '商品ID', dataIndex: 'item_id', key: 'item_id', width: 150 },
    {
      title: '状态',
      dataIndex: 'item_status',
      key: 'item_status',
      width: 110,
      render: (v: string | null) => <Tag color={v === 'NORMAL' ? 'green' : v === 'BANNED' ? 'red' : 'default'}>{v || '-'}</Tag>,
    },
    { title: '名称', dataIndex: 'item_name', key: 'item_name', render: (v: string | null) => v || '-' },
    { title: '最后同步', dataIndex: 'synced_at', key: 'synced_at', width: 175, render: (v: string | null) => fmtIso(v) },
    { title: '操作', key: 'op', width: 90, render: (_: unknown, row) => <a onClick={() => openDetail(row.item_id)}>详情</a> },
  ];

  const total = products.data?.page?.total_count ?? products.data?.items?.length ?? 0;

  return (
    <div>
      <PageHeader title="商品管理" sub="商品只读列表 / 搜索 / 筛选 / 分页 / 详情（本地同步镜像）" extra={<DataSourceTag dataSource={dataSource} />} />
      <ReadOnlyAlert>
        <Typography.Text type="secondary">
          本页只读，数据来自 P2.9 同步引擎写入的**本地镜像**（含「最后同步」时间）。若列表为空，请先在“同步中心”页执行一次同步。
        </Typography.Text>
      </ReadOnlyAlert>

      <Card size="small" style={{ marginBottom: 16 }} title="商品统计（来自 /api/v1/stats/products）">
        {productStats.loading ? (
          <LoadingBlock tip="加载商品统计…" />
        ) : productStats.error ? (
          <ErrorBlock message={productStats.error} onRetry={productStats.reload} />
        ) : (
          <Space size="large" wrap align="center">
            <Statistic title="商品总数" value={productStats.data?.total ?? '-'} suffix="件" />
            <Statistic title="在架（未软删）" value={productStats.data?.active ?? '-'} suffix="件" />
            <Statistic title="软删" value={productStats.data?.soft_deleted ?? '-'} suffix="件" />
            <span>
              {Object.entries(productStats.data?.by_status || {}).map(([k, v]) => (
                <Tag key={k} color={k === 'NORMAL' ? 'green' : k === 'BANNED' ? 'red' : 'default'}>
                  {k}: {v}
                </Tag>
              ))}
            </span>
          </Space>
        )}
      </Card>

      <Card size="small" style={{ marginBottom: 16 }}>
        <Space wrap>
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
          <EmptyBlock description="暂无商品（可切换店铺、调整筛选，或先执行同步）" />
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

      <Drawer open={detailOpen} title={detail ? `商品详情 · ${detail.item_id}` : '商品详情'} width={520} onClose={() => setDetailOpen(false)}>
        {detailLoading ? (
          <LoadingBlock tip="加载详情…" />
        ) : detail ? (
          <>
            <Descriptions column={1} bordered size="small" style={{ marginBottom: 16 }}>
              <Descriptions.Item label="商品ID">{detail.item_id}</Descriptions.Item>
              <Descriptions.Item label="名称">{detail.item_name || '-'}</Descriptions.Item>
              <Descriptions.Item label="SKU">{detail.item_sku || '-'}</Descriptions.Item>
              <Descriptions.Item label="分类ID">{detail.category_id ?? '-'}</Descriptions.Item>
              <Descriptions.Item label="状态">
                <Tag color={detail.item_status === 'NORMAL' ? 'green' : 'red'}>{detail.item_status || '-'}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label="是否多规格">{detail.has_model ? '是' : '否'}</Descriptions.Item>
              <Descriptions.Item label="最后同步">{fmtIso(detail.synced_at)}</Descriptions.Item>
            </Descriptions>
            <Typography.Title level={5}>SKU / 规格</Typography.Title>
            <Table
              rowKey={(r) => String(r.model_id ?? r.model_sku)}
              size="small"
              pagination={false}
              dataSource={detail.skus || []}
              locale={{ emptyText: '无 SKU（单规格）' }}
              columns={[
                { title: 'Model ID', dataIndex: 'model_id', render: (v: number | null) => v ?? '-' },
                { title: 'Model SKU', dataIndex: 'model_sku', render: (v: string | null) => v || '-' },
                { title: '状态', dataIndex: 'model_status', render: (v: string | null) => v || '-' },
              ]}
            />
          </>
        ) : (
          <Typography.Text type="secondary">无详情</Typography.Text>
        )}
      </Drawer>
    </div>
  );
}
