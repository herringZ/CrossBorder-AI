import { useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Drawer,
  Modal,
  Popconfirm,
  Space,
  Steps,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import type { TableColumnsType } from 'antd';
import { LinkOutlined, PlusOutlined, ReloadOutlined, SyncOutlined } from '@ant-design/icons';
import { mockStores } from '../data/mock';
import type { AuthStatus, StoreRow } from '../types';

const authStatusMeta: Record<AuthStatus, { color: string; text: string }> = {
  active: { color: 'green', text: '授权有效' },
  expiring: { color: 'orange', text: '即将过期' },
  expired: { color: 'red', text: '已失效' },
};

/**
 * 店铺管理原型。
 * 授权入口仅为交互占位：真实 OAuth 由后端/ Platform 层完成（见 T003），
 * 前端只发起跳转，不接触、不落库任何 Shopee Token。
 */
export default function Stores() {
  const [oauthOpen, setOauthOpen] = useState(false);
  const [detail, setDetail] = useState<StoreRow | null>(null);

  const handleSync = (store: StoreRow) => {
    message.success(`已提交「${store.name}」同步请求（原型，未真正调用 Shopee API）`);
  };

  const columns: TableColumnsType<StoreRow> = [
    {
      title: '店铺',
      dataIndex: 'name',
      key: 'name',
      render: (text: string, row) => (
        <a onClick={() => setDetail(row)}>{text}</a>
      ),
    },
    { title: '平台', dataIndex: 'platform', key: 'platform', width: 90 },
    { title: 'Shop ID', dataIndex: 'shopId', key: 'shopId', width: 130 },
    { title: '站点', dataIndex: 'region', key: 'region', width: 120 },
    {
      title: '授权状态',
      dataIndex: 'authStatus',
      key: 'authStatus',
      width: 110,
      render: (s: AuthStatus) => <Tag color={authStatusMeta[s].color}>{authStatusMeta[s].text}</Tag>,
    },
    { title: 'Access Token 到期', dataIndex: 'tokenExpiresAt', key: 'tokenExpiresAt', width: 170 },
    { title: '最近同步', dataIndex: 'lastSyncAt', key: 'lastSyncAt', width: 160 },
    {
      title: '操作',
      key: 'actions',
      width: 220,
      render: (_, row) => (
        <Space>
          <Popconfirm
            title="发起同步"
            description="原型演示，不会真实调用 Shopee API。"
            onConfirm={() => handleSync(row)}
          >
            <Button size="small" icon={<SyncOutlined />}>
              同步
            </Button>
          </Popconfirm>
          <Button size="small" icon={<ReloadOutlined />} onClick={() => setOauthOpen(true)}>
            重新授权
          </Button>
          <Button size="small" type="link" onClick={() => setDetail(row)}>
            详情
          </Button>
        </Space>
      ),
    },
  ];

  return (
    <div>
      <div className="page-header">
        <h2>店铺管理</h2>
        <div className="sub">Shopee 店铺授权、同步与健康状态 · 数据为原型示例（Mock）</div>
      </div>

      <Alert
        type="warning"
        showIcon
        style={{ marginBottom: 16 }}
        message="Token 安全边界"
        description="Shopee Access Token 由服务端加密保存，Web 前端不展示、不持有明文；「重新授权」仅跳转 OAuth 授权，不在前端处理 Token（对应工程约束 4）。"
      />

      <Card
        size="small"
        title={`店铺列表（${mockStores.length}）`}
        extra={
          <Space>
            <Button icon={<LinkOutlined />} onClick={() => setOauthOpen(true)}>
              授权流程说明
            </Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setOauthOpen(true)}>
              新增店铺授权
            </Button>
          </Space>
        }
      >
        <Table rowKey="key" size="middle" columns={columns} dataSource={mockStores} />
      </Card>

      {/* 新增 / 重新授权：OAuth 流程占位 */}
      <Modal
        open={oauthOpen}
        title="Shopee 店铺授权（OAuth 流程）"
        onCancel={() => setOauthOpen(false)}
        footer={[
          <Button key="cancel" onClick={() => setOauthOpen(false)}>
            取消
          </Button>,
          <Button
            key="ok"
            type="primary"
            icon={<LinkOutlined />}
            onClick={() => {
              setOauthOpen(false);
              message.info('原型：真实环境将跳转 Shopee 授权页（由后端构造授权 URL，回调换 Token）');
            }}
          >
            前往 Shopee 授权
          </Button>,
        ]}
      >
        <Typography.Paragraph type="secondary">
          授权由后端 / Platform 层完成（见 T003 Shopee OAuth 验证）。前端只负责发起跳转与展示结果，不接触 Token。
        </Typography.Paragraph>
        <Steps
          direction="vertical"
          size="small"
          current={0}
          items={[
            { title: '跳转 Shopee 授权页', description: '后端构造带 state 的授权 URL，前端跳转' },
            { title: '用户同意授权', description: '在 Shopee 侧选择店铺并确认权限范围' },
            { title: '回调换取 Token', description: '后端接收 code 并换取 Access/Refresh Token（加密保存）' },
            { title: '完成绑定', description: '店铺出现在列表并开始首次同步' },
          ]}
        />
      </Modal>

      {/* 店铺详情抽屉 */}
      <Drawer
        open={detail !== null}
        title={detail ? detail.name : '店铺详情'}
        width={420}
        onClose={() => setDetail(null)}
      >
        {detail && (
          <Descriptions column={1} bordered size="small">
            <Descriptions.Item label="平台">{detail.platform}</Descriptions.Item>
            <Descriptions.Item label="Shop ID">{detail.shopId}</Descriptions.Item>
            <Descriptions.Item label="站点">{detail.region}</Descriptions.Item>
            <Descriptions.Item label="授权状态">
              <Tag color={authStatusMeta[detail.authStatus].color}>
                {authStatusMeta[detail.authStatus].text}
              </Tag>
            </Descriptions.Item>
            <Descriptions.Item label="Access Token 到期">{detail.tokenExpiresAt}</Descriptions.Item>
            <Descriptions.Item label="最近同步">{detail.lastSyncAt}</Descriptions.Item>
            <Descriptions.Item label="商品数">{detail.productCount}</Descriptions.Item>
            <Descriptions.Item label="今日订单">{detail.orderCountToday}</Descriptions.Item>
            <Descriptions.Item label="凭据存储">服务端加密保存（前端不可见）</Descriptions.Item>
          </Descriptions>
        )}
      </Drawer>
    </div>
  );
}
