import { useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Drawer,
  Form,
  Input,
  Modal,
  Popconfirm,
  Radio,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
  message,
} from 'antd';
import type { TableColumnsType } from 'antd';
import {
  ApiOutlined,
  DeleteOutlined,
  EditOutlined,
  ExperimentOutlined,
  PlusOutlined,
  SafetyOutlined,
} from '@ant-design/icons';
import { useSession } from '../context/SessionContext';
import { useAsync } from '../hooks/useAsync';
import { createStore, listStores, testConnection, unbindStore, updateStore } from '../api/workbench';
import { DataSourceTag, EmptyBlock, ErrorBlock, LoadingBlock, PageHeader } from '../components/PageState';
import type { ShopType, StoreFormValues, StoreStatus, WorkbenchStore } from '../types';

const statusMeta: Record<StoreStatus, { color: string; text: string }> = {
  AUTHORIZED: { color: 'green', text: '授权有效' },
  AUTHORIZING: { color: 'processing', text: '授权中' },
  UNAUTHORIZED: { color: 'red', text: '未授权' },
  EXPIRED: { color: 'orange', text: '已过期' },
};

const shopTypeMeta: Record<ShopType, { color: string; text: string }> = {
  LOCAL: { color: 'blue', text: '本土店 (Local)' },
  CB: { color: 'geekblue', text: '跨境店 (CB)' },
};

export default function Stores() {
  const session = useSession();
  const { activeOrgRef, dataSource, token, role, orgEpoch } = session;
  const canManage = role === 'owner' || role === 'admin';

  const stores = useAsync(
    () => listStores({ dataSource, token, orgRef: activeOrgRef || '' }),
    [activeOrgRef, dataSource, orgEpoch],
  );

  const [form] = Form.useForm<StoreFormValues>();
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<WorkbenchStore | null>(null);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string; latency_ms: number } | null>(null);
  const [detail, setDetail] = useState<WorkbenchStore | null>(null);

  const openCreate = () => {
    setEditing(null);
    setTestResult(null);
    form.resetFields();
    form.setFieldsValue({ platform: 'Shopee', shop_type: 'LOCAL', credential: '' });
    setModalOpen(true);
  };

  const openEdit = (store: WorkbenchStore) => {
    setEditing(store);
    setTestResult(null);
    form.resetFields();
    form.setFieldsValue({
      name: store.name,
      platform: store.platform,
      shop_type: store.shop_type,
      external_store_id: store.external_store_id,
      region: store.region,
      credential: '',
    });
    setModalOpen(true);
  };

  const onTest = async () => {
    const values = form.getFieldsValue();
    setTesting(true);
    try {
      const r = await testConnection({
        external_store_id: values.external_store_id || '',
        credential: values.credential || '',
      });
      setTestResult(r);
      if (r.ok) message.success(r.message);
      else message.warning(r.message);
    } finally {
      setTesting(false);
    }
  };

  const onSubmit = async (values: StoreFormValues) => {
    setSaving(true);
    try {
      // 注意：credential 仅用于测试连接，**不随提交保存/发送**，不落库、不入日志。
      const payload: StoreFormValues = {
        name: values.name,
        platform: values.platform,
        shop_type: values.shop_type,
        external_store_id: values.external_store_id,
        region: values.region,
      };
      if (editing) {
        await updateStore({ dataSource, token, orgRef: activeOrgRef || '' }, editing.id, payload);
        message.success('店铺已更新');
      } else {
        await createStore({ dataSource, token, orgRef: activeOrgRef || '' }, payload);
        message.success('店铺已创建（Mock，状态：授权中）');
      }
      setModalOpen(false);
      stores.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '保存失败');
    } finally {
      setSaving(false);
    }
  };

  const onUnbind = async (store: WorkbenchStore) => {
    try {
      await unbindStore({ dataSource, token, orgRef: activeOrgRef || '' }, store.id);
      message.success(`已解绑「${store.name}」`);
      stores.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '解绑失败');
    }
  };

  const actionButtons = (row: WorkbenchStore) =>
    canManage ? (
      <Space>
        <Button size="small" icon={<EditOutlined />} onClick={() => openEdit(row)}>
          更新
        </Button>
        <Popconfirm
          title="解绑店铺"
          description="解绑将撤销该店铺凭证并置为未授权状态（Mock 演示）。"
          okText="确认解绑"
          cancelText="取消"
          onConfirm={() => onUnbind(row)}
        >
          <Button size="small" danger icon={<DeleteOutlined />}>
            解绑
          </Button>
        </Popconfirm>
        <Button size="small" type="link" onClick={() => setDetail(row)}>
          详情
        </Button>
      </Space>
    ) : (
      <Tooltip title="需要 owner / admin 权限">
        <Space>
          <Button size="small" icon={<EditOutlined />} disabled>
            更新
          </Button>
          <Button size="small" danger icon={<DeleteOutlined />} disabled>
            解绑
          </Button>
          <Button size="small" type="link" onClick={() => setDetail(row)}>
            详情
          </Button>
        </Space>
      </Tooltip>
    );

  const columns: TableColumnsType<WorkbenchStore> = [
    {
      title: '店铺',
      dataIndex: 'name',
      key: 'name',
      render: (text: string, row) => <a onClick={() => setDetail(row)}>{text}</a>,
    },
    { title: '平台', dataIndex: 'platform', key: 'platform', width: 90 },
    {
      title: '类型',
      dataIndex: 'shop_type',
      key: 'shop_type',
      width: 140,
      render: (t: ShopType) => <Tag color={shopTypeMeta[t].color}>{shopTypeMeta[t].text}</Tag>,
    },
    { title: 'Shop ID', dataIndex: 'external_store_id', key: 'external_store_id', width: 120 },
    { title: '站点', dataIndex: 'region', key: 'region', width: 130 },
    {
      title: '授权状态',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      render: (s: StoreStatus) => <Tag color={statusMeta[s].color}>{statusMeta[s].text}</Tag>,
    },
    { title: '最近同步', dataIndex: 'last_sync_at', key: 'last_sync_at', width: 160, render: (v: string | null) => v || '-' },
    { title: '操作', key: 'actions', width: 260, render: (_: unknown, row) => actionButtons(row) },
  ];

  return (
    <div>
      <PageHeader
        title="店铺管理"
        sub="Shopee 店铺授权、类型（本土/跨境）、凭证安全输入与健康状态"
        extra={<DataSourceTag dataSource={dataSource} />}
      />

      <Alert
        type="warning"
        showIcon
        icon={<SafetyOutlined />}
        style={{ marginBottom: 16 }}
        message="凭证安全边界"
        description="Shopee 凭证由服务端加密保存，前端不展示、不持久化明文；表单中的凭证输入仅用于“测试连接”演示，不落库、不写入 LocalStorage、不记录日志（对应工程约束 4）。"
      />

      {!canManage && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message={`当前角色（${role ?? '-'}）无店铺管理权限，仅可查看`}
          description="新增 / 更新 / 解绑需 owner 或 admin 角色。可切换到有权限的组织体验管理操作。"
        />
      )}

      <Card
        size="small"
        title={`店铺列表${stores.data ? `（${stores.data.length}）` : ''}`}
        extra={
          <Space>
            {dataSource === 'mock' ? (
              <Tag icon={<ExperimentOutlined />} color="gold">
                Mock 数据
              </Tag>
            ) : null}
            <Tooltip title={canManage ? '' : '需要 owner / admin 权限'}>
              <Button type="primary" icon={<PlusOutlined />} onClick={openCreate} disabled={!canManage}>
                新增店铺
              </Button>
            </Tooltip>
          </Space>
        }
      >
        {stores.loading ? (
          <LoadingBlock tip="加载店铺…" />
        ) : stores.error ? (
          <ErrorBlock message={stores.error} onRetry={stores.reload} />
        ) : !stores.data || stores.data.length === 0 ? (
          <EmptyBlock description="当前组织暂无店铺" />
        ) : (
          <Table rowKey="id" size="middle" columns={columns} dataSource={stores.data} pagination={false} />
        )}
      </Card>

      {/* 新增 / 更新店铺 */}
      <Modal
        open={modalOpen}
        title={editing ? `更新店铺 · ${editing.name}` : '新增店铺'}
        onCancel={() => setModalOpen(false)}
        onOk={() => form.submit()}
        okText={editing ? '保存' : '创建'}
        confirmLoading={saving}
        destroyOnClose
      >
        <Form form={form} layout="vertical" onFinish={onSubmit} requiredMark={false}>
          <Form.Item label="店铺名称" name="name" rules={[{ required: true, message: '请输入店铺名称' }]}>
            <Input maxLength={60} placeholder="例如：SG 旗舰店" />
          </Form.Item>
          <Form.Item label="平台" name="platform" rules={[{ required: true }]}>
            <Select
              options={[{ value: 'Shopee', label: 'Shopee' }]}
              disabled
            />
          </Form.Item>
          <Form.Item label="店铺类型" name="shop_type" rules={[{ required: true }]}>
            <Radio.Group>
              <Radio.Button value="LOCAL">本土店 (Local)</Radio.Button>
              <Radio.Button value="CB">跨境店 (CB)</Radio.Button>
            </Radio.Group>
          </Form.Item>
          <Form.Item
            label="Shop ID"
            name="external_store_id"
            rules={[{ required: true, message: '请输入 Shop ID' }]}
          >
            <Input placeholder="例如：218001" />
          </Form.Item>
          <Form.Item label="站点 / 区域" name="region" rules={[{ required: true, message: '请输入站点' }]}>
            <Input placeholder="例如：新加坡 SG" />
          </Form.Item>
          <Form.Item
            label={editing ? '凭证（更新留空则不修改，仅用于测试连接）' : '录入凭证（仅用于测试连接，不保存）'}
            name="credential"
            extra="凭证不会被保存或写日志；真实授权由后端 OAuth 完成（本原型演示安全输入）。"
          >
            <Input.Password
              placeholder="粘贴 Access Token / 授权凭证（演示用）"
              autoComplete="new-password"
            />
          </Form.Item>
          <Space wrap>
            <Button icon={<ApiOutlined />} loading={testing} onClick={onTest}>
              测试连接
            </Button>
            {testResult ? (
              <Tag color={testResult.ok ? 'green' : 'red'}>
                {testResult.ok ? '连接成功' : '连接失败'} · {testResult.latency_ms}ms
              </Tag>
            ) : null}
          </Space>
          {testResult ? (
            <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0, fontSize: 12 }}>
              {testResult.message}
            </Typography.Paragraph>
          ) : null}
        </Form>
      </Modal>

      {/* 店铺详情 */}
      <Drawer
        open={detail !== null}
        title={detail ? detail.name : '店铺详情'}
        width={420}
        onClose={() => setDetail(null)}
      >
        {detail && (
          <Descriptions column={1} bordered size="small">
            <Descriptions.Item label="平台">{detail.platform}</Descriptions.Item>
            <Descriptions.Item label="类型">
              <Tag color={shopTypeMeta[detail.shop_type].color}>{shopTypeMeta[detail.shop_type].text}</Tag>
            </Descriptions.Item>
            <Descriptions.Item label="Shop ID">{detail.external_store_id}</Descriptions.Item>
            <Descriptions.Item label="站点">{detail.region}</Descriptions.Item>
            <Descriptions.Item label="授权状态">
              <Tag color={statusMeta[detail.status].color}>{statusMeta[detail.status].text}</Tag>
            </Descriptions.Item>
            <Descriptions.Item label="最近同步">{detail.last_sync_at || '-'}</Descriptions.Item>
            <Descriptions.Item label="凭证存储">
              {detail.credential_masked ? `服务端加密保存（${detail.credential_masked}）` : '未授权 / 未保存'}
            </Descriptions.Item>
          </Descriptions>
        )}
      </Drawer>
    </div>
  );
}
