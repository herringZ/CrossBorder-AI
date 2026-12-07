import { useEffect, useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Col,
  Input,
  Row,
  Space,
  Statistic,
  Table,
  Tabs,
  Tag,
  Typography,
  message,
} from 'antd';

type Any = any;

async function get(path: string, token: string): Promise<Any> {
  const r = await fetch(path, { headers: { Authorization: `Bearer ${token}` } });
  const text = await r.text();
  let body: Any;
  try {
    body = JSON.parse(text);
  } catch {
    body = text;
  }
  if (!r.ok) {
    throw new Error(`HTTP ${r.status}: ${typeof body === 'string' ? body : JSON.stringify(body)}`);
  }
  return body;
}

/**
 * 数据浏览（接线 Demo）：输入「授权 Token」+ 店铺ID → 调用后端只读业务 API
 * （/api/v1/stores/{id}/products|orders|inventory）并展示。
 * 后端当前为 Mock 数据（真实 Shopee 需 Partner App + 店铺 OAuth）。
 */
export default function DataExplorer() {
  const [token, setToken] = useState('');
  const [storeId, setStoreId] = useState('1');
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [products, setProducts] = useState<Any[]>([]);
  const [orders, setOrders] = useState<Any[]>([]);
  const [inventory, setInventory] = useState<Any | null>(null);

  useEffect(() => {
    // 预填演示授权（用户也可手动改成自己的授权 Token）
    fetch('/api/_demo/token')
      .then((r) => r.json())
      .then((d) => setToken(d.token))
      .catch(() => undefined);
  }, []);

  const load = async () => {
    setLoading(true);
    setErr(null);
    try {
      const sid = storeId.trim() || '1';
      const p = await get(`/api/v1/stores/${sid}/products?page_size=10`, token);
      const o = await get(`/api/v1/stores/${sid}/orders?page_size=10`, token);
      const inv = await get(`/api/v1/stores/${sid}/inventory/111`, token);
      setProducts(p.items || []);
      setOrders(o.items || []);
      setInventory(inv);
      message.success('加载完成（Mock 数据）');
    } catch (e: Any) {
      setErr(String(e?.message || e));
      message.error('加载失败');
    } finally {
      setLoading(false);
    }
  };

  const productCols = [
    { title: '商品ID', dataIndex: 'item_id' },
    { title: '状态', dataIndex: 'item_status', render: (v: string) => <Tag color="green">{v}</Tag> },
    { title: '名称', dataIndex: 'item_name', render: (v: string) => v || '-' },
    { title: '更新时间', dataIndex: 'update_time' },
  ];
  const orderCols = [
    { title: '订单号', dataIndex: 'order_sn' },
    { title: '状态', dataIndex: 'order_status', render: (v: string) => <Tag color="blue">{v}</Tag> },
  ];
  const invCols = [
    { title: '商品ID', dataIndex: 'item_id' },
    { title: '状态', dataIndex: 'item_status' },
    { title: '可用库存', dataIndex: 'available' },
    { title: '预留库存', dataIndex: 'reserved' },
  ];

  return (
    <div>
      <Typography.Title level={4}>数据浏览（接线 Demo）</Typography.Title>
      <Typography.Paragraph type="secondary">
        输入「授权 Token」并选择店铺 → 加载 商品 / 订单 / 库存。当前后端为 <b>Mock 数据</b>
        （真实 Shopee 需 Partner App + 店铺 OAuth 授权）。
      </Typography.Paragraph>

      <Card size="small" style={{ marginBottom: 16 }}>
        <Space wrap>
          <span>授权 Token：</span>
          <Input
            style={{ width: 520 }}
            value={token}
            onChange={(e) => setToken(e.target.value)}
            placeholder="Bearer Token（已预填演示授权，可替换）"
          />
          <span>店铺ID：</span>
          <Input style={{ width: 80 }} value={storeId} onChange={(e) => setStoreId(e.target.value)} />
          <Button type="primary" loading={loading} onClick={load}>
            连接并加载数据
          </Button>
        </Space>
        {err && (
          <Alert style={{ marginTop: 12 }} type="error" showIcon message="加载失败" description={err} />
        )}
      </Card>

      <Row gutter={16}>
        <Col span={8}>
          <Card>
            <Statistic title="商品数" value={products.length} />
          </Card>
        </Col>
        <Col span={8}>
          <Card>
            <Statistic title="订单数" value={orders.length} />
          </Card>
        </Col>
        <Col span={8}>
          <Card>
            <Statistic title="库存(item111) 可用" value={(inventory?.available as number) ?? '-'} />
          </Card>
        </Col>
      </Row>

      <Tabs
        style={{ marginTop: 16 }}
        items={[
          {
            key: 'p',
            label: `商品 (${products.length})`,
            children: (
              <Table rowKey="item_id" size="small" columns={productCols} dataSource={products} pagination={false} />
            ),
          },
          {
            key: 'o',
            label: `订单 (${orders.length})`,
            children: (
              <Table rowKey="order_sn" size="small" columns={orderCols} dataSource={orders} pagination={false} />
            ),
          },
          {
            key: 'i',
            label: '库存',
            children: inventory ? (
              <Table rowKey="item_id" size="small" columns={invCols} dataSource={[inventory]} pagination={false} />
            ) : (
              <Typography.Text type="secondary">点“连接并加载数据”后显示</Typography.Text>
            ),
          },
        ]}
      />
    </div>
  );
}
