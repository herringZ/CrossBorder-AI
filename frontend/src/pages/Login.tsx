import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Alert, Button, Card, Divider, Form, Input, Typography, message } from 'antd';
import { ApartmentOutlined, CloudServerOutlined, ExperimentOutlined, LockOutlined, MailOutlined } from '@ant-design/icons';
import { useSession } from '../context/SessionContext';

/**
 * 登录页（P2.8-04）。
 *
 * - 主体：**真实登录**（`POST /api/v1/auth/login`），失败显式提示，绝不伪造登录态。
 * - 开发环境额外提供「演示模式（Mock）」入口；**生产构建默认禁用 Mock**（见 config.ts）。
 */
export default function Login() {
  const navigate = useNavigate();
  const { login, loginDemo, mockAllowed } = useSession();
  const [loading, setLoading] = useState(false);
  const [demoLoading, setDemoLoading] = useState(false);

  const submit = async (values: { email: string; password: string }) => {
    setLoading(true);
    try {
      await login(values.email, values.password);
      message.success('登录成功');
      navigate('/overview');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '登录失败');
    } finally {
      setLoading(false);
    }
  };

  const enterDemo = async () => {
    setDemoLoading(true);
    try {
      await loginDemo();
      message.info('已进入演示模式（Mock 数据，不含真实鉴权）');
      navigate('/overview');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '无法进入演示模式');
    } finally {
      setDemoLoading(false);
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
          type="info"
          showIcon
          icon={<CloudServerOutlined />}
          style={{ marginBottom: 16 }}
          message="真实登录（Live）"
          description="使用已注册的企业账号登录；出于安全，访问/刷新令牌仅存于内存、不写入 LocalStorage 或日志，刷新或关闭页面后需重新登录（L5 安全权衡）。后端不可用时会明确报错，不会回退演示数据。"
        />

        <Form
          layout="vertical"
          requiredMark={false}
          onFinish={submit}
        >
          <Form.Item
            label="工作邮箱"
            name="email"
            rules={[{ required: true, type: 'email', message: '请输入有效邮箱' }]}
          >
            <Input prefix={<MailOutlined />} placeholder="you@company.com" size="large" autoComplete="username" />
          </Form.Item>
          <Form.Item label="密码" name="password" rules={[{ required: true, message: '请输入密码' }]}>
            <Input.Password prefix={<LockOutlined />} placeholder="请输入密码" size="large" autoComplete="current-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" size="large" block loading={loading}>
            登录
          </Button>
        </Form>

        <Divider plain style={{ margin: '16px 0 8px' }}>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            还没有账号？
          </Typography.Text>
        </Divider>
        <div style={{ textAlign: 'center' }}>
          <Link to="/register">使用邀请码注册组织 →</Link>
        </div>

        {mockAllowed && (
          <>
            <Divider dashed style={{ margin: '20px 0 12px' }}>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                开发环境
              </Typography.Text>
            </Divider>
            <Button icon={<ExperimentOutlined />} block onClick={enterDemo} loading={demoLoading}>
              以演示模式浏览（Mock 数据，不含真实鉴权）
            </Button>
            <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8, marginBottom: 0, textAlign: 'center' }}>
              Mock 仅用于无后端时的界面演示，生产构建默认禁用。
            </Typography.Paragraph>
          </>
        )}
      </Card>
    </div>
  );
}
