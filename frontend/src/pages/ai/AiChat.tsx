import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert,
  Avatar,
  Button,
  Card,
  Col,
  Collapse,
  Empty,
  Input,
  List,
  Popconfirm,
  Row,
  Select,
  Space,
  Spin,
  Tag,
  Typography,
  message,
} from 'antd';
import {
  DeleteOutlined,
  ExperimentOutlined,
  MessageOutlined,
  PlusOutlined,
  RobotOutlined,
  SendOutlined,
  UserOutlined,
} from '@ant-design/icons';
import { Link } from 'react-router-dom';
import { useSession } from '../../context/SessionContext';
import { useAsync } from '../../hooks/useAsync';
import { listStores } from '../../api/workbench';
import {
  createAgentSession,
  deleteAgentSession,
  errorStatus,
  getAgentSession,
  listAgentExecutions,
  listAgentSessions,
  sendAgentMessage,
} from '../../api/ai';
import { DataSourceTag, ErrorBlock, LoadingBlock, PageHeader } from '../../components/PageState';
import { AiSourceTag, EvidencePanel, PayloadEvidence, ToolCallSummary } from '../../components/ai/AiShared';
import { fmtIso } from '../../utils/format';
import type { AgentExecution, AgentMessage, AgentSession, AgentTurnResult, WorkbenchStore } from '../../types';

const SUGGESTIONS = [
  '总览',
  '商品分析',
  '订单分析',
  '库存分析',
  '同步状态',
  '数据质量',
  '待办建议',
];

const TIME_RANGE_OPTIONS = [
  { value: 'snapshot', label: '当前快照（默认）' },
  { value: 'last7', label: '最近 7 天（口径提示）' },
  { value: 'last30', label: '最近 30 天（口径提示）' },
];

function statusColor(status?: string): string {
  if (status === 'degraded') return 'orange';
  if (status === 'rejected' || status === 'failed') return 'red';
  return 'green';
}

/** AI 对话页（P2.10-06）：自然语言 / 选店铺 / 时间范围 / 多轮 / 工具调用摘要 / 依据 / 截止时间 / 来源 / Mock-Live。 */
export default function AiChat() {
  const session = useSession();
  const { api, dataSource, orgEpoch, activeOrgRef } = session;

  const sessionsQ = useAsync(() => listAgentSessions(api), [dataSource, orgEpoch, activeOrgRef]);
  const storesQ = useAsync(() => listStores(api), [dataSource, orgEpoch, activeOrgRef]);
  const stores: WorkbenchStore[] = storesQ.data || [];

  const [activeId, setActiveId] = useState<number | null>(null);
  const [messages, setMessages] = useState<AgentMessage[]>([]);
  const [msgLoading, setMsgLoading] = useState(false);
  const [msgError, setMsgError] = useState<string | null>(null);
  const [executions, setExecutions] = useState<AgentExecution[]>([]);

  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<AgentTurnResult | null>(null);
  const [storeId, setStoreId] = useState<number | null>(null);
  const [timeRange, setTimeRange] = useState('snapshot');
  const [creating, setCreating] = useState(false);

  const listRef = useRef<HTMLDivElement | null>(null);
  const sessions: AgentSession[] = sessionsQ.data || [];

  // 初始/刷新后：若无选中会话且有历史，选中最近一个。
  useEffect(() => {
    if (activeId === null && sessions.length > 0) {
      setActiveId(sessions[0].id);
    }
  }, [sessions, activeId]);

  const loadMessages = (sessionId: number) => {
    setMsgLoading(true);
    setMsgError(null);
    setLastResult(null);
    getAgentSession(api, sessionId)
      .then((res) => {
        setMessages(res.messages || []);
        listAgentExecutions(api, sessionId)
          .then(setExecutions)
          .catch(() => setExecutions([]));
      })
      .catch((err: unknown) => setMsgError(err instanceof Error ? err.message : String(err)))
      .finally(() => setMsgLoading(false));
  };

  useEffect(() => {
    if (activeId !== null) loadMessages(activeId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId, api.dataSource, api.orgRef, orgEpoch]);

  useEffect(() => {
    if (listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [messages, sending]);

  const startNewSession = async (): Promise<number | null> => {
    setCreating(true);
    setSendError(null);
    try {
      const created = await createAgentSession(api, {
        title: null,
        store_id: storeId,
        time_range: { kind: timeRange, timezone: 'Asia/Shanghai' },
      });
      sessionsQ.reload();
      setActiveId(created.id);
      setMessages([]);
      setExecutions([]);
      setLastResult(null);
      return created.id;
    } catch (err) {
      const status = errorStatus(err);
      setSendError(status === 403 ? '无权限：当前角色无法创建会话。' : err instanceof Error ? err.message : String(err));
      return null;
    } finally {
      setCreating(false);
    }
  };

  const handleSend = async () => {
    const text = input.trim();
    if (!text || sending) return;
    setSending(true);
    setSendError(null);
    let targetId = activeId;
    try {
      if (targetId === null) {
        targetId = await startNewSession();
        if (targetId === null) return;
      }
      const turn = await sendAgentMessage(api, targetId, text);
      setLastResult(turn);
      setInput('');
      // 重新拉取消息与执行记录（服务端持久化，Mock 同样持久化）。
      const res = await getAgentSession(api, targetId);
      setMessages(res.messages || []);
      const execs = await listAgentExecutions(api, targetId);
      setExecutions(execs);
      sessionsQ.reload();
    } catch (err) {
      setSendError(err instanceof Error ? err.message : String(err));
    } finally {
      setSending(false);
    }
  };

  const handleDelete = async (id: number) => {
    try {
      await deleteAgentSession(api, id);
      message.success('已删除会话');
      if (activeId === id) {
        setActiveId(null);
        setMessages([]);
        setExecutions([]);
        setLastResult(null);
      }
      sessionsQ.reload();
    } catch (err) {
      message.error(err instanceof Error ? err.message : '删除失败');
    }
  };

  const lastAssistant = useMemo(() => [...messages].reverse().find((m) => m.role === 'assistant') || null, [messages]);
  const aiUnavailable = lastAssistant?.payload?.status === 'degraded';

  const storeOptions = [{ value: 0, label: '全部店铺（全组织）' }, ...stores.map((s) => ({ value: s.id, label: `${s.name}（#${s.external_store_id}）` }))];

  return (
    <div>
      <PageHeader
        title="AI 对话"
        sub="自然语言查询 · 多轮 · 只读工具 · 答案仅来自后端数据（LLM 只解释不编造）"
        extra={<DataSourceTag dataSource={dataSource} />}
      />

      {sendError && <Alert type="error" showIcon style={{ marginBottom: 12 }} message="发送失败" description={sendError} closable onClose={() => setSendError(null)} />}
      {aiUnavailable && (
        <Alert
          type="warning"
          showIcon
          icon={<ExperimentOutlined />}
          style={{ marginBottom: 12 }}
          message="AI 不可用（已降级）"
          description="LLM 组织不可用，本回答仅基于后端确定性摘要（不含编造）；数据不受影响。"
        />
      )}

      <Row gutter={16}>
        {/* 会话历史 */}
        <Col xs={24} lg={6}>
          <Card
            size="small"
            title="会话历史"
            extra={
              <Button size="small" type="primary" icon={<PlusOutlined />} loading={creating} onClick={startNewSession}>
                新会话
              </Button>
            }
            styles={{ body: { padding: 8 } }}
          >
            {sessionsQ.loading ? (
              <LoadingBlock tip="加载会话…" />
            ) : sessionsQ.error ? (
              <ErrorBlock message={sessionsQ.error} onRetry={sessionsQ.reload} />
            ) : sessions.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无会话，点击「新会话」开始" />
            ) : (
              <List
                size="small"
                dataSource={sessions}
                renderItem={(s) => (
                  <List.Item
                    style={{ cursor: 'pointer', background: s.id === activeId ? '#e6f4ff' : undefined, borderRadius: 6, padding: '6px 8px' }}
                    onClick={() => setActiveId(s.id)}
                    actions={[
                      <Popconfirm key="del" title="删除该会话？" onConfirm={() => handleDelete(s.id)} okText="删除" cancelText="取消">
                        <Button type="text" size="small" danger icon={<DeleteOutlined />} />
                      </Popconfirm>,
                    ]}
                  >
                    <List.Item.Meta
                      avatar={<Avatar size="small" icon={<MessageOutlined />} />}
                      title={<Typography.Text ellipsis style={{ maxWidth: 150 }}>{s.title || `会话 #${s.id}`}</Typography.Text>}
                      description={
                        <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                          {s.message_count} 条 · {s.last_activity_at ? fmtIso(s.last_activity_at) : '-'}
                        </Typography.Text>
                      }
                    />
                  </List.Item>
                )}
              />
            )}
          </Card>
        </Col>

        {/* 对话区 */}
        <Col xs={24} lg={18}>
          <Card size="small" styles={{ body: { padding: 12 } }}>
            <Space wrap style={{ marginBottom: 8 }}>
              <span style={{ color: '#8c8c8c' }}>店铺</span>
              <Select
                size="small"
                style={{ width: 200 }}
                value={storeId ?? 0}
                onChange={(v) => setStoreId(v === 0 ? null : v)}
                options={storeOptions}
                placeholder="全部店铺"
              />
              <span style={{ color: '#8c8c8c' }}>时间范围</span>
              <Select size="small" style={{ width: 190 }} value={timeRange} onChange={setTimeRange} options={TIME_RANGE_OPTIONS} />
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                店铺/时间范围在「新会话」时生效
              </Typography.Text>
            </Space>

            <div
              ref={listRef}
              style={{ height: 420, overflowY: 'auto', border: '1px solid #f0f0f0', borderRadius: 8, padding: 12, background: '#fafafa' }}
            >
              {msgLoading ? (
                <LoadingBlock tip="加载消息…" />
              ) : msgError ? (
                <ErrorBlock message={msgError} onRetry={() => activeId !== null && loadMessages(activeId)} />
              ) : messages.length === 0 ? (
                <div style={{ padding: 24 }}>
                  <Empty description="开始提问，例如「商品总览」「订单金额」「库存低库存」「订单分析」" />
                  <div style={{ textAlign: 'center', marginTop: 8 }}>
                    <Space wrap>
                      {SUGGESTIONS.map((s) => (
                        <Tag key={s} style={{ cursor: 'pointer' }} color="blue" onClick={() => setInput(s)}>
                          {s}
                        </Tag>
                      ))}
                    </Space>
                  </div>
                </div>
              ) : (
                messages.map((m) => {
                  const mine = m.role === 'user';
                  return (
                    <div key={m.id} style={{ display: 'flex', justifyContent: mine ? 'flex-end' : 'flex-start', marginBottom: 12 }}>
                      <Space align="start" style={{ maxWidth: '92%' }}>
                        {!mine && <Avatar size="small" icon={<RobotOutlined />} style={{ background: '#1677ff' }} />}
                        <div
                          style={{
                            background: mine ? '#e6f4ff' : '#fff',
                            border: '1px solid #f0f0f0',
                            borderRadius: 8,
                            padding: '8px 12px',
                          }}
                        >
                          <Typography.Paragraph style={{ margin: 0, whiteSpace: 'pre-wrap' }}>{m.content}</Typography.Paragraph>
                          {!mine && m.payload && (m.payload as any).verified === false && (
                            <div style={{ marginTop: 6, color: '#b45309', fontSize: 12 }}>
                              ⚠ AI 叙述含未验证数字，已降级为后端确定性摘要（以上为后端摘要，请以数据依据为准）。
                            </div>
                          )}
                          {!mine && m.payload && (
                            <div style={{ marginTop: 8 }}>
                              <ToolCallSummary
                                intent={m.payload.intent}
                                tool={m.payload.tool}
                                status={m.payload.status}
                                dataSource={m.payload.data_source}
                                extra={<Tag color={statusColor(m.payload.status)}>{m.payload.is_mock ? 'Mock' : 'Live'}</Tag>}
                              />
                              <div style={{ marginTop: 6 }}>
                                <Collapse
                                  size="small"
                                  items={[
                                    {
                                      key: 'evidence',
                                      label: '数据依据 / 截止时间 / 来源',
                                      children: <PayloadEvidence payload={m.payload} />,
                                    },
                                  ]}
                                />
                              </div>
                            </div>
                          )}
                        </div>
                        {mine && <Avatar size="small" icon={<UserOutlined />} />}
                      </Space>
                    </div>
                  );
                })
              )}
              {sending && (
                <div style={{ textAlign: 'center', padding: 8, color: '#8c8c8c' }}>
                  <Spin size="small" /> 正在执行只读工具并组织答案…
                </div>
              )}
            </div>

            <Space.Compact style={{ width: '100%', marginTop: 8 }}>
              <Input.TextArea
                autoSize={{ minRows: 1, maxRows: 4 }}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onPressEnter={(e) => {
                  if (!e.shiftKey) {
                    e.preventDefault();
                    void handleSend();
                  }
                }}
                placeholder="用自然语言提问，例如「商品总览」「订单分析」「库存低库存」「同步状态」…（Enter 发送，Shift+Enter 换行）"
              />
              <Button type="primary" icon={<SendOutlined />} loading={sending} onClick={handleSend}>
                发送
              </Button>
            </Space.Compact>
          </Card>

          {/* 最近一次工具结果（结果 + 依据） */}
          {lastResult && (
            <Card
              size="small"
              title="最近一次结果"
              style={{ marginTop: 12 }}
              extra={<AiSourceTag isMock={lastResult.is_mock} dataSource={lastResult.data_source} />}
            >
              <Space wrap style={{ marginBottom: 8 }}>
                <ToolCallSummary intent={lastResult.intent} tool={lastResult.tool} status={lastResult.status} dataSource={lastResult.data_source} />
                {lastResult.tool?.startsWith('analysis.') && (
                  <Link to={`/ai/analysis?type=${lastResult.tool.split('.')[1]}`}>
                    <Button size="small">查看分析详情 →</Button>
                  </Link>
                )}
              </Space>
              <Collapse
                size="small"
                items={[
                  {
                    key: 'summary',
                    label: '后端确定性摘要（backend_summary）',
                    children: <Typography.Paragraph style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{lastResult.backend_summary || '（无）'}</Typography.Paragraph>,
                  },
                  {
                    key: 'data',
                    label: '结果数据（data，来自后端只读工具）',
                    children: (
                      <pre style={{ maxHeight: 260, overflow: 'auto', background: '#f6f6f6', padding: 8, borderRadius: 6, fontSize: 12, margin: 0 }}>
                        {JSON.stringify(lastResult.data, null, 2)}
                      </pre>
                    ),
                  },
                  {
                    key: 'evidence',
                    label: '证据与限制（warnings / limitations）',
                    children: (
                      <EvidencePanel
                        dataAsOf={lastResult.data_as_of}
                        dataSource={lastResult.data_source}
                        isMock={lastResult.is_mock}
                        verified={lastResult.verified}
                        warnings={lastResult.warnings}
                        limitations={lastResult.limitations}
                      />
                    ),
                  },
                ]}
              />
            </Card>
          )}

          {/* 执行审计 */}
          {executions.length > 0 && (
            <Card size="small" title="执行记录（审计）" style={{ marginTop: 12 }}>
              <List
                size="small"
                dataSource={executions}
                renderItem={(e) => (
                  <List.Item>
                    <Space wrap>
                      <Tag color="purple">{e.intent}</Tag>
                      <Tag color="geekblue">{e.tool || '-'}</Tag>
                      <Tag color={statusColor(e.status)}>{e.status}</Tag>
                      <Tag>{e.is_mock ? 'Mock' : 'Live'}</Tag>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        截止 {e.data_as_of ? fmtIso(e.data_as_of) : '未知'} · {e.latency_ms ?? 0}ms
                      </Typography.Text>
                      {e.result_summary && <Typography.Text type="secondary" style={{ fontSize: 12 }} ellipsis={{ tooltip: e.result_summary }}>摘要：{e.result_summary.slice(0, 60)}</Typography.Text>}
                    </Space>
                  </List.Item>
                )}
              />
            </Card>
          )}
        </Col>
      </Row>
    </div>
  );
}
