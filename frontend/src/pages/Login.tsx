import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Divider,
  Form,
  Input,
  Space,
  Tabs,
  Typography,
  message,
} from 'antd';
import { ApartmentOutlined, LockOutlined, MailOutlined, UserOutlined } from '@ant-design/icons';

/** 登录原型：账号密码 / 企业 SSO 两种入口，仅为界面演示，不含真实鉴权。 */
export default function Login() {
  const navigate = useNavigate();
  const [loading, setLoading] = useState(false);

  const submit = () => {
    setLoading(true);
    message.loading({ content: '原型登录中…', key: 'login' });
    setTimeout(() => {
      setLoading(false);
      message.success({ content: '原型登录成功，进入工作台', key: 'login' });
      navigate('/overview');
    }, 500);
  };

  const accountForm = (
    <Form layout="vertical" onFinish={submit} requiredMark={false}>
      <Form.Item
        label="工作邮箱"
        name="email"
        rules={[{ required: true, type: 'email', message: '请输入有效邮箱' }]}
      >
        <Input prefix={<MailOutlined />} placeholder="you@company.com" size="large" />
      </Form.Item>
      <Form.Item
        label="密码"
        name="password"
        rules={[{ required: true, message: '请输入密码' }]}
      >
        <Input.Password prefix={<LockOutlined />} placeholder="请输入密码" size="large" />
      </Form.Item>
      <Form.Item>
        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
          <Checkbox>记住我</Checkbox>
          <a>忘记密码？</a>
        </div>
      </Form.Item>
      <Button type="primary" htmlType="submit" size="large" block loading={loading}>
        登录
      </Button>
    </Form>
  );

  const ssoForm = (
    <Space direction="vertical" style={{ width: '100%' }} size="middle">
      <Typography.Text type="secondary">
        使用企业身份提供方（SSO）登录，适用于团队统一账号管理。
      </Typography.Text>
      <Button size="large" block icon={<UserOutlined />} onClick={submit}>
        企业 SSO 登录
      </Button>
    </Space>
  );

  return (
    <div className="auth-page">
      <Card className="auth-card" styles={{ body: { padding: 32 } }}>
        <div className="auth-brand">
          <span className="brand-logo">
            <ApartmentOutlined />
          </span>
          <h1>CrossBorder AI</h1>
          <p>面向跨境电商卖家的 AI 运营工作台</p>
        </div>

        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="阶段 0 原型：登录不含真实鉴权"
          description="点击登录直接进入原型工作台；真实鉴权由后端实现。"
        />

        <Tabs
          items={[
            { key: 'account', label: '账号登录', children: accountForm },
            { key: 'sso', label: '企业 SSO', children: ssoForm },
          ]}
        />

        <Divider plain style={{ margin: '12px 0' }}>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            还没有账号？
          </Typography.Text>
        </Divider>
        <div style={{ textAlign: 'center' }}>
          <Link to="/activate">使用激活码激活组织 →</Link>
        </div>
      </Card>
    </div>
  );
}
