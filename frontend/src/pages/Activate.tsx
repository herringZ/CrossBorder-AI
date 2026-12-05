import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Alert, Button, Card, Form, Input, Result, Typography, message } from 'antd';
import { ApartmentOutlined, KeyOutlined } from '@ant-design/icons';

/** 激活原型：组织 + 激活码激活（界面演示，激活码校验由后端完成）。 */
export default function Activate() {
  const navigate = useNavigate();
  const [loading, setLoading] = useState(false);
  const [activated, setActivated] = useState(false);

  const onFinish = () => {
    setLoading(true);
    message.loading({ content: '原型：提交激活…', key: 'activate' });
    setTimeout(() => {
      setLoading(false);
      message.success({ content: '原型激活成功', key: 'activate' });
      setActivated(true);
    }, 500);
  };

  return (
    <div className="auth-page">
      <Card className="auth-card" styles={{ body: { padding: 32 } }}>
        <div className="auth-brand">
          <span className="brand-logo">
            <ApartmentOutlined />
          </span>
          <h1>激活 CrossBorder AI</h1>
          <p>输入激活码，创建你的组织工作台</p>
        </div>

        {activated ? (
          <Result
            status="success"
            title="激活成功（原型）"
            subTitle="组织工作台已创建，可以开始登录使用。真实环境将由服务端校验激活码。"
            extra={[
              <Button type="primary" key="login" onClick={() => navigate('/login')}>
                去登录
              </Button>,
            ]}
          />
        ) : (
          <>
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 16 }}
              message="激活码安全说明"
              description="激活码仅由服务端保存其 Hash 值（对应 T006 模型设计），前端不存储明文，也不做真实校验。"
            />
            <Form layout="vertical" onFinish={onFinish} requiredMark={false}>
              <Form.Item
                label="激活码"
                name="code"
                rules={[{ required: true, message: '请输入激活码' }]}
              >
                <Input
                  prefix={<KeyOutlined />}
                  placeholder="XXXX-XXXX-XXXX-XXXX"
                  size="large"
                />
              </Form.Item>
              <Form.Item
                label="组织名称"
                name="org"
                rules={[{ required: true, message: '请输入组织名称' }]}
              >
                <Input placeholder="例如：星辰跨境电商" size="large" />
              </Form.Item>
              <Form.Item
                label="管理员邮箱"
                name="email"
                rules={[{ required: true, type: 'email', message: '请输入有效邮箱' }]}
              >
                <Input placeholder="admin@company.com" size="large" />
              </Form.Item>
              <Button type="primary" htmlType="submit" size="large" block loading={loading}>
                激活并创建组织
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
