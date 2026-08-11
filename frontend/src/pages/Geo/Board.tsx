import { useMemo, useState } from 'react';
import { ExpandOutlined } from '@ant-design/icons';
import { Button, Card, Col, Empty, Modal, Row, Select, Space, Statistic, Table, Tag, Typography } from 'antd';
import { useQuery, keepPreviousData } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { formatDateTime, parseApiDateTime } from '@/utils/datetime';

import { geoApi } from '@/api';
import PageHeader from '@/components/PageHeader';
import { isBackgroundRefreshing } from '@/components/BackgroundRefreshIndicator';
import type { GeoSeriesPoint } from '@/types';

function pct(value: number | null | undefined) {
  if (value == null) return '-';
  return `${(value * 100).toFixed(1)}%`;
}

function scoreText(value: number | null | undefined) {
  if (value == null) return '-';
  return value.toFixed(2);
}

type SeriesValueKey = 'value' | 'avg_rank' | 'avg_score';

function seriesValue(point: GeoSeriesPoint, valueKey: SeriesValueKey): number | null | undefined {
  if (valueKey === 'avg_score') return point.avg_score ?? point.avg_rank ?? point.value;
  if (valueKey === 'avg_rank') return point.avg_rank ?? point.avg_score ?? point.value;
  return point.value;
}

function formatAxisTime(iso: string | null | undefined) {
  if (!iso) return '';
  return parseApiDateTime(iso)?.format('MM-DD') ?? '';
}

const CHART_PAD = { top: 22, right: 16, bottom: 44, left: 40 };
const MIN_CHART_WIDTH = 640;
const POINT_SPACING = 72;

function calcPlotWidth(pointCount: number) {
  const minPlot = MIN_CHART_WIDTH - CHART_PAD.left - CHART_PAD.right;
  if (pointCount <= 1) return minPlot;
  return Math.max(minPlot, (pointCount - 1) * POINT_SPACING);
}

function calcChartWidth(pointCount: number) {
  return CHART_PAD.left + CHART_PAD.right + calcPlotWidth(pointCount);
}

type LineChartConfig = {
  points: GeoSeriesPoint[];
  valueKey?: SeriesValueKey;
  invertY?: boolean;
  color?: string;
  height?: number;
  valueFormatter?: (value: number) => string;
  title?: string;
};

function LineChartSvg({
  points,
  valueKey = 'value',
  invertY = false,
  color = '#1677ff',
  height = 220,
  width,
  valueFormatter = (v: number) => v.toFixed(2),
}: LineChartConfig & { width: number }) {
  const pad = CHART_PAD;
  const plotWidth = width - pad.left - pad.right;
  const chartH = height - pad.top - pad.bottom;

  const values = points
    .map((p) => seriesValue(p, valueKey))
    .filter((v): v is number => v != null);

  if (values.length === 0) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无数据" />;
  }

  const minV = Math.min(...values);
  const maxV = Math.max(...values);
  const span = maxV - minV || 1;

  const coords = points
    .map((p, i) => {
      const raw = seriesValue(p, valueKey);
      if (raw == null) return null;
      const x =
        pad.left +
        (points.length === 1 ? plotWidth / 2 : (i / (points.length - 1)) * plotWidth);
      const ratio = (raw - minV) / span;
      const y = pad.top + (invertY ? ratio : 1 - ratio) * chartH;
      return { x, y, raw, p, i };
    })
    .filter(Boolean) as {
      x: number;
      y: number;
      raw: number;
      p: GeoSeriesPoint;
      i: number;
    }[];

  const path = coords.map((c, i) => `${i === 0 ? 'M' : 'L'}${c.x},${c.y}`).join(' ');

  return (
    <svg viewBox={`0 0 ${width} ${height}`} width={width} height={height} role="img">
      <line x1={pad.left} y1={pad.top} x2={pad.left} y2={pad.top + chartH} stroke="#e5e7eb" />
      <line
        x1={pad.left}
        y1={pad.top + chartH}
        x2={pad.left + plotWidth}
        y2={pad.top + chartH}
        stroke="#e5e7eb"
      />
      <text x={pad.left - 6} y={pad.top + 4} textAnchor="end" fontSize={11} fill="#94a3b8">
        {invertY ? valueFormatter(minV) : valueFormatter(maxV)}
      </text>
      <text
        x={pad.left - 6}
        y={pad.top + chartH}
        textAnchor="end"
        fontSize={11}
        fill="#94a3b8"
      >
        {invertY ? valueFormatter(maxV) : valueFormatter(minV)}
      </text>
      {coords.length > 1 && (
        <path d={path} fill="none" stroke={color} strokeWidth={2.2} />
      )}
      {coords.map((c) => (
        <g key={`${c.p.run_id}-${c.i}`}>
          <circle cx={c.x} cy={c.y} r={4} fill={color} />
          <text
            x={c.x}
            y={c.y - 10}
            textAnchor="middle"
            fontSize={11}
            fill={color}
            fontWeight={600}
          >
            {valueFormatter(c.raw)}
          </text>
          <text
            x={c.x}
            y={pad.top + chartH + 16}
            textAnchor="middle"
            fontSize={10}
            fill="#64748b"
          >
            {formatAxisTime(c.p.finished_at) || `第${c.p.run_no}次`}
          </text>
          <title>
            {c.p.task_name} · 第{c.p.run_no}次 · {valueFormatter(c.raw)}
            {c.p.finished_at ? ` · ${formatDateTime(c.p.finished_at, 'YYYY-MM-DD HH:mm')}` : ''}
          </title>
        </g>
      ))}
    </svg>
  );
}

function LineChart({
  points,
  valueKey = 'value',
  invertY = false,
  color = '#1677ff',
  height = 220,
  valueFormatter = (v: number) => v.toFixed(2),
  title = '趋势图',
}: LineChartConfig) {
  const [expanded, setExpanded] = useState(false);
  const plottedPoints = points.filter((p) => seriesValue(p, valueKey) != null);

  if (plottedPoints.length === 0) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无数据" />;
  }

  const chartWidth = calcChartWidth(plottedPoints.length);
  const scrollable = chartWidth > MIN_CHART_WIDTH;
  const modalHeight = Math.max(height + 80, 320);
  const modalWidth = Math.max(chartWidth + 48, 900);

  const openExpanded = () => setExpanded(true);

  const renderBody = (variant: 'inline' | 'modal') => {
    const h = variant === 'modal' ? modalHeight : height;
    const w = variant === 'modal' ? Math.max(chartWidth, modalWidth - 48) : chartWidth;
    return (
      <div
        style={{
          overflowX: scrollable || variant === 'modal' ? 'auto' : 'hidden',
          overflowY: 'hidden',
          maxWidth: '100%',
          paddingBottom: scrollable ? 4 : 0,
        }}
      >
        <LineChartSvg
          points={plottedPoints}
          valueKey={valueKey}
          invertY={invertY}
          color={color}
          height={h}
          width={w}
          valueFormatter={valueFormatter}
        />
      </div>
    );
  };

  return (
    <>
      <div style={{ position: 'relative' }}>
        <Button
          type="text"
          size="small"
          icon={<ExpandOutlined />}
          aria-label="放大查看"
          style={{ position: 'absolute', right: 0, top: -4, zIndex: 1 }}
          onClick={(event) => {
            event.stopPropagation();
            openExpanded();
          }}
        />
        <div
          role="button"
          tabIndex={0}
          onClick={openExpanded}
          onKeyDown={(event) => {
            if (event.key === 'Enter' || event.key === ' ') openExpanded();
          }}
          style={{ cursor: 'zoom-in' }}
        >
          {renderBody('inline')}
        </div>
        {scrollable && (
          <Typography.Text type="secondary" style={{ fontSize: 11 }}>
            数据较多，可左右滑动查看 · 点击图表放大
          </Typography.Text>
        )}
      </div>
      <Modal
        title={title}
        open={expanded}
        footer={null}
        width={Math.min(modalWidth, 1200)}
        onCancel={() => setExpanded(false)}
        destroyOnClose
      >
        {renderBody('modal')}
        <Typography.Text type="secondary" style={{ display: 'block', marginTop: 8, fontSize: 12 }}>
          弹窗内同样支持横向滑动；鼠标悬停数据点可查看任务与完整时间。
        </Typography.Text>
      </Modal>
    </>
  );
}

export default function GeoBoardPage() {
  const [selectedBrand, setSelectedBrand] = useState<string | undefined>();
  const [selectedQuestions, setSelectedQuestions] = useState<string[]>([]);

  const { data, isFetching, isLoading } = useQuery({
    queryKey: ['geo-board', selectedBrand ?? ''],
    queryFn: () => geoApi.board(selectedBrand),
    refetchInterval: 30_000,
    placeholderData: keepPreviousData,
  });

  const boardRefreshing = isBackgroundRefreshing(isFetching, isLoading);

  const brandOptions = useMemo(() => {
    const brands = data?.target_brands ?? [];
    return brands.map((brand) => ({ label: brand, value: brand }));
  }, [data?.target_brands]);

  const activeBrand = selectedBrand || data?.selected_brand || data?.target_brands?.[0] || '';

  const questionOptions = useMemo(
    () =>
      (data?.question_rank_series ?? []).map((series) => ({
        label: series.question,
        value: series.question,
      })),
    [data?.question_rank_series],
  );

  const visibleQuestionSeries = useMemo(() => {
    const all = data?.question_rank_series ?? [];
    if (selectedQuestions.length === 0) {
      return all.slice(0, 4);
    }
    const picked = new Set(selectedQuestions);
    return all.filter((series) => picked.has(series.question));
  }, [data?.question_rank_series, selectedQuestions]);

  return (
    <>
      <PageHeader
        title="GEO 看板"
        description="按自然日汇总：同一任务当日多次重跑仅保留最新一次；趋势线每个点代表一个统计日"
        extra={
          <Link to="/geo">
            <Typography.Link>返回任务列表</Typography.Link>
          </Link>
        }
        refreshing={boardRefreshing}
      />

      <Card size="small" style={{ marginBottom: 16 }}>
        <Space wrap size="middle">
          <Space>
            <Typography.Text type="secondary">目标品牌</Typography.Text>
            <Select
              allowClear
              placeholder="选择目标品牌"
              style={{ minWidth: 200 }}
              options={brandOptions}
              value={activeBrand || undefined}
              onChange={(value) => setSelectedBrand(value)}
              loading={isLoading && !brandOptions.length}
            />
          </Space>
          <Space align="start">
            <Typography.Text type="secondary">问题趋势</Typography.Text>
            <Select
              mode="multiple"
              allowClear
              placeholder="默认展示前 4 个问题，可多选指定"
              style={{ minWidth: 360, maxWidth: 720 }}
              options={questionOptions}
              value={selectedQuestions}
              onChange={setSelectedQuestions}
              maxTagCount={2}
              optionFilterProp="label"
            />
          </Space>
        </Space>
      </Card>

      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} md={6}>
          <Card size="small" loading={isLoading}>
            <Statistic title="观测任务" value={data?.task_count ?? 0} />
          </Card>
        </Col>
        <Col xs={12} md={6}>
          <Card size="small" loading={isLoading}>
            <Statistic title="有效统计次数" value={data?.run_count ?? 0} />
          </Card>
        </Col>
        <Col xs={12} md={6}>
          <Card size="small" loading={isLoading}>
            <Statistic
              title={activeBrand ? `${activeBrand} 提及率` : '目标品牌提及率'}
              value={pct(data?.mention_rate)}
            />
          </Card>
        </Col>
        <Col xs={12} md={6}>
          <Card size="small" loading={isLoading}>
            <Statistic
              title={activeBrand ? `${activeBrand} 情感正向比例` : '情感正向比例'}
              value={pct(data?.positive_ratio)}
            />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={24} lg={8}>
          <Card size="small" title="提及率趋势" loading={isLoading}>
            <Typography.Text type="secondary" style={{ display: 'block', marginBottom: 8 }}>
              分子：品牌被提及次数；分母：问题数 × 平台数；按日聚合
            </Typography.Text>
            <LineChart
              title="提及率趋势"
              points={data?.mention_rate_series ?? []}
              color="#0ea5e9"
              valueFormatter={(v) => `${(v * 100).toFixed(1)}%`}
            />
          </Card>
        </Col>
        <Col xs={24} lg={8}>
          <Card size="small" title="情感正向比例趋势" loading={isLoading}>
            <Typography.Text type="secondary" style={{ display: 'block', marginBottom: 8 }}>
              分子：情感为正向的次数；分母：问题数 × 平台数
            </Typography.Text>
            <LineChart
              title="情感正向比例趋势"
              points={data?.positive_ratio_series ?? []}
              color="#22c55e"
              valueFormatter={(v) => `${(v * 100).toFixed(1)}%`}
            />
          </Card>
        </Col>
        <Col xs={24} lg={8}>
          <Card size="small" title="平均得分趋势（越高越好）" loading={isLoading}>
            <Statistic
              title="历史平均得分"
              value={scoreText(data?.avg_rank)}
              suffix="/ 10"
              style={{ marginBottom: 8 }}
            />
            <Typography.Text type="secondary" style={{ display: 'block', marginBottom: 8 }}>
              第1名10分，依次递减；&gt;10名记1分；未提及0分
            </Typography.Text>
            <LineChart
              title="平均得分趋势"
              points={data?.avg_rank_series ?? []}
              valueKey="value"
              color="#f97316"
              valueFormatter={(v) => v.toFixed(2)}
            />
          </Card>
        </Col>
      </Row>

      <Card
        size="small"
        title="各问题得分趋势"
        style={{ marginBottom: 16 }}
        loading={isLoading}
      >
        {visibleQuestionSeries.length === 0 ? (
          <Empty description="完成至少一次观测后，将按问题展示得分变化" />
        ) : (
          <>
            {(data?.mention_rate_series?.length ?? 0) < 2 && (
              <Typography.Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
                当前仅有 {data?.mention_rate_series?.length ?? 0} 个统计日；跨日多次观测后，趋势线才会出现多个点。
              </Typography.Text>
            )}
            <Row gutter={[16, 16]}>
              {visibleQuestionSeries.map((series) => (
                <Col xs={24} lg={12} key={series.question}>
                  <Card
                    size="small"
                    type="inner"
                    title={
                      <Typography.Text style={{ maxWidth: 360 }} title={series.question}>
                        {series.question.length > 40
                          ? `${series.question.slice(0, 40)}…`
                          : series.question}
                      </Typography.Text>
                    }
                  >
                    <LineChart
                      title={series.question}
                      points={series.points}
                      valueKey="avg_score"
                      color="#6366f1"
                      height={200}
                      valueFormatter={(v) => v.toFixed(2)}
                    />
                  </Card>
                </Col>
              ))}
            </Row>
          </>
        )}
      </Card>

      <Card size="small" title="最近运行记录" loading={isLoading}>
        <Table
          rowKey="id"
          size="small"
          pagination={false}
          dataSource={data?.recent_runs ?? []}
          columns={[
            {
              title: '任务',
              dataIndex: 'name',
              render: (name: string, row) => (
                <Space>
                  <Link to={`/geo/${row.task_id}`}>{name || `观测 #${row.task_id}`}</Link>
                  <Tag>第 {row.run_no} 次</Tag>
                </Space>
              ),
            },
            {
              title: '目标品牌',
              dataIndex: 'primary_brand',
              width: 140,
            },
            {
              title: '提及率',
              dataIndex: 'mention_rate',
              width: 100,
              render: (v: number | null) => pct(v),
            },
            {
              title: '正向比例',
              dataIndex: 'positive_ratio',
              width: 100,
              render: (v: number | null) => pct(v),
            },
            {
              title: '平均得分',
              dataIndex: 'avg_rank',
              width: 100,
              render: (v: number | null) => scoreText(v),
            },
            {
              title: '完成时间',
              dataIndex: 'finished_at',
              width: 150,
              render: (v: string | null) => formatDateTime(v, 'MM-DD HH:mm'),
            },
          ]}
        />
      </Card>
    </>
  );
}
