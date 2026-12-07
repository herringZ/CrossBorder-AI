import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Alert, Button, Card, Form, Input, Result, Typography, message } from 'antd';
import { ApartmentOutlined, ExperimentOutlined, IdcardOutlined, LockOutlined, MailOutlined } from '@ant-design/icons';
import { useSession } from '../context/SessionContext';

interface RegisterValues {
  inviteCode: string;
  email: string;
  displayName: string;
  password: string;
  confirm: string;
}

/**
 * 注册页（邀请制，P2.7-004）。
 *
 * ⚠️ Mock 演示：邀请码不真正校验（仅校验非空）；真实环境由后端核销邀请码并创建组织/成员。
 */
export default function Register() {
  const navigate = useNavigate();
  const { register } = useSession();
  const [loading, setLoading] = useState(false);
  const [done, setDone] = useState(false);

  const submit = async (values: RegisterValues) => {
    setLoading(true);
    try {
      await register({
        inviteCode: values.inviteCode,
        email: values.email,
        displayName: values.displayName,
        password: values.password,
      });
      message.success('Mock 注册成功');
      setDone(true);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '注册失败');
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
          <h1>邀请制注册</h1>
          <p>使用组织邀请码加入 CrossBorder AI</p>
        </div>

        {done ? (
          <Result
            status="success"
            title="注册成功（Mock）"
            subTitle="已创建账号（演示）。真实环境将由后端核销邀请码并建立组织成员关系。"
            extra={[
              <Button type="primary" key="login" onClick={() => navigate('/login')}>
                去登录
              </Button>,
            ]}
          />
        ) : (
          <>
            <Alert
              type="warning"
              showIcon
              icon={<ExperimentOutlined />}
              style={{ marginBottom: 16 }}
              message="Mock 演示：邀请码不真实校验"
              description="真实注册需后端核销邀请码、创建组织成员；本页仅演示交互。"
            />
            <Form layout="vertical" requiredMark={false} onFinish={submit}>
              <Form.Item
                label="组织邀请码"
                name="inviteCode"
                rules={[{ required: true, message: '请输入邀请码' }]}
              >
                <Input prefix={<IdcardOutlined />} placeholder="INV-XXXX-XXXX" size="large" />
              </Form.Item>
              <Form.Item
                label="工作邮箱"
                name="email"
                rules={[{ required: true, type: 'email', message: '请输入有效邮箱' }]}
              >
                <Input prefix={<MailOutlined />} placeholder="you@company.com" size="large" />
              </Form.Item>
              <Form.Item
                label="显示名称"
                name="displayName"
                rules={[{ required: true, message: '请输入显示名称' }]}
              >
                <Input placeholder="例如：林知行" size="large" />
              </Form.Item>
              <Form.Item
                label="设置密码"
                name="password"
                rules={[{ required: true, min: 8, message: '密码至少 8 位' }]}
              >
                <Input.Password prefix={<LockOutlined />} placeholder="至少 8 位" size="large" />
              </Form.Item>
              <Form.Item
                label="确认密码"
                name="confirm"
                dependencies={['password']}
                rules={[
                  { required: true, message: '请再次输入密码' },
                  ({ getFieldValue }) => ({
                    validator(_, value) {
                      if (!value || getFieldValue('password') === value) return Promise.resolve();
                      return Promise.reject(new Error('两次输入的密码不一致'));
                    },
                  }),
                ]}
              >
                <Input.Password prefix={<LockOutlined />} placeholder="再次输入密码" size="large" />
              </Form.Item>
              <Button type="primary" htmlType="submit" size="large" block loading={loading}>
                注册
              </Button>
            </Form>

            <div style={{ textAlign: 'center', marginTop: 16 }}>
              <Typography.Text type="secondary" style={{ fontSize: 13 }}>
                已有账号？
              </Typography.Text>{' '}
              <Link to="/login">返回登录</Link>
            </div>
          </>
        )}
      </Card>
    </div>
  );
}
