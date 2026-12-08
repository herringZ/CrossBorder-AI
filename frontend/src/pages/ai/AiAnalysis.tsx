import { Alert, Button, Card, Col, Collapse, Descriptions, Empty, Row, Segmented, Space, Tag, Typography } from 'antd';
import { Link, useSearchParams } from 'react-router-dom';
import { useSession } from '../../context/SessionContext';
import { useAsync } from '../../hooks/useAsync';
import { runAnalysis } from '../../api/ai';
import { DataSourceTag, ErrorBlock, LoadingBlock, PageHeader } from '../../components/PageState';
import { AiSourceTag, EvidencePanel, FindingList, MetricsTable, SeverityTag, SubTitle } from '../../components/ai/AiShared';
import { fmtIso } from '../../utils/format';

const TYPE_LABEL: Record<string, string> = { product: '商品', order: '订单', inventory: '库存' };
const TYPES = ['product', 'order', 'inventory'];

/** 分析详情页（P2.10-03/04/05）：指标来自后端 stats API；AI 洞察仅解释，与指标结构隔离。 */
export default function AiAnalysis() {
  const session = useSession();
  const { api, dataSource, orgEpoch, activeOrgRef } = session;
  const [params, setParams] = useSearchParams();

  const rawType = params.get('type') || 'product';
  const type = TYPES.includes(rawType) ? rawType : 'product';
  const storeIdRaw = params.get('storeId');
  const storeId = storeIdRaw ? Number(storeIdRaw) : null;

  const analysis = useAsync(() => runAnalysis(api, type, storeId), [dataSource, orgEpoch, activeOrgRef, type, storeIdRaw]);
  const env = analysis.data;

  const switchType = (v: string) => {
    const next = new URLSearchParams(params);
    next.set('type', v);
    setParams(next, { replace: true });
  };

  return (
    <div>
      <PageHeader
        title={`${TYPE_LABEL[type] || ''} AI 分析`}
        sub="指标全部来自后端 stats API（/api/v1/stats）；规则结论可追溯；LLM 仅解释，不产生/不改写任何指标"
        extra={
          <>
            <DataSourceTag dataSource={dataSource} />
            <Link to="/ai/chat">
              <Button>去对话</Button>
            </Link>
          </>
        }
      />

      <Space style={{ marginBottom: 16 }} wrap>
        <Segmented
          options={[
            { label: '商品分析', value: 'product' },
            { label: '订单分析', value: 'order' },
            { label: '库存分析', value: 'inventory' },
          ]}
          value={type}
          onChange={(v) => switchType(String(v))}
        />
        {env && <AiSourceTag isMock={env.is_mock} dataSource={env.data_source} />}
        {env && (
          <Tag color={env.data_as_of ? 'blue' : 'red'}>
            数据截止：{env.data_as_of ? fmtIso(env.data_as_of) : '未知/过期'}
          </Tag>
        )}
      </Space>

      {analysis.loading ? (
        <LoadingBlock tip="正在基于后端数据生成分析…" />
      ) : analysis.error ? (
        <ErrorBlock message={analysis.error} onRetry={analysis.reload} />
      ) : !env ? (
        <Empty description="暂无分析结果" />
      ) : (
        <>
          {!env.data_sufficiency.sufficient && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 12 }}
              message="数据不足，不下结论"
              description={env.data_sufficiency.reason || '后端判定数据不足以支撑结论，已停止生成结论性解读（避免编造）。'}
            />
          )}

          <Row gutter={[16, 16]}>
            <Col xs={24} lg={12}>
              <Card size="small" title="关键指标（后端 stats API）">
                <MetricsTable metrics={env.metrics} />
                <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8, marginBottom: 0 }}>
                  指标口径：analysis_version {env.analysis_version}；如数值无法核对，AI 叙述会被标记「未验证」。
                </Typography.Paragraph>
              </Card>
            </Col>
            <Col xs={24} lg={12}>
              <Card
                size="small"
                title="规则结论（可追溯）"
                extra={<Tag color="blue">{env.findings.length} 条</Tag>}
              >
                <FindingList findings={env.findings} />
              </Card>
            </Col>
          </Row>

          <Card
            size="small"
            title="AI 洞察（仅解释，不改变指标）"
            style={{ marginTop: 16 }}
            extra={
              env.ai_insight ? (
                env.ai_insight.verified ? <Tag color="green">叙述数字可核对</Tag> : <Tag color="red">存在未验证数字</Tag>
              ) : (
                <Tag>未使用 LLM</Tag>
              )
            }
          >
            {!env.ai_insight ? (
              <Alert type="info" showIcon message="无 AI 叙述" description="数据不足或 LLM 不可用时，仅保留后端确定性指标与规则结论（不编造叙述）。" />
            ) : (
              <>
                <Space wrap style={{ marginBottom: 8 }}>
                  <Tag color={env.ai_insight.is_mock ? 'gold' : 'green'}>{env.ai_insight.is_mock ? 'Mock' : 'Live'} · {env.ai_insight.provider_type}</Tag>
                  <Tag>{env.ai_insight.provider}</Tag>
                  <Tag>{env.ai_insight.model}</Tag>
                  {typeof env.ai_insight.latency_ms === 'number' && <Tag>{env.ai_insight.latency_ms}ms</Tag>}
                </Space>
                {env.ai_insight.summary && <Typography.Paragraph>{env.ai_insight.summary}</Typography.Paragraph>}
                {[
                  ['关键观察', env.ai_insight.key_observations],
                  ['风险', env.ai_insight.risks],
                  ['建议', env.ai_insight.recommendations],
                ].map(([label, list]) =>
                  (list as string[] | undefined)?.length ? (
                    <div key={String(label)}>
                      <SubTitle>{label as string}</SubTitle>
                      <ul style={{ margin: 0, paddingLeft: 20 }}>
                        {(list as string[]).map((x, i) => (
                          <li key={i}>{x}</li>
                        ))}
                      </ul>
                    </div>
                  ) : null,
                )}
              </>
            )}
          </Card>

          <Card size="small" title="证据 / 限制 / 数据充足度" style={{ marginTop: 16 }}>
            <Descriptions size="small" column={2} bordered style={{ marginBottom: 8 }}>
              <Descriptions.Item label="数据充足度">{env.data_sufficiency.sufficient ? '充足' : '不足'}</Descriptions.Item>
              <Descriptions.Item label="判定说明">{env.data_sufficiency.reason}</Descriptions.Item>
            </Descriptions>
            <EvidencePanel
              dataAsOf={env.data_as_of}
              dataSource={env.data_source}
              isMock={env.is_mock}
              verified={env.ai_insight ? env.ai_insight.verified : true}
              warnings={env.warnings}
              limitations={env.limitations}
            />
            <Collapse
              size="small"
              style={{ marginTop: 8 }}
              items={[
                {
                  key: 'evidence',
                  label: '证据快照（evidence：stats 快照 + 指标来源 + 派生公式）',
                  children: (
                    <pre style={{ maxHeight: 280, overflow: 'auto', background: '#f6f6f6', padding: 8, borderRadius: 6, fontSize: 12, margin: 0 }}>
                      {JSON.stringify(env.evidence ?? {}, null, 2)}
                    </pre>
                  ),
                },
              ]}
            />
          </Card>

          <Card size="small" title="相关" style={{ marginTop: 16 }}>
            <Space wrap>
              <Link to="/ai/suggestions">
                <Button>从结论生成/查看运营建议 →</Button>
              </Link>
              <Link to="/ai/reports">
                <Button>查看日报/周报 →</Button>
              </Link>
              <SeverityTag severity={env.findings[0]?.severity} />
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {env.findings.length > 0 ? `首要结论：${env.findings[0].title}` : '无规则结论'}
              </Typography.Text>
            </Space>
          </Card>
        </>
      )}
    </div>
  );
}
