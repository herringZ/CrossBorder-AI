import { useState } from 'react';
import {
  Card,
  DatePicker,
  Descriptions,
  Drawer,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import type { TableColumnsType } from 'antd';
import dayjs from 'dayjs';
import type { Dayjs } from 'dayjs';
import { useSession } from '../context/SessionContext';
import { useAsync } from '../hooks/useAsync';
import { getOrder, listOrders, listStores } from '../api/workbench';
import {
  DataSourceTag,
  EmptyBlock,
  ErrorBlock,
  LoadingBlock,
  PageHeader,
  ReadOnlyAlert,
} from '../components/PageState';
import type { OrderDetail, OrderItem, OrderRow } from '../types';

const { RangePicker } = DatePicker;

const STATUS_OPTIONS = [
  { value: 'ALL', label: '全部状态' },
  { value: 'READY_TO_SHIP', label: 'READY_TO_SHIP' },
  { value: 'SHIPPED', label: 'SHIPPED' },
  { value: 'TO_CONFIRM_RECEIVE', label: 'TO_CONFIRM_RECEIVE' },
  { value: 'COMPLETED', label: 'COMPLETED' },
  { value: 'CANCELLED', label: 'CANCELLED' },
];

/** 订单时间窗上限（天）：Adapter 约束 ≤15 天。 */
const MAX_RANGE_DAYS = 15;

function fmtTime(epochSeconds?: number | null): string {
  if (!epochSeconds) return '-';
  const d = new Date(epochSeconds * 1000);
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

const itemColumns: TableColumnsType<OrderItem> = [
  { title: '商品ID', dataIndex: 'item_id', key: 'item_id', width: 110 },
  { title: '商品名称', dataIndex: 'item_name', key: 'item_name' },
  { title: 'Model SKU', dataIndex: 'model_sku', key: 'model_sku', width: 130 },
  { title: '数量', dataIndex: 'quantity_purchased', key: 'quantity_purchased', width: 80 },
];

export default function Orders() {
  const session = useSession();
  const { activeOrgRef, dataSource, token, orgEpoch } = session;

  const stores = useAsync(
    () => listStores({ dataSource, token, orgRef: activeOrgRef || '' }),
    [activeOrgRef, dataSource, orgEpoch],
  );

  const [storeId, setStoreId] = useState<number | null>(null);
  const effectiveStoreId = storeId ?? stores.data?.[0]?.id ?? null;

  const [status, setStatus] = useState('ALL');
  const [range, setRange] = useState<[Dayjs, Dayjs]>([dayjs().subtract(7, 'day'), dayjs()]);
  const rangeKey = `${range[0].valueOf()}-${range[1].valueOf()}`;

  const orders = useAsync(
    () => {
      if (effectiveStoreId === null) {
        return Promise.resolve({ items: [], page: { total_count: 0, mock: true } });
      }
      return listOrders(
        { dataSource, token, orgRef: activeOrgRef || '' },
        effectiveStoreId,
        {
          page_size: 100,
          order_status: status,
          time_from: range[0].startOf('day').unix(),
          time_to: range[1].endOf('day').unix(),
        },
      );
    },
    [effectiveStoreId, status, rangeKey, activeOrgRef, dataSource, orgEpoch],
  );

  const [detailOpen, setDetailOpen] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detail, setDetail] = useState<OrderDetail | null>(null);

  const openDetail = async (orderSn: string) => {
    if (effectiveStoreId === null) return;
    setDetailOpen(true);
    setDetailLoading(true);
    setDetail(null);
    try {
      const d = await getOrder({ dataSource, token, orgRef: activeOrgRef || '' }, effectiveStoreId, orderSn);
      setDetail(d);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '加载订单详情失败');
    } finally {
      setDetailLoading(false);
    }
  };

  const onRangeChange = (dates: [Dayjs | null, Dayjs | null] | null) => {
    if (!dates || !dates[0] || !dates[1]) {
      setRange([dayjs().subtract(7, 'day'), dayjs()]);
      return;
    }
    const days = dates[1].diff(dates[0], 'day');
    if (days > MAX_RANGE_DAYS) {
      message.error(`订单查询时间窗不得超过 ${MAX_RANGE_DAYS} 天（当前 ${days} 天）`);
      return;
    }
    setRange([dates[0], dates[1]]);
  };

  const columns: TableColumnsType<OrderRow> = [
    { title: '订单号', dataIndex: 'order_sn', key: 'order_sn', width: 200 },
    {
      title: '状态',
      dataIndex: 'order_status',
      key: 'order_status',
      width: 180,
      render: (v: string) => <Tag color={v === 'COMPLETED' ? 'green' : v === 'CANCELLED' ? 'red' : 'blue'}>{v}</Tag>,
    },
    {
      title: '下单时间',
      dataIndex: 'create_time',
      key: 'create_time',
      width: 170,
      render: (v: number | null | undefined) => fmtTime(v),
    },
    {
      title: '金额',
      key: 'amount',
      width: 130,
      render: (_: unknown, row) =>
        row.total_amount != null ? `${row.currency || ''} ${row.total_amount}` : '-',
    },
    {
      title: '买家（脱敏）',
      dataIndex: 'buyer_masked',
      key: 'buyer_masked',
      width: 130,
      render: (v: string | null | undefined) => v || '***',
    },
    {
      title: '操作',
      key: 'op',
      width: 90,
      render: (_: unknown, row) => <a onClick={() => openDetail(row.order_sn)}>详情</a>,
    },
  ];

  return (
    <div>
      <PageHeader
        title="订单管理"
        sub="订单只读列表 / 搜索 / 筛选 / 分页 / 详情（买家 PII 默认脱敏）"
        extra={<DataSourceTag dataSource={dataSource} />}
      />
      <ReadOnlyAlert>
        <Typography.Text type="secondary">
          本页只读；订单时间窗遵循 Adapter ≤{MAX_RANGE_DAYS} 天限制；买家/收件人 PII 默认脱敏，前端不展示明文。
        </Typography.Text>
      </ReadOnlyAlert>

      <Card size="small" style={{ marginBottom: 16 }}>
        <Space wrap>
          <span>店铺</span>
          <Select
            style={{ width: 200 }}
            value={effectiveStoreId ?? undefined}
            placeholder={stores.loading ? '加载店铺…' : '选择店铺'}
            onChange={(v) => setStoreId(v)}
            options={(stores.data || []).map((s) => ({ value: s.id, label: `${s.name} (#${s.external_store_id})` }))}
            notFoundContent={stores.loading ? '加载中…' : '无店铺'}
          />
          <span>状态</span>
          <Select style={{ width: 200 }} value={status} onChange={setStatus} options={STATUS_OPTIONS} />
          <span>时间窗（≤{MAX_RANGE_DAYS} 天）</span>
          <RangePicker value={range} onChange={onRangeChange} allowClear={false} />
        </Space>
      </Card>

      <Card size="small" title={`订单列表${orders.data ? `（共 ${orders.data.items.length}）` : ''}`}>
        {stores.loading || orders.loading ? (
          <LoadingBlock tip="加载订单…" />
        ) : stores.error ? (
          <ErrorBlock message={stores.error} onRetry={stores.reload} />
        ) : orders.error ? (
          <ErrorBlock message={orders.error} onRetry={orders.reload} />
        ) : !orders.data || orders.data.items.length === 0 ? (
          <EmptyBlock description="该时间窗内暂无订单（可调整筛选）" />
        ) : (
          <Table
            rowKey="order_sn"
            size="middle"
            columns={columns}
            dataSource={orders.data.items}
            pagination={{ pageSize: 10, showSizeChanger: true, pageSizeOptions: [10, 20, 50] }}
          />
        )}
      </Card>

      <Drawer
        open={detailOpen}
        title={detail ? `订单详情 · ${detail.order_sn}` : '订单详情'}
        width={560}
        onClose={() => setDetailOpen(false)}
      >
        {detailLoading ? (
          <LoadingBlock tip="加载订单详情…" />
        ) : detail ? (
          <>
            <Descriptions column={1} bordered size="small" style={{ marginBottom: 16 }}>
              <Descriptions.Item label="订单号">{detail.order_sn}</Descriptions.Item>
              <Descriptions.Item label="状态">
                <Tag color="blue">{detail.order_status}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label="金额">
                {detail.total_amount != null ? `${detail.currency || ''} ${detail.total_amount}` : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="下单时间">{fmtTime(detail.create_time)}</Descriptions.Item>
              <Descriptions.Item label="更新时间">{fmtTime(detail.update_time)}</Descriptions.Item>
            </Descriptions>

            <Typography.Title level={5}>商品明细</Typography.Title>
            <Table
              rowKey={(r) => `${r.item_id}-${r.model_sku}`}
              size="small"
              columns={itemColumns}
              dataSource={detail.item_list || []}
              pagination={false}
            />

            <Typography.Title level={5} style={{ marginTop: 16 }}>
              收件信息（PII 默认脱敏）
            </Typography.Title>
            <Descriptions column={1} bordered size="small">
              <Descriptions.Item label="收件人">{detail.recipient_address?.name || '**'}</Descriptions.Item>
              <Descriptions.Item label="电话">{detail.recipient_address?.phone || '**'}</Descriptions.Item>
              <Descriptions.Item label="地址">{detail.recipient_address?.full_address || '**'}</Descriptions.Item>
              <Descriptions.Item label="脱敏状态">
                {detail.recipient_address?.masked ? <Tag color="green">已脱敏</Tag> : <Tag color="red">未脱敏</Tag>}
              </Descriptions.Item>
            </Descriptions>
          </>
        ) : (
          <Typography.Text type="secondary">无详情</Typography.Text>
        )}
      </Drawer>
    </div>
  );
}
