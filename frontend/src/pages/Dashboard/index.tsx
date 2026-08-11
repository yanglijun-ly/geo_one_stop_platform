import { Alert, Card, Col, Row, Space, Statistic, Tag, Typography } from 'antd';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';

import { dashboardApi, settingApi } from '@/api';

export default function DashboardPage() {
  const navigate = useNavigate();
  const { data: stats } = useQuery({
    queryKey: ['dashboard'],
    queryFn: dashboardApi.stats,
    refetchInterval: 10_000,
  });
  const { data: settings } = useQuery({
    queryKey: ['settings'],
    queryFn: settingApi.get,
  });

  const defaultProfile = settings?.llm_profiles.find((p) => p.is_default);
  const llmReady = Boolean(defaultProfile?.base_url && defaultProfile?.api_key);

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      {!llmReady && (
        <Alert
          type="warning"
          showIcon
          message="默认模型配置不完整"
          description="AI 生文与 GEO 结果分析都依赖大模型，请到「配置中心 → 模型配置」补齐 base_url 与 API Key，并点「测试」确认能连通。"
          action={<a onClick={() => navigate('/settings')}>去配置</a>}
        />
      )}

      <Row gutter={16}>
        <Col span={6}>
          <Card className="stat-card">
            <Statistic title="文章总数" value={stats?.articles.total ?? 0} />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              已发布 {stats?.articles.published ?? 0} 篇
            </Typography.Text>
          </Card>
        </Col>
        <Col span={6}>
          <Card className="stat-card">
            <Statistic title="发布任务" value={stats?.publish.tasks ?? 0} />
            <Space size={4}>
              <Tag color="success">成功 {stats?.publish.success ?? 0}</Tag>
              <Tag color="error">失败 {stats?.publish.failed ?? 0}</Tag>
            </Space>
          </Card>
        </Col>
        <Col span={6}>
          <Card className="stat-card">
            <Statistic title="已配置平台账号" value={stats?.publish.accounts ?? 0} />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              支持 TapTap / 百家号 / 知乎 / B站 / 头条
            </Typography.Text>
          </Card>
        </Col>
        <Col span={6}>
          <Card className="stat-card">
            <Statistic title="GEO 观测任务" value={stats?.geo.tasks ?? 0} />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              运行中 {stats?.geo.running ?? 0}
            </Typography.Text>
          </Card>
        </Col>
      </Row>

      <Card title="正在执行的后台任务" size="small">
        {stats?.runner.running_keys.length ? (
          <Space wrap>
            {stats.runner.running_keys.map((key) => (
              <Tag key={key} color="processing">
                {key}
              </Tag>
            ))}
          </Space>
        ) : (
          <Typography.Text type="secondary">当前没有运行中的任务</Typography.Text>
        )}
      </Card>

      <Card title="工作流" size="small">
        <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
          1. 在「AI 生文」里输入主题与提示词生成 Markdown 文章，可在编辑器里直接改。
          <br />
          2. 定稿后到「自动发文」选择目标平台批量投递，发布状态在「发布记录」里追踪。
          <br />
          3. 在「GEO 观测」里录入用户可能问 AI 的问题和要关注的品牌，跑一轮多平台抓取，
          得到品牌在各 AI 回答中的排名、提及率与口碑评价。
        </Typography.Paragraph>
      </Card>
    </Space>
  );
}
