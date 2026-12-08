import { useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Drawer,
  Form,
  Input,
  InputNumber,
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
  LinkOutlined,
  PlusOutlined,
  ReloadOutlined,
  SafetyOutlined,
  SyncOutlined,
} from '@ant-design/icons';
import { useSession } from '../context/SessionContext';
import { useAsync } from '../hooks/useAsync';
import {
  createStoreMock,
  getCredentialExpiry,
  getCredentialStatus,
  getStoreAuthorization,
  listStores,
  oauthAuthorize,
  reauthStore,
  testConnection,
  unbindStore,
  updateStoreMock,
  upsertCredentials,
} from '../api/workbench';
import { DataSourceTag, EmptyBlock, ErrorBlock, LoadingBlock, PageHeader } from '../components/PageState';
import { fmtIso } from '../utils/format';
import type {
  ConnectionTestResult,
  CredentialExpiry,
  CredentialStatus,
  ShopType,
  StoreFormValues,
  StoreStatus,
  WorkbenchStore,
} from '../types';

const statusMeta: Record<string, { color: string; text: string }> = {
  authorized: { color: 'green', text: '授权有效' },
  authorizing: { color: 'processing', text: '授权中' },
  unauthorized: { color: 'red', text: '未授权' },
  expired: { color: 'orange', text: '已过期' },
  revoked: { color: 'red', text: '已撤销' },
  active: { color: 'green', text: '启用' },
  inactive: { color: 'default', text: '停用' },
};

const shopTypeMeta: Record<ShopType, { color: string; text: string }> = {
  local: { color: 'blue', text: '本土店 (Local)' },
  cross_border: { color: 'geekblue', text: '跨境店 (CB)' },
  unknown: { color: 'default', text: '未知' },
};

function statusTag(s: StoreStatus) {
  const m = statusMeta[s] || { color: 'default', text: s };
  return <Tag color={m.color}>{m.text}</Tag>;
}

export default function Stores() {
  const session = useSession();
  const { role, dataSource } = session;
  const canManage = role === 'owner' || role === 'admin';
  const isLive = dataSource === 'live';

  const stores = useAsync(() => listStores(session.api), [dataSource, session.orgEpoch, session.activeOrgRef]);

  /* ----------------------------- 新增 / 编辑 ----------------------------- */
  const [createOpen, setCreateOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [editing, setEditing] = useState<WorkbenchStore | null>(null);
  const [saving, setSaving] = useState(false);
  const [form] = Form.useForm<StoreFormValues>();
  const [oauthUrl, setOauthUrl] = useState<string | null>(null);
  const [oauthLoading, setOauthLoading] = useState(false);

  const openCreate = () => {
    form.resetFields();
    setOauthUrl(null);
    setCreateOpen(true);
  };

  const openEdit = (store: WorkbenchStore) => {
    setEditing(store);
    form.setFieldsValue({
      name: store.name,
      platform: store.platform,
      shop_type: store.shop_type || 'unknown',
      external_store_id: store.external_store_id,
      region: store.region || '',
      credential: '',
    });
    setEditOpen(true);
  };

  const onCreateMock = async (values: StoreFormValues) => {
    setSaving(true);
    try {
      await createStoreMock(session.api, values);
      message.success('店铺已创建（Mock，状态：授权中）');
      setCreateOpen(false);
      stores.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '创建失败');
    } finally {
      setSaving(false);
    }
  };

  const onEditMock = async (values: StoreFormValues) => {
    if (!editing) return;
    setSaving(true);
    try {
      // 注意：credential 仅用于安全输入，不随更新提交（真实凭证经“凭证管理”另行提交）。
      await updateStoreMock(session.api, editing.id, { ...values, credential: undefined });
      message.success('店铺已更新');
      setEditOpen(false);
      stores.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '更新失败');
    } finally {
      setSaving(false);
    }
  };

  const onStartOauth = async () => {
    setOauthLoading(true);
    try {
      // 传入空 redirect_uri → 后端使用其配置的默认回调（PLATFORM_OAUTH_REDIRECT_URI，需白名单）。
      const res = await oauthAuthorize(session.api, '');
      setOauthUrl(res.authorize_url);
      message.success('已生成授权链接，请在浏览器打开完成 Shopee 授权');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '发起授权失败');
    } finally {
      setOauthLoading(false);
    }
  };

  /* ----------------------------- 详情 / 凭证 ----------------------------- */
  const [detail, setDetail] = useState<WorkbenchStore | null>(null);
  const [credStatus, setCredStatus] = useState<CredentialStatus | null>(null);
  const [credExpiry, setCredExpiry] = useState<CredentialExpiry | null>(null);
  const [authInfo, setAuthInfo] = useState<any | null>(null);
  const [credLoading, setCredLoading] = useState(false);
  const [testResult, setTestResult] = useState<ConnectionTestResult | null>(null);
  const [testing, setTesting] = useState(false);
  const [credSaving, setCredSaving] = useState(false);
  const [credForm] = Form.useForm<{
    access_token: string;
    refresh_token?: string;
    scopes?: string;
    access_expires_in?: number;
  }>();

  const loadCred = async (storeId: number) => {
    setCredLoading(true);
    setCredStatus(null);
    setCredExpiry(null);
    setAuthInfo(null);
    try {
      const [s, e] = await Promise.all([
        getCredentialStatus(session.api, storeId),
        getCredentialExpiry(session.api, storeId).catch(() => null),
      ]);
      setCredStatus(s);
      setCredExpiry(e);
      getStoreAuthorization(session.api, storeId).then(setAuthInfo).catch(() => setAuthInfo(null));
    } catch (err) {
      message.error(err instanceof Error ? err.message : '加载凭证状态失败');
    } finally {
      setCredLoading(false);
    }
  };

  const openDetail = (store: WorkbenchStore) => {
    setDetail(store);
    setTestResult(null);
    credForm.resetFields();
    loadCred(store.id);
  };

  const onSaveCredential = async (values: {
    access_token: string;
    refresh_token?: string;
    scopes?: string;
    access_expires_in?: number;
  }) => {
    if (!detail) return;
    setCredSaving(true);
    try {
      // 凭证仅提交后端加密保存；提交后立即清空表单，前端不回读明文。
      await upsertCredentials(session.api, detail.id, {
        access_token: values.access_token,
        refresh_token: values.refresh_token || undefined,
        scopes: values.scopes || undefined,
        access_expires_in: values.access_expires_in || undefined,
      });
      credForm.resetFields();
      message.success('凭证已保存（服务端加密，前端不回读明文）');
      loadCred(detail.id);
      stores.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '保存凭证失败');
    } finally {
      setCredSaving(false);
    }
  };

  const onTest = async () => {
    if (!detail) return;
    setTesting(true);
    try {
      const r = await testConnection(session.api, detail.id);
      setTestResult(r);
      if (r.ok) message.success('连接成功');
      else message.warning('连接失败（详见诊断信息）');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '测试连接失败');
    } finally {
      setTesting(false);
    }
  };

  const onUnbind = async (store: WorkbenchStore) => {
    try {
      await unbindStore(session.api, store.id);
      message.success(`已解绑「${store.name}」`);
      stores.reload();
      if (detail?.id === store.id) setDetail(null);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '解绑失败');
    }
  };

  const onReauth = async (store: WorkbenchStore) => {
    try {
      await reauthStore(session.api, store.id);
      message.success('已发起重授权（状态：授权中）');
      stores.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '重授权失败');
    }
  };

  const columns: TableColumnsType<WorkbenchStore> = [
    { title: '店铺', dataIndex: 'name', key: 'name', render: (text: string, row) => <a onClick={() => openDetail(row)}>{text}</a> },
    { title: '平台', dataIndex: 'platform', key: 'platform', width: 90 },
    {
      title: '类型',
      dataIndex: 'shop_type',
      key: 'shop_type',
      width: 130,
      render: (t: ShopType | undefined) => {
        const m = shopTypeMeta[t || 'unknown'];
        return <Tag color={m.color}>{m.text}</Tag>;
      },
    },
    { title: 'Shop ID', dataIndex: 'external_store_id', key: 'external_store_id', width: 120 },
    { title: '站点', dataIndex: 'region', key: 'region', width: 90, render: (v: string | null | undefined) => v || '-' },
    { title: '授权状态', dataIndex: 'status', key: 'status', width: 110, render: (s: StoreStatus) => statusTag(s) },
    { title: '最近同步', dataIndex: 'last_sync_at', key: 'last_sync_at', width: 170, render: (v: string | null | undefined) => fmtIso(v) },
    {
      title: '操作',
      key: 'actions',
      width: 240,
      render: (_: unknown, row) => (
        <Space>
          <Button size="small" type="link" onClick={() => openDetail(row)}>
            详情/凭证
          </Button>
          <Tooltip title={isLive ? '真实后端未提供店铺更新接口（NOT IMPLEMENTED）' : '编辑（Mock）'}>
            <Button size="small" icon={<EditOutlined />} disabled={isLive || !canManage} onClick={() => openEdit(row)}>
              编辑
            </Button>
          </Tooltip>
          <Popconfirm
            title="解绑店铺"
            description="解绑将撤销该店铺凭证并置为未授权状态。"
            okText="确认解绑"
            cancelText="取消"
            onConfirm={() => onUnbind(row)}
            disabled={!canManage}
          >
            <Button size="small" danger icon={<DeleteOutlined />} disabled={!canManage}>
              解绑
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const storeForm = (
    <Form form={form} layout="vertical" requiredMark={false} onFinish={editing ? onEditMock : onCreateMock}>
      <Form.Item label="店铺名称" name="name" rules={[{ required: true, message: '请输入店铺名称' }]}>
        <Input maxLength={60} placeholder="例如：SG 旗舰店" />
      </Form.Item>
      <Form.Item label="平台" name="platform" initialValue="Shopee" rules={[{ required: true }]}>
        <Select options={[{ value: 'Shopee', label: 'Shopee' }]} />
      </Form.Item>
      <Form.Item label="店铺类型" name="shop_type" rules={[{ required: true }]}>
        <Radio.Group>
          <Radio.Button value="local">本土店 (Local)</Radio.Button>
          <Radio.Button value="cross_border">跨境店 (CB)</Radio.Button>
        </Radio.Group>
      </Form.Item>
      <Form.Item label="Shop ID" name="external_store_id" rules={[{ required: true, message: '请输入 Shop ID' }]}>
        <Input placeholder="例如：218001" />
      </Form.Item>
      <Form.Item label="站点 / 区域" name="region" rules={[{ required: true, message: '请输入站点' }]}>
        <Input placeholder="例如：SG" maxLength={8} />
      </Form.Item>
              <Form.Item label="授权方式" name="credential_type" initialValue="access_token">
            <Select options={[{ value: 'access_token', label: '授权码 / Access Token' }, { value: 'api_key', label: 'API Key' }]} />
          </Form.Item>
          <Form.Item label="授权凭证（加密入库，仅提交后端）" name="credential" rules={[{ required: true, message: '请输入授权码 / API Key' }]}>
            <Input.Password placeholder="粘贴 access_token 或 api_key" autoComplete="off" />
          </Form.Item>
          </Form>
  );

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
        description="Shopee 凭证由服务端加密保存，前端不展示、不持久化明文；凭证仅在详情抽屉以密码框安全输入并提交后端，不回读、不写 LocalStorage、不记录日志（对应工程约束 4）。"
      />

      {!canManage && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message={`当前角色（${role ?? '-'}）无店铺管理权限，仅可查看`}
          description="新增 / 编辑 / 凭证 / 解绑 / 重授权需 owner 或 admin 角色。"
        />
      )}

      <Card
        size="small"
        title={`店铺列表${stores.data ? `（${stores.data.length}）` : ''}`}
        extra={
          <Space>
            <Button icon={<ReloadOutlined />} onClick={stores.reload}>
              刷新
            </Button>
            <Tooltip title={canManage ? '' : '需要 owner / admin 权限'}>
              <Button type="primary" icon={<PlusOutlined />} onClick={openCreate} disabled={!canManage}>
                {isLive ? '授权接入店铺' : '新增店铺'}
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

      {/* 新增店铺：Live=OAuth 授权接入；Mock=表单创建 */}
      <Modal
        open={createOpen}
        title={isLive ? '授权接入店铺（Shopee OAuth）' : '新增店铺（Mock）'}
        onCancel={() => setCreateOpen(false)}
        footer={
          isLive
            ? [
                <Button key="close" onClick={() => setCreateOpen(false)}>
                  关闭
                </Button>,
                <Button key="oauth" type="primary" icon={<LinkOutlined />} loading={oauthLoading} onClick={onStartOauth}>
                  发起授权接入
                </Button>,
              ]
            : [
                <Button key="cancel" onClick={() => setCreateOpen(false)}>
                  取消
                </Button>,
                <Button key="ok" type="primary" loading={saving} onClick={() => form.submit()}>
                  创建
                </Button>,
              ]
        }
      >
        {isLive ? (
          <div>
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 12 }}
              message="真实后端通过 Shopee OAuth 授权创建店铺"
              description="点击“发起授权接入”生成一次性授权链接（state 绑定当前用户/组织）；在浏览器完成 Shopee 授权后，店铺由服务端回调写入。真实 Shopee 联调依赖外部 Partner 凭证。"
            />
            {oauthUrl ? (
              <Typography.Paragraph copyable={{ text: oauthUrl }} style={{ wordBreak: 'break-all' }}>
                <a href={oauthUrl} target="_blank" rel="noreferrer">
                  {oauthUrl}
                </a>
              </Typography.Paragraph>
            ) : (
              <Typography.Text type="secondary">尚未生成授权链接。</Typography.Text>
            )}
            <Alert style={{ marginTop: 12 }} type="warning" showIcon message="注意" description="若后端未配置 Partner ID / 回调白名单，将显式返回错误（不会伪造成功）。" />
          </div>
        ) : (
          storeForm
        )}
      </Modal>

      {/* 编辑店铺（仅 Mock） */}
      <Modal
        open={editOpen}
        title={editing ? `编辑店铺 · ${editing.name}` : '编辑店铺'}
        onCancel={() => setEditOpen(false)}
        onOk={() => form.submit()}
        okText="保存"
        confirmLoading={saving}
        destroyOnClose
      >
        {storeForm}
      </Modal>

      {/* 店铺详情 / 凭证管理 */}
      <Drawer
        open={detail !== null}
        title={detail ? `${detail.name} · #${detail.external_store_id}` : '店铺详情'}
        width={560}
        onClose={() => setDetail(null)}
      >
        {detail && (
          <>
            <Descriptions column={1} bordered size="small" style={{ marginBottom: 16 }}>
              <Descriptions.Item label="平台">{detail.platform}</Descriptions.Item>
              <Descriptions.Item label="类型">
                <Tag color={shopTypeMeta[detail.shop_type || 'unknown'].color}>{shopTypeMeta[detail.shop_type || 'unknown'].text}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label="Shop ID">{detail.external_store_id}</Descriptions.Item>
              <Descriptions.Item label="站点">{detail.region || '-'}</Descriptions.Item>
              <Descriptions.Item label="授权状态">{statusTag(detail.status)}</Descriptions.Item>
              <Descriptions.Item label="最近同步">{fmtIso(detail.last_sync_at)}</Descriptions.Item>
            </Descriptions>

            <Card size="small" title="凭证状态（服务端加密，仅掩码/到期）" style={{ marginBottom: 12 }} extra={<Button size="small" icon={<ReloadOutlined />} onClick={() => loadCred(detail.id)}>刷新</Button>}>
              {credLoading ? (
                <LoadingBlock tip="加载凭证状态…" />
              ) : (
                <Descriptions column={1} size="small">
                  <Descriptions.Item label="是否已保存凭证">
                    {credStatus?.present ? <Tag color="green">已保存（掩码）</Tag> : <Tag color="red">未保存</Tag>}
                  </Descriptions.Item>
                  <Descriptions.Item label="含 Refresh Token">{credStatus?.has_refresh_token ? '是' : '否'}</Descriptions.Item>
                  <Descriptions.Item label="即将过期提醒">
                    {credExpiry?.has_expiring ? <Tag color="orange">有临期/已过期凭证</Tag> : <Tag color="green">无</Tag>}
                  </Descriptions.Item>
                  <Descriptions.Item label="是否应刷新">{credExpiry?.should_refresh ? <Tag color="orange">建议刷新（{credExpiry?.refresh_reason || '-'}）</Tag> : <Tag color="green">否</Tag>}
                  </Descriptions.Item>
                </Descriptions>
              )}
            </Card>

            <Card size="small" title="授权全貌（拿到店铺即拿全部授权）" style={{ marginBottom: 12 }}>
              {authInfo ? (
                <Descriptions column={1} size="small">
                  <Descriptions.Item label="授权方式">{authInfo.auth_method || 'oauth'}</Descriptions.Item>
                  <Descriptions.Item label="Token 状态">{authInfo.token_status || '-'}</Descriptions.Item>
                  <Descriptions.Item label="Token 到期">{fmtIso(authInfo.token_expires_at)}</Descriptions.Item>
                  <Descriptions.Item label="平台应用凭证">
                    {authInfo.app_credential?.configured
                      ? `已配置（${authInfo.app_credential.mode}，掩码 ${authInfo.app_credential.app_secret_masked}）`
                      : '未配置'}
                  </Descriptions.Item>
                  <Descriptions.Item label="本店凭证数">{(authInfo.credentials || []).length}</Descriptions.Item>
                  <Descriptions.Item label="可用于平台调用">
                    {authInfo.usable ? <Tag color="green">是</Tag> : <Tag color="red">否</Tag>}
                  </Descriptions.Item>
                </Descriptions>
              ) : (
                <Typography.Text type="secondary">（Mock 模式或未取到授权全貌）</Typography.Text>
              )}
            </Card>

            <Card size="small" title="录入 / 更新凭证（安全输入，仅提交后端）" style={{ marginBottom: 12 }}>
              <Form form={credForm} layout="vertical" onFinish={onSaveCredential} requiredMark={false}>
                <Form.Item label="Access Token（只写）" name="access_token" rules={[{ required: true, message: '请输入 access_token' }]}>
                  <Input.Password placeholder="粘贴 access_token（不会回显/记录/持久化）" autoComplete="new-password" />
                </Form.Item>
                <Form.Item label="Refresh Token（可选，只写）" name="refresh_token">
                  <Input.Password placeholder="可选：refresh_token" autoComplete="new-password" />
                </Form.Item>
                <Form.Item label="Scope 快照（可选，逗号分隔）" name="scopes">
                  <Input placeholder="例如：product,order" autoComplete="off" />
                </Form.Item>
                <Form.Item label="Access Token 有效期（秒，可选）" name="access_expires_in">
                  <InputNumber min={1} max={31536000} style={{ width: 200 }} placeholder="默认 14400" />
                </Form.Item>
                <Space>
                  <Button type="primary" htmlType="submit" loading={credSaving} disabled={!canManage}>
                    保存凭证
                  </Button>
                  <Button icon={<ApiOutlined />} loading={testing} onClick={onTest} disabled={!canManage}>
                    测试连接
                  </Button>
                  <Button icon={<SyncOutlined />} disabled={!canManage} onClick={() => onReauth(detail)}>
                    重授权
                  </Button>
                </Space>
              </Form>
              {testResult && (
                <Alert
                  style={{ marginTop: 12 }}
                  type={testResult.ok ? 'success' : 'error'}
                  showIcon
                  message={`测试连接：${testResult.ok ? '成功' : '失败'}${testResult.mock ? '（Mock 客户端）' : ''}`}
                  description={
                    <div style={{ fontSize: 12, lineHeight: 1.8 }}>
                      <div>模式：{testResult.mode || '-'} · 耗时：{testResult.latency_ms ?? '-'}ms · HTTP：{testResult.http_status ?? '-'}</div>
                      <div>request_id：{testResult.request_id || '-'}</div>
                      <div>平台错误码：{testResult.platform_error_code || '-'}{testResult.rate_limited ? '（限流）' : ''}{testResult.retry_after ? ` · Retry-After ${testResult.retry_after}s` : ''}</div>
                      <div>Token 已刷新：{testResult.token_refreshed ? '是' : '否'}</div>
                    </div>
                  }
                />
              )}
              {!canManage && <Alert style={{ marginTop: 12 }} type="warning" showIcon message="需要 owner / admin 权限才能提交凭证 / 测试连接 / 重授权" />}
            </Card>

            <Space>
              <Popconfirm title="解绑店铺？" description="将撤销凭证并置为未授权。" okText="确认" cancelText="取消" onConfirm={() => onUnbind(detail)} disabled={!canManage}>
                <Button danger icon={<DeleteOutlined />} disabled={!canManage}>
                  解绑店铺
                </Button>
              </Popconfirm>
            </Space>
            {isLive && (
              <Alert style={{ marginTop: 12 }} type="info" showIcon icon={<ExperimentOutlined />} message="提示" description={contentHintForLive()} />
            )}
          </>
        )}
      </Drawer>
    </div>
  );
}

function contentHintForLive(): string {
  return 'Live 模式下测试连接会调用后端只读探测（shop.get_shop_info）。若后端 Live 配置缺失（Partner ID/Key）会显式报错（fail-closed），不会回退 Mock。';
}
