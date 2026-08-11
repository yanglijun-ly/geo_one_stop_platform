import {
  Alert,
  App,
  Card,
  Col,
  Descriptions,
  Empty,
  List,
  Progress,
  Row,
  Space,
  Table,
  Tag,
  Typography,
} from 'antd';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useParams } from 'react-router-dom';
import { formatDateTime } from '@/utils/datetime';

import { geoApi } from '@/api';
import PageHeader from '@/components/PageHeader';
import { STATUS_META } from '@/pages/Publish/Tasks';
import type {
  GeoBrandChannelCell,
  GeoBrandMatrixRow,
  GeoBrandSummary,
  GeoAnswer,
  GeoCitation,
  GeoOwnCitationSummary,
  Sentiment,
} from '@/types';

const SENTIMENT_META: Record<Sentiment, { color: string; text: string }> = {
  positive: { color: 'success', text: '正面' },
  neutral: { color: 'default', text: '中性' },
  negative: { color: 'error', text: '负面' },
  absent: { color: 'warning', text: '未提及' },
};

type CitationRow = GeoCitation & {
  ai_channel: string;
  question: string;
  row_key: string;
};

function collectAllCitations(answers: GeoAnswer[]): CitationRow[] {
  const rows: CitationRow[] = [];
  for (const answer of answers) {
    if (answer.status !== 'success') continue;
    (answer.citations ?? []).forEach((cite, index) => {
      rows.push({
        ...cite,
        ai_channel: answer.channel,
        question: answer.question,
        row_key: `${answer.id}-${index}-${cite.url}`,
      });
    });
  }
  return rows.sort((a, b) => Number(b.is_own) - Number(a.is_own));
}

function citationTitle(item: GeoCitation): string {
  const raw = (item.title || item.matched_title || '').trim();
  if (!raw) return '—';
  return raw
    .replace(/[\r\n]+/g, ' ')
    .replace(/\s+/g, ' ')
    .replace(/^\d+\.\s*/, '')
    .trim();
}

function EllipsisText({
  text,
  maxWidth = 200,
}: {
  text: string;
  maxWidth?: number;
}) {
  if (!text || text === '—') {
    return <Typography.Text type="secondary">—</Typography.Text>;
  }
  return (
    <Typography.Text ellipsis={{ tooltip: text }} style={{ maxWidth }}>
      {text}
    </Typography.Text>
  );
}

function citationLinkText(url: string): string {
  const value = (url || '').trim();
  if (!value) return '打开链接';
  try {
    const parsed = new URL(value);
    const host = parsed.hostname.replace(/^www\./, '');
    const path = parsed.pathname && parsed.pathname !== '/' ? parsed.pathname : '';
    const shortPath = path.length > 20 ? `${path.slice(0, 20)}…` : path;
    return `${host}${shortPath}`;
  } catch {
    return value.length > 32 ? `${value.slice(0, 32)}…` : value;
  }
}

function ChannelCell({
  cell,
  answers,
  onOpenAnswer,
  openingAnswerId,
}: {
  cell?: GeoBrandChannelCell;
  answers: GeoAnswer[];
  onOpenAnswer: (answerId: number) => void;
  openingAnswerId: number | null;
}) {
  if (!cell) {
    return <Typography.Text type="secondary">-</Typography.Text>;
  }
  const answerById = new Map(answers.map((item) => [item.id, item]));
  const linkedAnswers = (cell.answer_ids ?? [])
    .map((id) => answerById.get(id))
    .filter((item): item is GeoAnswer => item != null);

  return (
    <Space direction="vertical" size={4} style={{ width: '100%' }}>
      <Space size={6} wrap>
        {cell.rank != null ? (
          <Tag color="green">第 {cell.rank} 位</Tag>
        ) : (
          <Tag>未上榜</Tag>
        )}
      </Space>
      {linkedAnswers.length > 0 && (
        <Space direction="vertical" size={2} style={{ width: '100%' }}>
          {linkedAnswers.map((answer) => {
            const questionHint =
              linkedAnswers.length > 1 && answer.question
                ? ` · ${answer.question.length > 24 ? `${answer.question.slice(0, 24)}…` : answer.question}`
                : '';
            return (
              <Typography.Link
                key={answer.id}
                onClick={() => onOpenAnswer(answer.id)}
                disabled={openingAnswerId === answer.id}
                style={{ fontSize: 12 }}
                title={answer.question}
              >
                {openingAnswerId === answer.id
                  ? '正在打开浏览器…'
                  : `查看 ${aiChannelLabel(answer.channel)} 原回答${questionHint}`}
              </Typography.Link>
            );
          })}
        </Space>
      )}
      {cell.evaluation ? (
        <Typography.Paragraph
          style={{ marginBottom: 0, fontSize: 12, whiteSpace: 'pre-wrap' }}
        >
          {cell.evaluation}
        </Typography.Paragraph>
      ) : (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          暂无评价
        </Typography.Text>
      )}
    </Space>
  );
}

const AI_CHANNEL_LABELS: Record<string, string> = {
  deepseek: 'DeepSeek',
  doubao: '豆包',
  kimi: 'Kimi',
  yuanbao: '腾讯元宝',
  tongyi: '通义千问',
};

function aiChannelLabel(code: string): string {
  return AI_CHANNEL_LABELS[code] || code;
}

export default function GeoTaskDetailPage() {
  const { id } = useParams();
  const taskId = Number(id);
  const { message } = App.useApp();
  const [openingAnswerId, setOpeningAnswerId] = useState<number | null>(null);

  const openOwnLinkMutation = useMutation({
    mutationFn: geoApi.openPublishedLinkUrl,
    onSuccess: (res) => message.success(res.message || '已在登录浏览器中打开'),
    onError: (err: Error) => message.error(err.message || '打开失败'),
  });

  const openOwnLink = (payload: {
    url: string;
    account_id?: number | null;
    platform?: string;
  }) => openOwnLinkMutation.mutate(payload);

  const openAnswerMutation = useMutation({
    mutationFn: geoApi.openGeoAnswer,
    onMutate: (answerId) => {
      setOpeningAnswerId(answerId);
    },
    onSettled: () => {
      setOpeningAnswerId(null);
    },
    onSuccess: (res) => message.success(res.message || '已在 GEO 登录浏览器中打开'),
    onError: (err: Error) => message.error(err.message || '打开失败'),
  });

  const { data: task } = useQuery({
    queryKey: ['geo-task', taskId],
    queryFn: () => geoApi.task(taskId),
    enabled: Number.isFinite(taskId),
    refetchInterval: (query) =>
      ['pending', 'running'].includes(query.state.data?.status ?? '') ? 4000 : false,
  });

  if (!task) return <Empty description="加载中" />;

  const report = task.report ?? {};
  const brands = (report.brands ?? []) as GeoBrandSummary[];
  const brandMatrixRaw =
    task.brand_matrix?.length > 0
      ? task.brand_matrix
      : ((report.brand_matrix ?? []) as GeoBrandMatrixRow[]);
  // 矩阵只展示目标品牌；竞品只在品牌汇总里
  const brandMatrix = brandMatrixRaw.filter(
    (row) =>
      row.is_target ||
      task.target_brands.some((b) => b.toLowerCase() === row.brand.toLowerCase()),
  );
  const primary = brands.find((b) => b.is_target);
  const ownCitation = (report.own_citation_summary ?? null) as GeoOwnCitationSummary | null;
  const allCitations = collectAllCitations(task.answers);
  const ownCitationCount = allCitations.filter((item) => item.is_own).length;

  return (
    <>
      <PageHeader
        title={task.name || `观测 #${task.id}`}
        description={`${task.questions.length} 个问题 × ${task.channels.length} 个平台`}
      />

      {task.status === 'running' && (
        <Progress percent={task.progress} style={{ marginBottom: 16 }} />
      )}
      {task.error_message && (
        <Alert type="warning" showIcon message={task.error_message} style={{ marginBottom: 16 }} />
      )}

      <Row gutter={16}>
        <Col span={16}>
          <Card
            size="small"
            title="目标品牌 × 平台表现（排名 / 评价）"
            style={{ marginBottom: 16 }}
          >
            {brandMatrix.length === 0 ? (
              <Empty description="暂无矩阵数据，任务完成后会在这里展示" />
            ) : (
              <Table<GeoBrandMatrixRow>
                rowKey="brand"
                size="small"
                pagination={false}
                scroll={{ x: true }}
                dataSource={brandMatrix}
                columns={[
                  {
                    title: '品牌',
                    dataIndex: 'brand',
                    fixed: 'left',
                    width: 140,
                    render: (brand: string) => <strong>{brand}</strong>,
                  },
                  ...task.channels.map((channel) => ({
                    title: channel,
                    key: channel,
                    width: 320,
                    render: (_: unknown, record: GeoBrandMatrixRow) => (
                      <ChannelCell
                        cell={record.by_channel?.[channel]}
                        answers={task.answers}
                        onOpenAnswer={(answerId) => openAnswerMutation.mutate(answerId)}
                        openingAnswerId={openingAnswerId}
                      />
                    ),
                  })),
                ]}
              />
            )}
          </Card>

          <Card
            size="small"
            title="模型引用链接"
            extra={
              allCitations.length > 0 ? (
                <Typography.Text type="secondary">
                  共 {allCitations.length} 条，己方 {ownCitationCount} 条
                </Typography.Text>
              ) : null
            }
            style={{ marginBottom: 16 }}
          >
            <Typography.Paragraph type="secondary" style={{ fontSize: 13, marginBottom: 12 }}>
              各 AI 模型联网搜索时引用的外部链接；「引用模型」表示哪一家 AI 在回答中给出了该链接。
            </Typography.Paragraph>
            {allCitations.length === 0 ? (
              <Typography.Text type="secondary">
                暂无引用链接（模型未返回联网引用，或该通道未配置引用选择器）
              </Typography.Text>
            ) : (
              <Table<CitationRow>
                rowKey="row_key"
                size="small"
                pagination={{ pageSize: 10, showSizeChanger: true, pageSizeOptions: [10, 20, 50] }}
                scroll={{ x: true }}
                dataSource={allCitations}
                columns={[
                  {
                    title: '引用模型',
                    dataIndex: 'ai_channel',
                    width: 110,
                    render: (channel: string) => (
                      <Tag color="purple">{aiChannelLabel(channel)}</Tag>
                    ),
                  },
                  {
                    title: '问题',
                    dataIndex: 'question',
                    width: 160,
                    render: (question: string) => (
                      <EllipsisText text={question} maxWidth={150} />
                    ),
                  },
                  {
                    title: '来源网站',
                    dataIndex: 'source_platform',
                    width: 100,
                    render: (platform: string) => (
                      <Tag color={platform === '未知' ? 'default' : 'blue'}>
                        {platform || '未知'}
                      </Tag>
                    ),
                  },
                  {
                    title: '是否己方',
                    dataIndex: 'is_own',
                    width: 90,
                    render: (isOwn: boolean) =>
                      isOwn ? (
                        <Tag color="success">己方文章</Tag>
                      ) : (
                        <Tag>外部</Tag>
                      ),
                  },
                  {
                    title: '标题',
                    key: 'title',
                    width: 220,
                    render: (_: unknown, record) => (
                      <EllipsisText
                        text={citationTitle(record)}
                        maxWidth={210}
                      />
                    ),
                  },
                  {
                    title: '引用链接',
                    dataIndex: 'url',
                    width: 180,
                    render: (url: string, record) => (
                      <Space direction="vertical" size={2}>
                        <Typography.Link
                          href={url}
                          target="_blank"
                          rel="noreferrer"
                          title={url}
                          ellipsis
                        >
                          {citationLinkText(url)}
                        </Typography.Link>
                        {record.is_own && record.matched_url && (
                          <Typography.Link
                            type="secondary"
                            style={{ fontSize: 12 }}
                            onClick={() =>
                              openOwnLink({
                                url: record.matched_url!,
                                account_id: record.matched_account_id,
                                platform: record.matched_platform,
                              })
                            }
                          >
                            登录态打开己方文章
                          </Typography.Link>
                        )}
                      </Space>
                    ),
                  },
                ]}
              />
            )}
          </Card>

          {ownCitation && (
            <Card size="small" title="己方文章引用统计" style={{ marginBottom: 16 }}>
              <Descriptions column={2} size="small" style={{ marginBottom: 12 }}>
                <Descriptions.Item label="已追踪发文">
                  {ownCitation.tracked_link_count} 篇
                </Descriptions.Item>
                <Descriptions.Item label="AI 引用总数">
                  {allCitations.length || ownCitation.total_citations} 条
                </Descriptions.Item>
                <Descriptions.Item label="命中己方">
                  {ownCitationCount || ownCitation.matched_citation_count} 次
                </Descriptions.Item>
                <Descriptions.Item label="引用命中率">
                  {(
                    (ownCitationCount || ownCitation.matched_citation_count) /
                    Math.max(allCitations.length || ownCitation.total_citations, 1) *
                    100
                  ).toFixed(1)}
                  %
                </Descriptions.Item>
              </Descriptions>
              {ownCitation.by_article.length > 0 ? (
                <Table
                  rowKey="article_id"
                  size="small"
                  pagination={false}
                  dataSource={ownCitation.by_article}
                  columns={[
                    {
                      title: '文章',
                      dataIndex: 'title',
                      width: 220,
                      render: (title: string) => (
                        <EllipsisText text={title || '—'} maxWidth={210} />
                      ),
                    },
                    { title: '平台', dataIndex: 'platform', width: 90 },
                    {
                      title: '引用次数',
                      dataIndex: 'citation_count',
                      width: 90,
                      render: (n: number) => <Tag color="success">{n}</Tag>,
                    },
                    {
                      title: '引用平台',
                      dataIndex: 'cited_channels',
                      render: (chs: string[]) => chs.join('、') || '-',
                    },
                    {
                      title: '链接',
                      dataIndex: 'url',
                      render: (_url: string, record) => (
                        <Typography.Link
                          onClick={() =>
                            openOwnLink({
                              url: record.url,
                              account_id: record.account_id,
                              platform: record.platform,
                            })
                          }
                        >
                          打开
                        </Typography.Link>
                      ),
                    },
                  ]}
                />
              ) : (
                <Typography.Text type="secondary">
                  本次观测中暂无己方文章被 AI 引用
                </Typography.Text>
              )}
            </Card>
          )}

          <Card size="small" title="品牌汇总（各平台排名 / 平均排名 / 情感）" style={{ marginBottom: 16 }}>
            <Table<GeoBrandSummary>
              rowKey="brand"
              size="small"
              pagination={false}
              scroll={{ x: true }}
              dataSource={brands}
              columns={[
                {
                  title: '品牌',
                  dataIndex: 'brand',
                  fixed: 'left',
                  width: 140,
                  render: (brand: string, record) => (
                    <Space size={4}>
                      <strong>{brand}</strong>
                      {record.is_target && <Tag color="blue">目标</Tag>}
                    </Space>
                  ),
                },
                ...task.channels.map((channel) => ({
                  title: channel,
                  key: `rank_${channel}`,
                  width: 100,
                  render: (_: unknown, record: GeoBrandSummary) => {
                    const rank = record.rank_by_channel?.[channel];
                    if (rank == null) return '-';
                    return <Tag color="green">第 {rank} 位</Tag>;
                  },
                })),
                {
                  title: '平均排名',
                  dataIndex: 'avg_rank',
                  width: 100,
                  render: (rank: number | null) => rank ?? '-',
                },
                {
                  title: '情感倾向',
                  dataIndex: 'sentiment_dist',
                  width: 220,
                  render: (dist: Record<string, number>) => (
                    <Space size={4} wrap>
                      {Object.entries(dist || {}).map(([key, count]) => (
                        <Tag key={key} color={SENTIMENT_META[key as Sentiment]?.color}>
                          {SENTIMENT_META[key as Sentiment]?.text} {count}
                        </Tag>
                      ))}
                    </Space>
                  ),
                },
              ]}
            />
          </Card>
        </Col>

        <Col span={8}>
          <Card size="small" title="任务信息" style={{ marginBottom: 16 }}>
            <Descriptions column={1} size="small">
              <Descriptions.Item label="状态">
                <Tag color={STATUS_META[task.status].color}>{STATUS_META[task.status].text}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label="目标品牌">
                {task.target_brands.join('、')}
              </Descriptions.Item>
              <Descriptions.Item label="观测平台">{task.channels.join('、')}</Descriptions.Item>
              <Descriptions.Item label="创建时间">
                {formatDateTime(task.created_at)}
              </Descriptions.Item>
              {task.finished_at && (
                <Descriptions.Item label="完成时间">
                  {formatDateTime(task.finished_at)}
                </Descriptions.Item>
              )}
            </Descriptions>
          </Card>

          {primary && (
            <Card size="small" title={`我方品牌：${primary.brand}`} style={{ marginBottom: 16 }}>
              <Descriptions column={1} size="small">
                <Descriptions.Item label="提及率">
                  {(primary.mention_rate * 100).toFixed(0)}%
                </Descriptions.Item>
                <Descriptions.Item label="最佳排名">
                  {primary.best_rank ? `第 ${primary.best_rank} 位` : '未上榜'}
                </Descriptions.Item>
                <Descriptions.Item label="平均情感分">
                  {primary.avg_sentiment_score.toFixed(2)}
                </Descriptions.Item>
              </Descriptions>
            </Card>
          )}

          <Card size="small" title="诊断结论">
            {report.conclusion ? (
              <Typography.Paragraph style={{ fontSize: 13 }}>
                {report.conclusion}
              </Typography.Paragraph>
            ) : (
              <Typography.Text type="secondary">暂无</Typography.Text>
            )}
            {(report.suggestions ?? []).length > 0 && (
              <List
                size="small"
                header={<Typography.Text strong>优化建议</Typography.Text>}
                dataSource={report.suggestions}
                renderItem={(item) => <List.Item style={{ fontSize: 13 }}>{item}</List.Item>}
              />
            )}
          </Card>
        </Col>
      </Row>
    </>
  );
}
