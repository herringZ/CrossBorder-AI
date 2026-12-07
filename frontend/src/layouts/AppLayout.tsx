import { useMemo, useState } from 'react';
import { Link, Outlet, useLocation, useNavigate } from 'react-router-dom';
import {
  Avatar,
  Badge,
  Breadcrumb,
  Button,
  Dropdown,
  Layout,
  Menu,
  Space,
  Tag,
  Tooltip,
  Typography,
} from 'antd';
import type { MenuProps } from 'antd';
import {
  ApiOutlined,
  ApartmentOutlined,
  ClockCircleOutlined,
  AppstoreOutlined,
  BellOutlined,
  ClusterOutlined,
  DashboardOutlined,
  LogoutOutlined,
  RobotOutlined,
  SafetyCertificateOutlined,
  SettingOutlined,
  ShopOutlined,
  ShoppingCartOutlined,
  UserOutlined,
} from '@ant-design/icons';

const { Header, Sider, Content } = Layout;

const menuItems: MenuProps['items'] = [
  { key: '/overview', icon: <DashboardOutlined />, label: '运营总览' },
  { key: '/data-explorer', icon: <ApiOutlined />, label: '数据浏览' },
  { key: '/sync-tasks', icon: <ClockCircleOutlined />, label: '定时任务' },
  { key: '/stores', icon: <ShopOutlined />, label: '店铺管理' },
  { key: '/products', icon: <AppstoreOutlined />, label: '商品管理' },
  { key: '/orders', icon: <ShoppingCartOutlined />, label: '订单管理' },
  { key: '/agent-tasks', icon: <RobotOutlined />, label: 'Agent 任务' },
  { key: '/approvals', icon: <SafetyCertificateOutlined />, label: '审批中心' },
  {
    key: 'system',
    icon: <SettingOutlined />,
    label: '系统',
    children: [
      { key: '/architecture', icon: <ClusterOutlined />, label: '产品信息架构' },
      { key: '/settings', icon: <SettingOutlined />, label: '系统设置' },
    ],
  },
];

const breadcrumbNameMap: Record<string, string> = {
  '/overview': '运营总览',
  '/data-explorer': '数据浏览',
  '/sync-tasks': '定时任务',
  '/stores': '店铺管理',
  '/products': '商品管理',
  '/orders': '订单管理',
  '/agent-tasks': 'Agent 任务',
  '/approvals': '审批中心',
  '/architecture': '产品信息架构',
  '/settings': '系统设置',
};

/** 主框架：左侧菜单 + 顶部栏 + 内容区。阶段 0 原型，不含真实鉴权。 */
export default function AppLayout() {
  const [collapsed, setCollapsed] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();

  const selectedKeys = useMemo(() => [location.pathname], [location.pathname]);

  const breadcrumbItems = useMemo(() => {
    const name = breadcrumbNameMap[location.pathname];
    return [
      { title: <Link to="/overview">工作台</Link> },
      ...(name ? [{ title: name }] : []),
    ];
  }, [location.pathname]);

  const userMenu: MenuProps['items'] = [
    { key: 'profile', icon: <UserOutlined />, label: '账号设置' },
    { type: 'divider' },
    { key: 'logout', icon: <LogoutOutlined />, label: '退出登录（原型）' },
  ];

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Sider
        collapsible
        collapsed={collapsed}
        onCollapse={setCollapsed}
        width={220}
        theme="dark"
      >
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
          defaultOpenKeys={['system']}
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
          }}
        >
          <Breadcrumb items={breadcrumbItems} />
          <Space size="middle">
            <Tag color="gold">阶段 0 · 原型（Mock 数据）</Tag>
            <Tooltip title="通知（原型占位）">
              <Badge count={3} size="small">
                <Button type="text" icon={<BellOutlined />} />
              </Badge>
            </Tooltip>
            <Dropdown
              menu={{
                items: userMenu,
                onClick: ({ key }) => {
                  if (key === 'logout') navigate('/login');
                },
              }}
            >
              <Space style={{ cursor: 'pointer' }}>
                <Avatar size="small" icon={<UserOutlined />} />
                <Typography.Text>运营团队 · 管理员</Typography.Text>
              </Space>
            </Dropdown>
          </Space>
        </Header>

        <Content style={{ margin: 16 }}>
          <div
            style={{
              background: '#fff',
              borderRadius: 8,
              padding: 20,
              minHeight: 'calc(100vh - 88px)',
            }}
          >
            <Outlet />
          </div>
        </Content>
      </Layout>
    </Layout>
  );
}
