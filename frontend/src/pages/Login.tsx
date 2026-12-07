import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Alert, Button, Card, Checkbox, Divider, Form, Input, Typography, message } from 'antd';
import { ApartmentOutlined, ExperimentOutlined, LockOutlined, MailOutlined } from '@ant-design/icons';
import { useSession } from '../context/SessionContext';

/**
 * 登录页（P2.7-004 工作台）。
 *
 * ⚠️ Mock 演示登录：不含真实鉴权。真实鉴权（邀请制注册 / 组织成员）由后端实现；
 * 本页仅演示登录交互，任意合法邮箱 + 密码即可进入工作台（Mock 会话，仅内存）。
 */
export default function Login() {
  const navigate = useNavigate();
  const { login } = useSession();
  const [loading, setLoading] = useState(false);

  const submit = async (values: { email: string; password: string }) => {
    setLoading(true);
    try {
      await login(values.email, values.password);
      message.success('Mock 登录成功，进入工作台');
      navigate('/overview');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '登录失败');
    } finally {
      setLoading(false);
    }
  };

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
          type="warning"
          showIcon
          icon={<ExperimentOutlined />}
          style={{ marginBottom: 16 }}
          message="Mock 演示登录（不含真实鉴权）"
          description="任意有效邮箱 + 密码即可进入工作台演示。会话令牌仅存内存，不写入 LocalStorage。"
        />

        <Form
          layout="vertical"
          requiredMark={false}
          initialValues={{ email: 'owner@starlight.example', password: 'demo1234' }}
          onFinish={submit}
        >
          <Form.Item
            label="工作邮箱"
            name="email"
            rules={[{ required: true, type: 'email', message: '请输入有效邮箱' }]}
          >
            <Input prefix={<MailOutlined />} placeholder="you@company.com" size="large" />
          </Form.Item>
          <Form.Item label="密码" name="password" rules={[{ required: true, message: '请输入密码' }]}>
            <Input.Password prefix={<LockOutlined />} placeholder="请输入密码" size="large" />
          </Form.Item>
          <Form.Item>
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <Checkbox>记住我（演示不持久化）</Checkbox>
              <a>忘记密码？</a>
            </div>
          </Form.Item>
          <Button type="primary" htmlType="submit" size="large" block loading={loading}>
            登录
          </Button>
        </Form>

        <Divider plain style={{ margin: '12px 0' }}>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            还没有账号？
          </Typography.Text>
        </Divider>
        <div style={{ textAlign: 'center' }}>
          <Link to="/register">使用邀请码注册组织 →</Link>
        </div>
      </Card>
    </div>
  );
}
