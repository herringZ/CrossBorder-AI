import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Divider,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Typography,
  message,
} from 'antd';
import type { TableColumnsType } from 'antd';
import {
  CloudServerOutlined,
  DisconnectOutlined,
  ExperimentOutlined,
  KeyOutlined,
  PlusOutlined,
  ReloadOutlined,
  SwapOutlined,
  UserAddOutlined,
} from '@ant-design/icons';
import { useSession } from '../context/SessionContext';
import { useAsync } from '../hooks/useAsync';
import {
  changePassword,
  createInvite,
  createOrg,
  listDevices,
  listInvites,
  listMembers,
  removeMember,
  revokeDevice,
  revokeInvite,
  rotateDevice,
  updateMember,
} from '../api/identity';
import { DataSourceTag, ErrorBlock, LoadingBlock, MockTag } from '../components/PageState';
import { fmtIso } from '../utils/format';
import type { DeviceRow, InviteRow, MemberRole, MemberRow, MemberStatus } from '../types';

const roleMeta: Record<MemberRole, { color: string; text: string }> = {
  owner: { color: 'red', text: '所有者' },
  admin: { color: 'volcano', text: '管理员' },
  operator: { color: 'blue', text: '运营' },
  viewer: { color: 'default', text: '只读' },
};

const statusMeta: Record<MemberStatus, { color: string; text: string }> = {
  invited: { color: 'gold', text: '待接受' },
  active: { color: 'green', text: '已启用' },
  disabled: { color: 'default', text: '已禁用' },
};

const ROLE_OPTIONS = (Object.keys(roleMeta) as MemberRole[]).map((r) => ({ value: r, label: roleMeta[r].text }));
const INVITE_ROLE_OPTIONS = ROLE_OPTIONS.filter((o) => o.value !== 'owner');

export default function Account() {
  const session = useSession();
  const navigate = useNavigate();
  const { user, orgs, activeOrgRef, activeOrg, role, dataSource, token, mockAllowed } = session;
  const canManage = role === 'owner' || role === 'admin';

  /* ----------------------------- 个人资料 ----------------------------- */
  const profileTab = (
    <Card size="small" title="个人资料">
      <Descriptions column={1} bordered size="small" style={{ marginBottom: 16 }}>
        <Descriptions.Item label="显示名称">{user?.display_name || '-'}</Descriptions.Item>
        <Descriptions.Item label="邮箱">{user?.email || '-'}</Descriptions.Item>
        <Descriptions.Item label="用户标识（user_ref）">{user?.user_ref || '-'}</Descriptions.Item>
        <Descriptions.Item label="当前组织">
          {activeOrg ? `${activeOrg.name}（${roleMeta[activeOrg.role].text}）` : '-'}
        </Descriptions.Item>
        <Descriptions.Item label="账号状态">
          {user?.is_active === false ? <Tag color="red">已停用</Tag> : <Tag color="green">正常</Tag>}
        </Descriptions.Item>
      </Descriptions>
      <Space>
        <Button icon={<ReloadOutlined />} onClick={() => session.reload().then(() => message.success('已刷新'))}>
          刷新资料
        </Button>
      </Space>
      <Alert
        style={{ marginTop: 16 }}
        type="info"
        showIcon
        message="资料修改说明"
        description="当前后端未提供“修改显示名称”接口（NOT IMPLEMENTED）；资料以服务端为准，不伪造保存成功。修改密码请前往“安全”。"
      />
    </Card>
  );

  /* ----------------------------- 组织 ----------------------------- */
  const [orgForm] = Form.useForm<{ name: string; slug?: string }>();
  const [creatingOrg, setCreatingOrg] = useState(false);
  const onCreateOrg = async (values: { name: string; slug?: string }) => {
    if (dataSource !== 'live') {
      message.warning('Mock 模式不支持创建组织；请使用 Live 真实后端');
      return;
    }
    setCreatingOrg(true);
    try {
      await createOrg(session.api, { name: values.name, slug: values.slug?.trim() || undefined });
      message.success('组织已创建');
      orgForm.resetFields();
      await session.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '创建组织失败');
    } finally {
      setCreatingOrg(false);
    }
  };

  const onSwitch = async (orgRef: string) => {
    try {
      await session.switchOrg(orgRef);
      message.success('已切换活动组织，数据页将刷新');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '切换组织失败');
    }
  };

  const orgTableColumns = [
    { title: '组织', dataIndex: 'name', key: 'name' },
    { title: 'org_ref（slug）', dataIndex: 'org_ref', key: 'org_ref', width: 190 },
    {
      title: '我的角色',
      dataIndex: 'role',
      key: 'role',
      width: 110,
      render: (r: MemberRole) => <Tag color={roleMeta[r].color}>{roleMeta[r].text}</Tag>,
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 90,
      render: (v: string) => <Tag color={v === 'active' ? 'green' : 'red'}>{v}</Tag>,
    },
    {
      title: '操作',
      key: 'op',
      width: 150,
      render: (_: unknown, row: { org_ref: string }) =>
        row.org_ref === activeOrgRef ? (
          <Tag color="processing">当前活动组织</Tag>
        ) : (
          <Button size="small" icon={<SwapOutlined />} onClick={() => onSwitch(row.org_ref)}>
            切换
          </Button>
        ),
    },
  ];

  /* ----------------------------- 成员 ----------------------------- */
  const members = useAsync(
    () => (activeOrgRef ? listMembers(session.api, activeOrgRef) : Promise.resolve({ items: [] })),
    [activeOrgRef, dataSource, session.orgEpoch],
  );
  const invites = useAsync(
    () => (activeOrgRef && canManage ? listInvites(session.api, activeOrgRef) : Promise.resolve({ items: [] })),
    [activeOrgRef, dataSource, session.orgEpoch, canManage],
  );

  const [inviteForm] = Form.useForm<{ email: string; role: MemberRole }>();
  const [inviteToken, setInviteToken] = useState<string | null>(null);
  const [inviting, setInviting] = useState(false);

  const onCreateInvite = async (values: { email: string; role: MemberRole }) => {
    if (!activeOrgRef) return;
    setInviting(true);
    try {
      const res = await createInvite(session.api, activeOrgRef, { email: values.email, role: values.role });
      setInviteToken(res.invite_token);
      inviteForm.resetFields();
      invites.reload();
      message.success('邀请已创建（邀请令牌仅显示一次，请立即复制发送）');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '创建邀请失败');
    } finally {
      setInviting(false);
    }
  };

  const onRoleChange = async (row: MemberRow, newRole: string) => {
    if (!activeOrgRef || !row.member_ref) return;
    try {
      await updateMember(session.api, activeOrgRef, row.member_ref, { role: newRole });
      message.success('角色已更新');
      members.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '更新角色失败');
    }
  };

  const onToggleStatus = async (row: MemberRow) => {
    if (!activeOrgRef || !row.member_ref) return;
    const next = row.status === 'disabled' ? 'active' : 'disabled';
    try {
      await updateMember(session.api, activeOrgRef, row.member_ref, { status: next });
      message.success(next === 'disabled' ? '成员已禁用' : '成员已启用');
      members.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '更新状态失败');
    }
  };

  const onRemoveMember = async (row: MemberRow) => {
    if (!activeOrgRef || !row.member_ref) return;
    try {
      await removeMember(session.api, activeOrgRef, row.member_ref);
      message.success('成员已移除');
      members.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '移除成员失败');
    }
  };

  const memberColumns: TableColumnsType<MemberRow> = [
    {
      title: '成员',
      key: 'name',
      render: (_: unknown, row) => row.display_name || row.email || row.user_ref,
    },
    { title: '邮箱', dataIndex: 'email', key: 'email', render: (v: string | null | undefined) => v || '-' },
    {
      title: '角色',
      dataIndex: 'role',
      key: 'role',
      width: 150,
      render: (r: MemberRole, row) =>
        canManage && row.member_ref && row.role !== 'owner' ? (
          <Select
            size="small"
            value={r}
            style={{ width: 120 }}
            options={ROLE_OPTIONS}
            onChange={(v) => onRoleChange(row, v)}
          />
        ) : (
          <Tag color={roleMeta[r].color}>{roleMeta[r].text}</Tag>
        ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (s: MemberStatus) => <Tag color={statusMeta[s].color}>{statusMeta[s].text}</Tag>,
    },
    { title: '加入时间', dataIndex: 'joined_at', key: 'joined_at', width: 180, render: (v: string | null | undefined) => fmtIso(v) },
    {
      title: '操作',
      key: 'op',
      width: 200,
      render: (_: unknown, row) => {
        if (!canManage || !row.member_ref || row.role === 'owner') return <Tag>—</Tag>;
        return (
          <Space>
            <Button size="small" onClick={() => onToggleStatus(row)}>
              {row.status === 'disabled' ? '启用' : '禁用'}
            </Button>
            <Popconfirm title="移除该成员？" okText="确认" cancelText="取消" onConfirm={() => onRemoveMember(row)}>
              <Button size="small" danger>
                移除
              </Button>
            </Popconfirm>
          </Space>
        );
      },
    },
  ];

  const inviteColumns: TableColumnsType<InviteRow> = [
    { title: '邮箱', dataIndex: 'email', key: 'email' },
    { title: '角色', dataIndex: 'role', key: 'role', width: 110, render: (r: MemberRole) => <Tag color={roleMeta[r].color}>{roleMeta[r].text}</Tag> },
    { title: '过期时间', dataIndex: 'expires_at', key: 'expires_at', width: 180, render: (v: string) => fmtIso(v) },
    {
      title: '操作',
      key: 'op',
      width: 110,
      render: (_: unknown, row) => (
        <Popconfirm
          title="撤销该邀请？"
          okText="撤销"
          cancelText="取消"
          onConfirm={() => activeOrgRef && revokeInvite(session.api, activeOrgRef, row.invite_ref).then(() => { message.success('已撤销'); invites.reload(); })}
        >
          <Button size="small" danger>
            撤销
          </Button>
        </Popconfirm>
      ),
    },
  ];

  const orgTab = (
    <div>
      <Card size="small" title="组织列表与切换" style={{ marginBottom: 16 }}>
        <Table rowKey="org_ref" size="small" pagination={false} dataSource={orgs} columns={orgTableColumns} />
        <Divider style={{ margin: '12px 0' }} />
        <Form form={orgForm} layout="inline" onFinish={onCreateOrg} disabled={!mockAllowed && dataSource !== 'live'}>
          <Form.Item name="name" rules={[{ required: true, message: '请输入组织名称' }]}>
            <Input placeholder="新组织名称" style={{ width: 220 }} />
          </Form.Item>
          <Form.Item name="slug">
            <Input placeholder="slug（可选，小写字母/数字/连字符）" style={{ width: 260 }} />
          </Form.Item>
          <Form.Item>
            <Button type="primary" htmlType="submit" icon={<PlusOutlined />} loading={creatingOrg}>
              创建组织
            </Button>
          </Form.Item>
        </Form>
        {dataSource !== 'live' && <Alert style={{ marginTop: 12 }} type="warning" showIcon message="Mock 模式不支持创建组织（请使用 Live 真实后端）" />}
      </Card>

      <Card
        size="small"
        title={`成员与角色 · ${activeOrg?.name || '-'}`}
        extra={canManage ? <Tag color="blue">可管理成员</Tag> : <Tag>仅查看</Tag>}
        style={{ marginBottom: 16 }}
      >
        {members.loading ? (
          <LoadingBlock tip="加载成员…" />
        ) : members.error ? (
          <ErrorBlock message={members.error} onRetry={members.reload} />
        ) : (
          <Table rowKey={(r) => r.member_ref || r.user_ref} size="small" columns={memberColumns} dataSource={members.data?.items || []} pagination={false} />
        )}
        {!canManage && (
          <Alert style={{ marginTop: 12 }} type="warning" showIcon message="当前角色无成员管理权限" description="仅 owner / admin 可管理成员角色、禁用或移除成员。" />
        )}
      </Card>

      {canManage && activeOrgRef && (
        <Card size="small" title="邀请成员" style={{ marginBottom: 16 }}>
          <Form form={inviteForm} layout="inline" onFinish={onCreateInvite} initialValues={{ role: 'viewer' }}>
            <Form.Item name="email" rules={[{ required: true, type: 'email', message: '请输入邮箱' }]}>
              <Input prefix={<UserAddOutlined />} placeholder="受邀人邮箱" style={{ width: 260 }} />
            </Form.Item>
            <Form.Item name="role" rules={[{ required: true }]}>
              <Select style={{ width: 130 }} options={INVITE_ROLE_OPTIONS} />
            </Form.Item>
            <Form.Item>
              <Button type="primary" htmlType="submit" loading={inviting}>
                生成邀请令牌
              </Button>
            </Form.Item>
          </Form>
          <Divider style={{ margin: '12px 0' }} />
          {invites.loading ? (
            <LoadingBlock tip="加载邀请…" />
          ) : invites.error ? (
            <ErrorBlock message={invites.error} onRetry={invites.reload} />
          ) : (
            <Table rowKey="invite_ref" size="small" columns={inviteColumns} dataSource={invites.data?.items || []} pagination={false} locale={{ emptyText: '暂无待接受邀请' }} />
          )}
        </Card>
      )}

      <Modal
        open={inviteToken !== null}
        title="邀请令牌（仅显示一次）"
        onCancel={() => setInviteToken(null)}
        footer={<Button type="primary" onClick={() => setInviteToken(null)}>我已复制</Button>}
      >
        <Alert type="warning" showIcon style={{ marginBottom: 12 }} message="请立即复制并通过安全渠道发送给受邀人；该令牌仅显示一次、短时有效。" />
        <Typography.Paragraph copyable={{ text: inviteToken || '' }} code style={{ wordBreak: 'break-all' }}>
          {inviteToken}
        </Typography.Paragraph>
      </Modal>
    </div>
  );

  /* ----------------------------- 设备 ----------------------------- */
  const devices = useAsync(() => listDevices(session.api), [dataSource, session.orgEpoch]);
  const [deviceSecret, setDeviceSecret] = useState<{ ref: string; secret: string } | null>(null);

  const onRotate = async (d: DeviceRow) => {
    try {
      const res = await rotateDevice(session.api, d.device_ref);
      setDeviceSecret({ ref: res.device_ref, secret: res.device_credential });
      devices.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '轮换设备凭证失败');
    }
  };

  const onRevoke = async (d: DeviceRow) => {
    try {
      await revokeDevice(session.api, d.device_ref);
      message.success('设备已撤销');
      devices.reload();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '撤销设备失败');
    }
  };

  const deviceColumns: TableColumnsType<DeviceRow> = [
    { title: '设备', key: 'name', render: (_: unknown, d) => d.device_name || d.device_ref },
    { title: '平台', dataIndex: 'platform', key: 'platform', width: 90 },
    { title: '状态', dataIndex: 'status', key: 'status', width: 100, render: (v: string) => <Tag color={v === 'active' ? 'green' : 'default'}>{v || '-'}</Tag> },
    { title: '凭证版本', dataIndex: 'credential_version', key: 'ver', width: 90 },
    { title: '最近使用', dataIndex: 'last_used_at', key: 'last_used', width: 180, render: (v: string | null | undefined) => fmtIso(v) },
    { title: '过期', dataIndex: 'expires_at', key: 'expires', width: 180, render: (v: string | null | undefined) => fmtIso(v) },
    {
      title: '操作',
      key: 'op',
      width: 200,
      render: (_: unknown, d) => (
        <Space>
          <Button size="small" icon={<KeyOutlined />} onClick={() => onRotate(d)}>
            轮换
          </Button>
          <Popconfirm title="撤销该设备？撤销后在途令牌即时失效。" okText="撤销" cancelText="取消" onConfirm={() => onRevoke(d)}>
            <Button size="small" danger>
              撤销
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const devicesTab = (
    <Card size="small" title="我的设备（DSH / MCP 等）">
      {devices.loading ? (
        <LoadingBlock tip="加载设备…" />
      ) : devices.error ? (
        <ErrorBlock message={devices.error} onRetry={devices.reload} />
      ) : (
        <Table rowKey="device_ref" size="small" columns={deviceColumns} dataSource={devices.data?.items || []} pagination={false} locale={{ emptyText: '暂无设备' }} />
      )}
      <Alert
        style={{ marginTop: 12 }}
        type="info"
        showIcon
        message="设备凭证安全"
        description="设备 secret 仅在“轮换”时返回一次，前端仅临时展示供复制，不持久化、不写日志。轮换后经 dev_ver 使在途 JWT 即时失效。"
      />
      <Modal open={deviceSecret !== null} title="新设备凭证（仅显示一次）" onCancel={() => setDeviceSecret(null)} footer={<Button type="primary" onClick={() => setDeviceSecret(null)}>我已复制</Button>}>
        <Alert type="warning" showIcon style={{ marginBottom: 12 }} message="请立即复制并妥善保存；关闭后无法再次查看。" />
        <Typography.Paragraph copyable={{ text: deviceSecret?.secret || '' }} code style={{ wordBreak: 'break-all' }}>
          {deviceSecret?.secret}
        </Typography.Paragraph>
      </Modal>
    </Card>
  );

  /* ----------------------------- 安全 ----------------------------- */
  const [pwdForm] = Form.useForm<{ current: string; next: string; confirm: string }>();
  const [changingPwd, setChangingPwd] = useState(false);
  const onChangePwd = async (values: { current: string; next: string; confirm: string }) => {
    if (values.next !== values.confirm) {
      message.error('两次输入的新密码不一致');
      return;
    }
    setChangingPwd(true);
    try {
      await changePassword(session.api, values.current, values.next);
      message.success('密码已修改，所有会话已撤销，请重新登录');
      pwdForm.resetFields();
      await session.logout();
      navigate('/login');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '修改密码失败');
    } finally {
      setChangingPwd(false);
    }
  };

  const securityTab = (
    <Card size="small" title="修改密码" style={{ maxWidth: 480 }}>
      <Form form={pwdForm} layout="vertical" onFinish={onChangePwd} requiredMark={false}>
        <Form.Item label="当前密码" name="current" rules={[{ required: true, message: '请输入当前密码' }]}>
          <Input.Password autoComplete="current-password" />
        </Form.Item>
        <Form.Item label="新密码" name="next" rules={[{ required: true, min: 8, message: '新密码至少 8 位' }]}>
          <Input.Password autoComplete="new-password" />
        </Form.Item>
        <Form.Item
          label="确认新密码"
          name="confirm"
          dependencies={['next']}
          rules={[
            { required: true, message: '请再次输入新密码' },
            ({ getFieldValue }) => ({
              validator(_, v) {
                if (!v || getFieldValue('next') === v) return Promise.resolve();
                return Promise.reject(new Error('两次输入不一致'));
              },
            }),
          ]}
        >
          <Input.Password autoComplete="new-password" />
        </Form.Item>
        <Button type="primary" htmlType="submit" loading={changingPwd}>
          修改密码
        </Button>
      </Form>
      <Alert style={{ marginTop: 16 }} type="warning" showIcon message="修改密码将使所有会话（含其它设备）即时失效，需要重新登录。" />
    </Card>
  );

  /* ----------------------------- 数据接入 ----------------------------- */
  const dataTab = (
    <Card size="small" title="数据接入（Mock / Live）">
      <Descriptions column={1} bordered size="small" style={{ marginBottom: 16 }}>
        <Descriptions.Item label="当前数据源">
          <Space>
            <DataSourceTag dataSource={dataSource} />
            {dataSource === 'mock' ? <MockTag /> : null}
          </Space>
        </Descriptions.Item>
        <Descriptions.Item label="访问令牌">{token ? <Tag color="green">已持有（仅内存，不显示明文）</Tag> : <Tag>未持有</Tag>}</Descriptions.Item>
        <Descriptions.Item label="令牌持久化"><Tag color="green">不写入 LocalStorage / 日志</Tag></Descriptions.Item>
        <Descriptions.Item label="Mock 可用性">{mockAllowed ? <Tag color="gold">开发环境允许（生产默认禁用）</Tag> : <Tag color="green">已禁用（生产）</Tag>}</Descriptions.Item>
      </Descriptions>
      <Space>
        {dataSource === 'mock' ? (
          <Button type="primary" icon={<CloudServerOutlined />} onClick={async () => { await session.logout(); navigate('/login'); }}>
            前往真实登录（Live）
          </Button>
        ) : (
          <Button danger icon={<DisconnectOutlined />} onClick={async () => { await session.logout(); navigate('/login'); }}>
            退出登录
          </Button>
        )}
      </Space>
      <Divider />
      <Alert
        type="info"
        showIcon
        icon={<ExperimentOutlined />}
        message="Live 后端要求"
        description="Live 模式需连接已部署的 P2.8 后端（身份/店铺/凭证/同步）。后端不可用时会明确报错，不会回退 Mock。真实 Shopee 联调依赖外部 Partner 凭证（缺则 NOT VERIFIED）。"
      />
    </Card>
  );

  return (
    <div>
      <div className="page-header">
        <h2>账号与组织</h2>
        <div className="sub">个人资料 · 组织与成员 · 设备 · 安全 · 数据接入</div>
      </div>
      <Tabs
        items={[
          { key: 'profile', label: '个人资料', children: profileTab },
          { key: 'org', label: '组织与成员', children: orgTab },
          { key: 'devices', label: '设备', children: devicesTab },
          { key: 'security', label: '安全', children: securityTab },
          { key: 'data', label: '数据接入', children: dataTab },
        ]}
      />
    </div>
  );
}
