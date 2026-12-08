import { useMemo, useState } from 'react';
import { Link, Outlet, useLocation, useNavigate } from 'react-router-dom';
import {
  Avatar,
  Breadcrumb,
  Dropdown,
  Layout,
  Menu,
  Select,
  Space,
  Tag,
  Typography,
  message,
} from 'antd';
import type { MenuProps } from 'antd';
import {
  ApartmentOutlined,
  ApiOutlined,
  AppstoreOutlined,
  BulbOutlined,
  ClusterOutlined,
  DashboardOutlined,
  DatabaseOutlined,
  FieldTimeOutlined,
  FileTextOutlined,
  LogoutOutlined,
  MessageOutlined,
  RobotOutlined,
  SafetyCertificateOutlined,
  SettingOutlined,
  ShopOutlined,
  KeyOutlined,
  ShoppingCartOutlined,
  SyncOutlined,
  TeamOutlined,
  UserOutlined,
} from '@ant-design/icons';
import { useSession } from '../context/SessionContext';
import { DataSourceTag } from '../components/PageState';

const { Header, Sider, Content } = Layout;

const menuItems: MenuProps['items'] = [
  {
    key: 'ai-workbench',
    icon: <RobotOutlined />,
    label: 'AI 工作台',
    children: [
      { key: '/ai', icon: <DashboardOutlined />, label: 'AI 首页' },
      { key: '/ai/chat', icon: <MessageOutlined />, label: 'AI 对话' },
      { key: '/ai/suggestions', icon: <BulbOutlined />, label: '运营建议' },
      { key: '/ai/reports', icon: <FileTextOutlined />, label: '日报 / 周报' },
    ],
  },
  { key: '/overview', icon: <DashboardOutlined />, label: '运营总览' },
  { key: '/stores', icon: <ShopOutlined />, label: '店铺管理' },
  { key: '/platform-credentials', icon: <KeyOutlined />, label: '平台应用凭证' },
  { key: '/products', icon: <AppstoreOutlined />, label: '商品管理' },
  { key: '/orders', icon: <ShoppingCartOutlined />, label: '订单管理' },
  { key: '/inventory', icon: <DatabaseOutlined />, label: '库存管理' },
  {
    key: 'tools',
    icon: <ApiOutlined />,
    label: '数据工具',
    children: [
      { key: '/sync-tasks', icon: <SyncOutlined />, label: '同步中心' },
      { key: '/data-freshness', icon: <FieldTimeOutlined />, label: '数据新鲜度' },
      { key: '/agent-tasks', icon: <RobotOutlined />, label: 'Agent 任务（占位）' },
      { key: '/approvals', icon: <SafetyCertificateOutlined />, label: '审批中心（占位）' },
    ],
  },
  {
    key: 'system',
    icon: <SettingOutlined />,
    label: '系统',
    children: [
      { key: '/account', icon: <TeamOutlined />, label: '账号与组织' },
      { key: '/architecture', icon: <ClusterOutlined />, label: '产品信息架构' },
    ],
  },
];

const breadcrumbNameMap: Record<string, string> = {
  '/ai': 'AI 工作台',
  '/ai/chat': 'AI 对话',
  '/ai/analysis': '分析详情',
  '/ai/suggestions': '运营建议',
  '/ai/reports': '日报 / 周报',
  '/overview': '运营总览',
  '/stores': '店铺管理',
  '/products': '商品管理',
  '/orders': '订单管理',
  '/inventory': '库存管理',
  '/sync-tasks': '同步中心',
  '/data-freshness': '数据新鲜度',
  '/agent-tasks': 'Agent 任务',
  '/approvals': '审批中心',
  '/account': '账号与组织',
  '/architecture': '产品信息架构',
};

/** 主框架：左侧菜单 + 顶部栏（组织切换 / 数据源标识 / 用户区）+ 内容区。 */
export default function AppLayout() {
  const [collapsed, setCollapsed] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();
  const session = useSession();

  const selectedKeys = useMemo(() => [location.pathname], [location.pathname]);

  const breadcrumbItems = useMemo(() => {
    const name = breadcrumbNameMap[location.pathname];
    return [{ title: <Link to="/overview">工作台</Link> }, ...(name ? [{ title: name }] : [])];
  }, [location.pathname]);

  const userMenu: MenuProps['items'] = [
    { key: 'account', icon: <UserOutlined />, label: '账号与组织' },
    { type: 'divider' },
    { key: 'logout', icon: <LogoutOutlined />, label: '退出登录' },
  ];

  const onSwitchOrg = async (orgRef: string) => {
    try {
      await session.switchOrg(orgRef);
      message.success('已切换组织，数据将刷新');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '切换组织失败');
    }
  };

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Sider collapsible collapsed={collapsed} onCollapse={setCollapsed} width={224} theme="dark">
        <div
          style={{
            height: 56,
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            padding: '0 16px',
            color: '#fff',
            fontWeight: 600,
            fontSize: 15,
            whiteSpace: 'nowrap',
            overflow: 'hidden',
          }}
        >
          <ApartmentOutlined style={{ fontSize: 20, color: '#1677ff' }} />
          {!collapsed && <span>CrossBorder AI</span>}
        </div>
        <Menu
          theme="dark"
          mode="inline"
          selectedKeys={selectedKeys}
          defaultOpenKeys={['ai-workbench', 'tools', 'system']}
          items={menuItems}
          onClick={({ key }) => {
            if (key.startsWith('/')) navigate(key);
          }}
        />
      </Sider>

      <Layout>
        <Header
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '0 20px',
            borderBottom: '1px solid #f0f0f0',
            height: 56,
            gap: 12,
          }}
        >
          <Breadcrumb items={breadcrumbItems} />
          <Space size="middle" wrap>
            <span style={{ color: '#8c8c8c', fontSize: 13 }}>组织</span>
            <Select
              style={{ width: 190 }}
              size="small"
              value={session.activeOrgRef ?? undefined}
              onChange={onSwitchOrg}
              placeholder="选择组织"
              options={session.orgs.map((o) => ({
                value: o.org_ref,
                label: `${o.name}（${o.role}）`,
              }))}
            />
            <DataSourceTag dataSource={session.dataSource} />
            <Tag color="blue">P2.10 · AI 工作台</Tag>
            <Dropdown
              menu={{
                items: userMenu,
                onClick: ({ key }) => {
                  if (key === 'account') navigate('/account');
                  if (key === 'logout') {
                    session.logout();
                    navigate('/login');
                  }
                },
              }}
            >
              <Space style={{ cursor: 'pointer' }}>
                <Avatar size="small" icon={<UserOutlined />} />
                <Typography.Text>{session.user?.display_name || '未登录'}</Typography.Text>
              </Space>
            </Dropdown>
          </Space>
        </Header>

        <Content style={{ margin: 16 }}>
          <div style={{ background: '#fff', borderRadius: 8, padding: 20, minHeight: 'calc(100vh - 88px)' }}>
            <Outlet />
          </div>
        </Content>
      </Layout>
    </Layout>
  );
}
