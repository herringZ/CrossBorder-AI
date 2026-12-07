import { useEffect, useState } from 'react';
import {
  Button,
  Card,
  Input,
  InputNumber,
  Select,
  Space,
  Switch,
  Table,
  Tabs,
  Tag,
  Typography,
  message,
} from 'antd';

type Any = any;

async function http(path: string, token: string, opts: { method?: string; body?: Any } = {}): Promise<Any> {
  const { method = 'GET', body } = opts;
  const r = await fetch(path, {
    method,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(body ? { 'Content-Type': 'application/json' } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await r.text();
  let j: Any;
  try {
    j = JSON.parse(text);
  } catch {
    j = text;
  }
  if (!r.ok) throw new Error(typeof j === 'string' ? j : JSON.stringify(j));
  return j;
}

const RES_OPTIONS = [
  { value: 'products', label: '商品 products' },
  { value: 'orders', label: '订单 orders' },
  { value: 'inventory', label: '库存 inventory' },
];

/** 定时任务：按店铺×资源配置定时同步（商品/订单/库存），可启停、设频率/范围、立即执行、看记录。 */
export default function SyncTasks() {
  const [token, setToken] = useState('');
  const [configs, setConfigs] = useState<Any[]>([]);
  const [jobs, setJobs] = useState<Any[]>([]);
  const [loading, setLoading] = useState(false);

  // 新增表单
  const [nStore, setNStore] = useState('1');
  const [nRes, setNRes] = useState('products');
  const [nInt, setNInt] = useState<number>(60);
  const [nScope, setNScope] = useState('{"page_size":50}');

  useEffect(() => {
    fetch('/api/_demo/token')
      .then((r) => r.json())
      .then((d) => setToken(d.token))
      .catch(() => undefined);
  }, []);

  const load = async (t: string) => {
    if (!t) return;
    setLoading(true);
    try {
      const c = await http('/api/v1/sync/configs', t);
      setConfigs(c.items || []);
      const j = await http('/api/v1/sync/jobs', t);
      setJobs(j.items || []);
    } catch (e: Any) {
      message.error('加载失败：' + String(e?.message || e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (token) load(token);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

  const toggle = async (c: Any, enabled: boolean) => {
    try {
      await http('/api/v1/sync/configs/' + c.id, token, { method: 'PATCH', body: { enabled } });
      message.success(enabled ? '已启用' : '已停用');
      load(token);
    } catch (e: Any) {
      message.error('更新失败：' + String(e?.message || e));
    }
  };

  const run = async (c: Any) => {
    try {
      const r = await http('/api/v1/sync/configs/' + c.id + '/run', token, { method: 'POST' });
      message.success(`执行成功：抓取 ${r.count} 条（${r.resource}）`);
      load(token);
    } catch (e: Any) {
      message.error('执行失败：' + String(e?.message || e));
    }
  };

  const create = async () => {
    let scope: Any;
    try {
      scope = JSON.parse(nScope || '{}');
    } catch {
      message.error('范围(scope) 不是合法 JSON');
      return;
    }
    try {
      await http('/api/v1/sync/configs', token, {
        method: 'POST',
        body: { store_id: Number(nStore), resource: nRes, enabled: true, interval_minutes: Number(nInt), scope },
      });
      message.success('已保存并启用');
      load(token);
    } catch (e: Any) {
      message.error('保存失败：' + String(e?.message || e));
    }
  };

  const cfgCols = [
    { title: '店铺', dataIndex: 'store_id', width: 70 },
    {
      title: '资源',
      dataIndex: 'resource',
      render: (v: string) => <Tag color="geekblue">{v}</Tag>,
    },
    {
      title: '启用',
      dataIndex: 'enabled',
      render: (v: boolean, c: Any) => <Switch checked={v} onChange={(e) => toggle(c, e)} />,
    },
    { title: '间隔(分)', dataIndex: 'interval_minutes', width: 90 },
    {
      title: '抓取范围',
      dataIndex: 'scope',
      render: (v: Any) => <code style={{ fontSize: 12 }}>{JSON.stringify(v ?? {})}</code>,
    },
    {
      title: '上次状态',
      dataIndex: 'last_status',
      render: (v: string) =>
        v ? <Tag color={v === 'succeeded' ? 'green' : 'red'}>{v}</Tag> : <Tag>未运行</Tag>,
    },
    { title: '条数', dataIndex: 'last_count', width: 70 },
    { title: '下次运行', dataIndex: 'next_run_at', render: (v: string) => v || '-' },
    {
      title: '操作',
      key: 'op',
      render: (_: Any, c: Any) => (
        <Button size="small" type="primary" onClick={() => run(c)}>
          立即执行
        </Button>
      ),
    },
  ];

  const jobCols = [
    { title: '#', dataIndex: 'id', width: 60 },
    { title: '店铺', dataIndex: 'store_id', width: 70 },
    { title: '资源', dataIndex: 'resource', render: (v: string) => <Tag>{v}</Tag> },
    {
      title: '状态',
      dataIndex: 'status',
      render: (v: string) => <Tag color={v === 'succeeded' ? 'green' : 'red'}>{v}</Tag>,
    },
    {
      title: '条数',
      dataIndex: 'stats',
      render: (v: Any) => (v && v.count !== undefined ? v.count : '-'),
    },
    { title: '开始', dataIndex: 'started_at' },
    { title: '结束', dataIndex: 'finished_at' },
    { title: '错误', dataIndex: 'error', render: (v: string) => v || '-' },
  ];

  return (
    <div>
      <Typography.Title level={4}>定时任务（按店铺同步 商品/订单/库存）</Typography.Title>
      <Typography.Paragraph type="secondary">
        按 <b>店铺 × 资源</b> 配置定时同步：可启停、设间隔与抓取范围、立即执行、查看同步记录。
        当前后端为 <b>Mock</b> 数据；真实 Shopee 需 Partner App + 店铺 OAuth。
      </Typography.Paragraph>

      <Card size="small" title="新增 / 更新同步配置" style={{ marginBottom: 16 }}>
        <Space wrap>
          <span>店铺ID</span>
          <Input style={{ width: 70 }} value={nStore} onChange={(e) => setNStore(e.target.value)} />
          <span>资源</span>
          <Select style={{ width: 170 }} value={nRes} onChange={setNRes} options={RES_OPTIONS} />
          <span>间隔(分)</span>
          <InputNumber min={1} max={1440} value={nInt} onChange={(v) => setNInt(Number(v || 60))} />
          <span>抓取范围(JSON)</span>
          <Input style={{ width: 240 }} value={nScope} onChange={(e) => setNScope(e.target.value)} />
          <Button type="primary" onClick={create}>
            保存并启用
          </Button>
        </Space>
      </Card>

      <Tabs
        items={[
          {
            key: 'cfg',
            label: `同步配置 (${configs.length})`,
            children: (
              <Table
                rowKey="id"
                size="small"
                loading={loading}
                columns={cfgCols}
                dataSource={configs}
                pagination={false}
              />
            ),
          },
          {
            key: 'jobs',
            label: `同步记录 (${jobs.length})`,
            children: (
              <Table rowKey="id" size="small" loading={loading} columns={jobCols} dataSource={jobs} pagination={false} />
            ),
          },
        ]}
      />
    </div>
  );
}
