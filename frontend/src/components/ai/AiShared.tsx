import type { ReactNode } from 'react';
import { Alert, Descriptions, Empty, Space, Table, Tag, Typography } from 'antd';
import type { TableColumnsType } from 'antd';
import {
  CheckCircleOutlined,
  CloudServerOutlined,
  CloseCircleOutlined,
  ExperimentOutlined,
  WarningOutlined,
} from '@ant-design/icons';
import type { AgentMessagePayload, AnalysisFinding } from '../../types';

/** 严重度 -> AntD 颜色。 */
export function severityColor(severity?: string): string {
  if (severity === 'critical') return 'red';
  if (severity === 'warning') return 'orange';
  return 'blue';
}

export function SeverityTag({ severity }: { severity?: string }) {
  return <Tag color={severityColor(severity)}>{severity || 'info'}</Tag>;
}

const PRIORITY_COLOR: Record<string, string> = {
  critical: 'red',
  high: 'orange',
  medium: 'gold',
  low: 'default',
};

export function PriorityTag({ priority }: { priority?: string }) {
  return <Tag color={PRIORITY_COLOR[priority || 'medium'] || 'default'}>{priority || 'medium'}</Tag>;
}

const SUGGESTION_STATUS_COLOR: Record<string, string> = {
  pending: 'processing',
  accepted: 'blue',
  dismissed: 'default',
  completed: 'green',
};

export function SuggestionStatusTag({ status }: { status?: string }) {
  return <Tag color={SUGGESTION_STATUS_COLOR[status || ''] || 'default'}>{status || '-'}</Tag>;
}

const REPORT_STATUS_COLOR: Record<string, string> = {
  ready: 'green',
  stale: 'orange',
  failed: 'red',
  pending: 'processing',
};

const REPORT_STATUS_LABEL: Record<string, string> = {
  ready: 'READY·就绪',
  stale: 'STALE·过期',
  failed: 'FAILED·失败',
  pending: 'PENDING·生成中',
};

export function ReportStatusTag({ status }: { status?: string }) {
  return <Tag color={REPORT_STATUS_COLOR[status || ''] || 'default'}>{REPORT_STATUS_LABEL[status || ''] || status || '-'}</Tag>;
}

/** 数据来源 / Mock 标识（Mock=金色醒目；Live=绿色真实后端）。 */
export function AiSourceTag({ isMock, dataSource }: { isMock?: boolean; dataSource?: string }) {
  if (isMock) {
    return (
      <Tag icon={<ExperimentOutlined />} color="gold">
        Mock · {dataSource || 'mock'}
      </Tag>
    );
  }
  return (
    <Tag icon={<CloudServerOutlined />} color="green">
      Live · {dataSource || 'stats_api'}
    </Tag>
  );
}

/** 数据依据 / 截止时间 / 来源 / 校验 + 告警与限制。 */
export function EvidencePanel({
  dataAsOf,
  dataSource,
  isMock,
  verified,
  warnings,
  limitations,
}: {
  dataAsOf?: string | null;
  dataSource?: string;
  isMock?: boolean;
  verified?: boolean;
  warnings?: string[] | null;
  limitations?: string[] | null;
}) {
  return (
    <div>
      <Descriptions size="small" column={2} bordered style={{ marginBottom: 8 }}>
        <Descriptions.Item label="数据截止（data_as_of）">
          {dataAsOf ? dataAsOf : <Typography.Text type="danger">未知 / 已过期（无成功同步）</Typography.Text>}
        </Descriptions.Item>
        <Descriptions.Item label="来源（data_source）">{dataSource || 'stats_api'}</Descriptions.Item>
        <Descriptions.Item label="数据模式">
          <AiSourceTag isMock={isMock} dataSource={dataSource} />
        </Descriptions.Item>
        <Descriptions.Item label="叙述校验">
          {verified ? (
            <Tag icon={<CheckCircleOutlined />} color="green">
              数字可核对
            </Tag>
          ) : (
            <Tag icon={<CloseCircleOutlined />} color="red">
              存在未验证数字
            </Tag>
          )}
        </Descriptions.Item>
      </Descriptions>
      {(warnings || []).length > 0 && (
        <Alert
          type="warning"
          showIcon
          icon={<WarningOutlined />}
          style={{ marginBottom: 6 }}
          message="告警"
          description={
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {(warnings || []).map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          }
        />
      )}
      {(limitations || []).length > 0 && (
        <Alert
          type="info"
          showIcon
          message="限制与未验证声明"
          description={
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {(limitations || []).map((l, i) => (
                <li key={i}>{l}</li>
              ))}
            </ul>
          }
        />
      )}
    </div>
  );
}

/** 规则结论列表（可追溯 metric_refs + 建议动作）。 */
export function FindingList({ findings }: { findings: AnalysisFinding[] }) {
  if (!findings || findings.length === 0) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无规则结论" />;
  }
  return (
    <Space direction="vertical" style={{ width: '100%' }}>
      {findings.map((f) => (
        <div key={f.code} style={{ border: '1px solid #f0f0f0', borderRadius: 6, padding: '8px 12px' }}>
          <Space wrap>
            <SeverityTag severity={f.severity} />
            <Typography.Text strong>{f.title}</Typography.Text>
          </Space>
          <div style={{ color: '#595959', marginTop: 4 }}>{f.detail}</div>
          {(f.metric_refs || []).length > 0 && (
            <div style={{ marginTop: 4 }}>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                依据：
              </Typography.Text>
              {(f.metric_refs || []).map((m) => (
                <Tag key={m} style={{ fontFamily: 'monospace' }}>
                  {m}
                </Tag>
              ))}
            </div>
          )}
          {f.recommended_action && (
            <div style={{ marginTop: 4 }}>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                建议动作：
              </Typography.Text>
              <Typography.Text>{f.recommended_action}</Typography.Text>
            </div>
          )}
        </div>
      ))}
    </Space>
  );
}

function fmtMetricValue(value: unknown): string {
  if (value === null || value === undefined) return '缺失';
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }
  return String(value);
}

interface MetricRow {
  key: string;
  metric: string;
  value: string;
}

/** 指标表（全部来自后端 stats API 的聚合结果；缺失显示「缺失」而非 0）。 */
export function MetricsTable({ metrics }: { metrics: Record<string, unknown> }) {
  const rows: MetricRow[] = Object.entries(metrics || {}).map(([metric, value]) => ({
    key: metric,
    metric,
    value: fmtMetricValue(value),
  }));
  const columns: TableColumnsType<MetricRow> = [
    { title: '指标（metric_id）', dataIndex: 'metric', key: 'metric', render: (v: string) => <span style={{ fontFamily: 'monospace' }}>{v}</span> },
    { title: '值（来自后端 stats API）', dataIndex: 'value', key: 'value' },
  ];
  return (
    <Table
      rowKey="key"
      size="small"
      columns={columns}
      dataSource={rows}
      pagination={false}
      locale={{ emptyText: '无指标数据' }}
    />
  );
}

/** 工具调用摘要（意图 / 工具 / 状态 / 耗时）。 */
export function ToolCallSummary({
  intent,
  tool,
  status,
  latencyMs,
  dataSource,
  extra,
}: {
  intent?: string | null;
  tool?: string | null;
  status?: string;
  latencyMs?: number | null;
  dataSource?: string;
  extra?: ReactNode;
}) {
  const statusColor = status === 'degraded' ? 'orange' : status === 'rejected' || status === 'failed' ? 'red' : 'green';
  return (
    <Space wrap size={[4, 4]}>
      <Tag color="purple">意图：{intent || 'unknown'}</Tag>
      <Tag color="geekblue">工具：{tool || '（未调用）'}</Tag>
      <Tag color={statusColor}>状态：{status || '-'}</Tag>
      {dataSource && <Tag>{dataSource}</Tag>}
      {typeof latencyMs === 'number' && latencyMs > 0 && <Tag>{latencyMs}ms</Tag>}
      {extra}
    </Space>
  );
}

/** 小标题 */
export function SubTitle({ children }: { children: ReactNode }) {
  return (
    <Typography.Title level={5} style={{ margin: '12px 0 8px' }}>
      {children}
    </Typography.Title>
  );
}

/** payload -> EvidencePanel 便捷适配。 */
export function PayloadEvidence({ payload }: { payload: AgentMessagePayload | null }) {
  if (!payload) return null;
  return (
    <EvidencePanel
      dataAsOf={payload.data_as_of}
      dataSource={payload.data_source}
      isMock={payload.is_mock}
      verified={payload.verified}
      warnings={payload.warnings}
      limitations={payload.limitations}
    />
  );
}
