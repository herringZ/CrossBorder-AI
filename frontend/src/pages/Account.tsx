import { useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Divider,
  Form,
  Input,
  Space,
  Table,
  Tabs,
  Tag,
  Typography,
  message,
} from 'antd';
import type { TableColumnsType } from 'antd';
import { CloudServerOutlined, DisconnectOutlined, SwapOutlined } from '@ant-design/icons';
import { useSession } from '../context/SessionContext';
import { useAsync } from '../hooks/useAsync';
import { listMembers } from '../api/workbench';
import { DataSourceTag, ErrorBlock, LoadingBlock, MockTag } from '../components/PageState';
import type { MemberRole, MemberRow, MemberStatus } from '../types';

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

const memberColumns: TableColumnsType<MemberRow> = [
  { title: '成员', dataIndex: 'display_name', key: 'display_name' },
  { title: '邮箱', dataIndex: 'email', key: 'email' },
  {
    title: '角色',
    dataIndex: 'role',
    key: 'role',
    width: 110,
    render: (r: MemberRole) => <Tag color={roleMeta[r].color}>{roleMeta[r].text}</Tag>,
  },
  {
    title: '状态',
    dataIndex: 'status',
    key: 'status',
    width: 110,
    render: (s: MemberStatus) => <Tag color={statusMeta[s].color}>{statusMeta[s].text}</Tag>,
  },
  { title: '加入时间', dataIndex: 'joined_at', key: 'joined_at', width: 140 },
];

export default function Account() {
  const session = useSession();
  const { user, orgs, activeOrgRef, activeOrg, role, dataSource, token } = session;
  const canManage = role === 'owner' || role === 'admin';

  const members = useAsync(
    () => listMembers({ dataSource, token, orgRef: activeOrgRef || '' }),
    [activeOrgRef, dataSource, session.orgEpoch],
  );

  const [connecting, setConnecting] = useState(false);

  const onProfileFinish = (values: { display_name: string }) => {
    session.updateProfile(values.display_name);
    message.success('资料已更新（Mock，未持久化到后端）');
  };

  const onSwitch = async (orgRef: string) => {
    try {
      await session.switchOrg(orgRef);
      message.success('已切换活动组织，数据页将刷新');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '切换组织失败');
    }
  };

  const onConnect = async () => {
    setConnecting(true);
    try {
      await session.connectBackend();
      message.success('已连接 Demo 后端（只读数据）。令牌仅存内存。');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '连接失败');
    } finally {
      setConnecting(false);
    }
  };

  const profileTab = (
    <Card size="small" title="个人资料">
      <Form
        layout="vertical"
        key={user?.email}
        initialValues={{ display_name: user?.display_name }}
        onFinish={onProfileFinish}
        style={{ maxWidth: 480 }}
      >
        <Form.Item label="显示名称" name="display_name" rules={[{ required: true, message: '请输入显示名称' }]}>
          <Input maxLength={40} />
        </Form.Item>
        <Form.Item label="邮箱">
          <Input value={user?.email} disabled />
        </Form.Item>
        <Form.Item label="用户标识（user_ref，最小暴露）">
          <Input value={user?.user_ref} disabled />
        </Form.Item>
        <Button type="primary" htmlType="submit">
          保存资料
        </Button>
      </Form>
      <Alert
        style={{ marginTop: 16 }}
        type="info"
        showIcon
        message="资料修改为 Mock 演示，未持久化到后端"
        description="真实资料修改需后端提供接口（当前 Demo 后端未提供），不会伪造成功。"
      />
    </Card>
  );

  const orgTab = (
    <div>
      <Card size="small" title="组织列表与切换" style={{ marginBottom: 16 }}>
        <Table
          rowKey="org_ref"
          size="small"
          pagination={false}
          dataSource={orgs}
          columns={[
            { title: '组织', dataIndex: 'name', key: 'name' },
            { title: 'org_ref（slug）', dataIndex: 'org_ref', key: 'org_ref', width: 180 },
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
              width: 140,
              render: (_: unknown, row: { org_ref: string }) =>
                row.org_ref === activeOrgRef ? (
                  <Tag color="processing">当前活动组织</Tag>
                ) : (
                  <Button size="small" icon={<SwapOutlined />} onClick={() => onSwitch(row.org_ref)}>
                    切换到此组织
                  </Button>
                ),
            },
          ]}
        />
        <Typography.Paragraph type="secondary" style={{ marginTop: 12, marginBottom: 0, fontSize: 12 }}>
          切换组织后，店铺/商品/订单/库存等页面会按新租户重新加载（服务端按 org 隔离）。切换组织演示多租户隔离。
        </Typography.Paragraph>
      </Card>

      <Card
        size="small"
        title={`成员与角色 · ${activeOrg?.name || '-'}`}
        extra={canManage ? <Tag color="blue">可管理成员</Tag> : <Tag>仅查看</Tag>}
      >
        {members.loading ? (
          <LoadingBlock tip="加载成员…" />
        ) : members.error ? (
          <ErrorBlock message={members.error} onRetry={members.reload} />
        ) : (
          <Table
            rowKey="user_ref"
            size="small"
            columns={memberColumns}
            dataSource={members.data || []}
            pagination={false}
          />
        )}
        {!canManage && (
          <Alert
            style={{ marginTop: 12 }}
            type="warning"
            showIcon
            message="当前角色无成员管理权限"
            description="只有 owner / admin 可管理成员角色；其他角色仅可查看成员列表。真实变更由后端鉴权。"
          />
        )}
      </Card>
    </div>
  );

  const dataTab = (
    <Card size="small" title="数据接入（Mock / Demo 后端）">
      <Descriptions column={1} bordered size="small" style={{ marginBottom: 16 }}>
        <Descriptions.Item label="当前数据源">
          <Space>
            <DataSourceTag dataSource={dataSource} />
            {dataSource === 'mock' ? <MockTag /> : null}
          </Space>
        </Descriptions.Item>
        <Descriptions.Item label="后端令牌">
          {token ? <Tag color="green">已持有（仅内存，不显示明文）</Tag> : <Tag>未持有</Tag>}
        </Descriptions.Item>
        <Descriptions.Item label="令牌持久化">
          <Tag color="green">不写入 LocalStorage / 日志</Tag>
        </Descriptions.Item>
      </Descriptions>

      <Space wrap>
        {dataSource === 'mock' ? (
          <Button type="primary" icon={<CloudServerOutlined />} loading={connecting} onClick={onConnect}>
            连接 Demo 后端（只读）
          </Button>
        ) : (
          <Button danger icon={<DisconnectOutlined />} onClick={() => session.disconnectBackend()}>
            断开回到 Mock
          </Button>
        )}
      </Space>

      <Divider />
      <Alert
        type="info"
        showIcon
        message="关于 Demo 后端"
        description={
          <span>
            连接后将对本地 Demo 后端（<code>python .demo/run_demo.py</code>）发起真实只读请求获取商品/订单/库存/店铺；
            新增店铺、成员管理等写接口在 Demo 后端未提供，会在这些操作处明确提示“未接入”，不会伪造成功。
            真实生产后端鉴权/令牌获取不在本原型范围（NOT VERIFIED）。
          </span>
        }
      />
    </Card>
  );

  return (
    <div>
      <div className="page-header">
        <h2>账号与组织</h2>
        <div className="sub">个人资料 · 多组织列表与切换 · 成员角色（Mock 演示）</div>
      </div>
      <Tabs
        items={[
          { key: 'profile', label: '个人资料', children: profileTab },
          { key: 'org', label: '组织与成员', children: orgTab },
          { key: 'data', label: '数据接入', children: dataTab },
        ]}
      />
    </div>
  );
}
