import { useEffect, useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Form,
  Input,
  Popconfirm,
  Select,
  Space,
  Tag,
  Typography,
  message,
} from 'antd';
import { KeyOutlined } from '@ant-design/icons';
import { useSession } from '../context/SessionContext';
import {
  deleteAppCredential,
  getAppCredential,
  saveAppCredential,
  testAppCredential,
} from '../api/platformCredentials';
import type { AppCredentialView } from '../api/platformCredentials';

const modeOptions = [
  { value: 'platform_managed', label: '平台统一应用凭证（PLATFORM_MANAGED，推荐）' },
  { value: 'organization_managed', label: '组织自带应用凭证（ORGANIZATION_MANAGED）' },
];

export default function PlatformCredentials() {
  const { api } = useSession();
  const [view, setView] = useState<AppCredentialView | null>(null);
  const [loading, setLoading] = useState(false);
  const [form] = Form.useForm();

  const load = async () => {
    setLoading(true);
    try {
      const v = await getAppCredential(api, 'shopee');
      setView(v);
    } catch (e) {
      message.error(`读取应用凭证失败：${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const onSave = async (values: { partner_id: string; app_secret: string; mode: string; oauth_callback_uri?: string }) => {
    setLoading(true);
    try {
      const v = await saveAppCredential(api, 'shopee', {
        partner_id: values.partner_id,
        app_secret: values.app_secret,
        mode: values.mode,
        oauth_callback_uri: values.oauth_callback_uri || null,
      });
      setView(v);
      form.resetFields(['app_secret']);
      message.success('应用凭证已加密保存（接口仅返回掩码）');
    } catch (e) {
      message.error(`保存失败：${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  };

  const onTest = async () => {
    try {
      await testAppCredential(api, 'shopee');
      message.info('结构校验通过；真实连通性 = NOT VERIFIED（需真实凭证 + 联网）');
    } catch (e) {
      message.error(`校验失败：${(e as Error).message}`);
    }
  };

  const onDelete = async () => {
    setLoading(true);
    try {
      await deleteAppCredential(api, 'shopee');
      message.success('应用凭证已删除');
      await load();
    } catch (e) {
      message.error(`删除失败：${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div>
      <Typography.Title level={4}>
        <KeyOutlined /> 平台应用凭证（Shopee Partner / App）
      </Typography.Title>
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="应用凭证（Partner ID + App Secret）加密存储于数据库，接口仅返回掩码；请勿在浏览器持久化 Secret。"
        description="保存后，可在「店铺管理」点击 OAuth 授权，用测试店铺登录并授权，Token 将自动加密保存。真实 OAuth/连通性需真实 Shopee 应用，未验证前标注 NOT VERIFIED。"
      />

      <Card title="当前配置" style={{ marginBottom: 16 }} loading={loading}>
        {view?.configured ? (
          <Descriptions column={2} size="small">
            <Descriptions.Item label="状态">
              <Tag color="green">已配置</Tag>
            </Descriptions.Item>
            <Descriptions.Item label="模式">{view.mode}</Descriptions.Item>
            <Descriptions.Item label="Partner ID">{view.partner_id}</Descriptions.Item>
            <Descriptions.Item label="App Secret">{view.app_secret_masked}</Descriptions.Item>
            <Descriptions.Item label="回调 URI">{view.oauth_callback_uri || '（使用服务端默认）'}</Descriptions.Item>
            <Descriptions.Item label="密钥版本">{view.encryption_key_version}</Descriptions.Item>
          </Descriptions>
        ) : (
          <Typography.Text type="secondary">尚未配置应用凭证。</Typography.Text>
        )}
        <Space style={{ marginTop: 12 }}>
          <Button onClick={onTest} disabled={!view?.configured}>
            结构校验
          </Button>
          <Popconfirm title="确认删除应用凭证？" onConfirm={onDelete} disabled={!view?.configured}>
            <Button danger disabled={!view?.configured}>
              删除
            </Button>
          </Popconfirm>
        </Space>
      </Card>

      <Card title={view?.configured ? '更新应用凭证' : '配置应用凭证'}>
        <Form form={form} layout="vertical" onFinish={onSave} initialValues={{ mode: 'platform_managed' }}>
          <Form.Item name="partner_id" label="Partner ID / App ID" rules={[{ required: true, message: '请输入 Partner ID' }]}>
            <Input placeholder="如 1234567（数字）" />
          </Form.Item>
          <Form.Item name="app_secret" label="Partner Key / App Secret" rules={[{ required: true, message: '请输入 App Secret' }]}>
            <Input.Password placeholder="仅提交后端加密，前端不持久化" autoComplete="off" />
          </Form.Item>
          <Form.Item name="mode" label="凭证模式">
            <Select options={modeOptions} />
          </Form.Item>
          <Form.Item name="oauth_callback_uri" label="OAuth 回调 URI（可选）">
            <Input placeholder="https://<你的域名>/api/v1/oauth/callback" />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={loading}>
            保存（加密入库）
          </Button>
        </Form>
      </Card>
    </div>
  );
}
