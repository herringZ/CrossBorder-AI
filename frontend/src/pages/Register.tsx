import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Alert, Button, Card, Form, Input, Typography, message } from 'antd';
import { ApartmentOutlined, IdcardOutlined, LockOutlined, MailOutlined } from '@ant-design/icons';
import { useSession } from '../context/SessionContext';

interface RegisterValues {
  inviteToken: string;
  email: string;
  displayName: string;
  password: string;
  confirm: string;
}

/**
 * 注册页（P2.8-04，邀请制优先）。
 *
 * 真实调用 `POST /api/v1/auth/register`：携带组织邀请令牌（invite_token）核销后创建账号并加入组织；
 * 注册成功即获得令牌并进入工作台。若组织开启“开放注册”，可留空邀请令牌（后端按配置处理）。
 * 失败显式报错（如 token 无效/邮箱已注册/需邀请），绝不伪造成功。
 */
export default function Register() {
  const navigate = useNavigate();
  const { register } = useSession();
  const [loading, setLoading] = useState(false);

  const submit = async (values: RegisterValues) => {
    setLoading(true);
    try {
      await register({
        invite_token: values.inviteToken.trim() || undefined,
        email: values.email,
        display_name: values.displayName,
        password: values.password,
      });
      message.success('注册成功，已登录');
      navigate('/overview');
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
          <p>使用组织邀请令牌加入 CrossBorder AI</p>
        </div>

        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="邀请令牌安全说明"
          description="邀请令牌由组织管理员在“账号与组织 → 成员”中生成，短时有效、一次性、仅存服务端 Hash。前端不持久化令牌。"
        />

        <Form layout="vertical" requiredMark={false} onFinish={submit}>
          <Form.Item
            label="组织邀请令牌"
            name="inviteToken"
            extra="若组织开启开放注册，可留空（由后端按配置处理）。"
          >
            <Input prefix={<IdcardOutlined />} placeholder="粘贴邀请邮件中的邀请令牌" size="large" autoComplete="off" />
          </Form.Item>
          <Form.Item
            label="工作邮箱"
            name="email"
            rules={[{ required: true, type: 'email', message: '请输入有效邮箱' }]}
          >
            <Input prefix={<MailOutlined />} placeholder="you@company.com" size="large" autoComplete="username" />
          </Form.Item>
          <Form.Item label="显示名称" name="displayName" rules={[{ required: true, message: '请输入显示名称' }]}>
            <Input placeholder="例如：林知行" size="large" />
          </Form.Item>
          <Form.Item
            label="设置密码"
            name="password"
            rules={[{ required: true, min: 8, message: '密码至少 8 位' }]}
          >
            <Input.Password prefix={<LockOutlined />} placeholder="至少 8 位" size="large" autoComplete="new-password" />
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
            <Input.Password prefix={<LockOutlined />} placeholder="再次输入密码" size="large" autoComplete="new-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" size="large" block loading={loading}>
            注册并登录
          </Button>
        </Form>

        <div style={{ textAlign: 'center', marginTop: 16 }}>
          <Typography.Text type="secondary" style={{ fontSize: 13 }}>
            已有账号？
          </Typography.Text>{' '}
          <Link to="/login">返回登录</Link>
        </div>
      </Card>
    </div>
  );
}
