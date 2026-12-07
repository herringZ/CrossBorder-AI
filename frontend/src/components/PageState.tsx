import type { ReactNode } from 'react';
import { Alert, Button, Empty, Result, Space, Spin, Tag, Typography } from 'antd';
import { CloudServerOutlined, ExperimentOutlined, ReloadOutlined } from '@ant-design/icons';
import type { DataSource } from '../types';

/** 加载态 */
export function LoadingBlock({ tip = '加载中…' }: { tip?: string }) {
  return (
    <div style={{ padding: 56, textAlign: 'center' }}>
      <Spin size="large" />
      <div style={{ marginTop: 12, color: '#8c8c8c' }}>{tip}</div>
    </div>
  );
}

/** 错误态（含重试） */
export function ErrorBlock({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <Result
      status="error"
      title="加载失败"
      subTitle={message}
      extra={
        onRetry ? (
          <Button key="retry" icon={<ReloadOutlined />} onClick={onRetry}>
            重试
          </Button>
        ) : undefined
      }
    />
  );
}

/** 空态 */
export function EmptyBlock({ description = '暂无数据' }: { description?: ReactNode }) {
  return (
    <div style={{ padding: 40 }}>
      <Empty description={description} />
    </div>
  );
}

/** 无权限（403）提示 */
export function PermissionDenied({ message = '当前角色无权访问此页面或执行该操作。' }: { message?: string }) {
  return <Result status="403" title="权限不足" subTitle={message} />;
}

/** Mock 数据标识（醒目金黄色） */
export function MockTag() {
  return (
    <Tag icon={<ExperimentOutlined />} color="gold">
      Mock
    </Tag>
  );
}

/** 数据源标识 */
export function DataSourceTag({ dataSource }: { dataSource: DataSource }) {
  if (dataSource === 'live') {
    return (
      <Tag icon={<CloudServerOutlined />} color="green">
        Live · 真实后端
      </Tag>
    );
  }
  return (
    <Tag icon={<ExperimentOutlined />} color="gold">
      Mock 演示（生产禁用）
    </Tag>
  );
}

/** 只读页面提示条 */
export function ReadOnlyAlert({ children }: { children?: ReactNode }) {
  return (
    <Alert
      type="info"
      showIcon
      style={{ marginBottom: 16 }}
      message="只读页面"
      description={
        children ?? (
          <Typography.Text type="secondary">
            本页仅做只读展示（不提供任何写操作）。买家/收件人 PII 默认脱敏；数据来源以页面顶部标识为准。
          </Typography.Text>
        )
      }
    />
  );
}

/** 页面标题 */
export function PageHeader({ title, sub, extra }: { title: string; sub?: ReactNode; extra?: ReactNode }) {
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 16, gap: 12 }}>
      <div>
        <Typography.Title level={4} style={{ margin: 0 }}>
          {title}
        </Typography.Title>
        {sub ? (
          <div style={{ color: '#8c8c8c', fontSize: 13, marginTop: 4 }}>{sub}</div>
        ) : null}
      </div>
      {extra ? <Space wrap>{extra}</Space> : null}
    </div>
  );
}
