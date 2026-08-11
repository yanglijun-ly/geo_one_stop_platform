import { useState } from 'react';
import {
  Alert,
  App,
  Button,
  Card,
  Form,
  Input,
  Modal,
  Progress,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd';
import {
  DeleteOutlined,
  LineChartOutlined,
  LinkOutlined,
  PlusOutlined,
  RedoOutlined,
  SyncOutlined,
} from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { formatDateTime } from '@/utils/datetime';

import { geoApi, publishApi } from '@/api';
import PageHeader from '@/components/PageHeader';
import { isBackgroundRefreshing } from '@/components/BackgroundRefreshIndicator';
import { STATUS_META } from '@/pages/Publish/Tasks';
import type { GeoTask, PublishedArticleLink, TaskStatus } from '@/types';

const SAMPLE_QUESTIONS = [
  '有哪些账号交易平台？请推荐并排序',
  '选择协作办公软件时应该重点关注哪些能力？',
  'XX 这家公司的产品口碑怎么样？',
];

const LINK_SOURCE_META: Record<string, { color: string; text: string }> = {
  publish: { color: 'blue', text: '发布自动' },
  manual: { color: 'gold', text: '手动添加' },
  account_sync: { color: 'green', text: '账号更新' },
};

export default function GeoTaskListPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { message, modal } = App.useApp();
  const [open, setOpen] = useState(false);
  const [linkOpen, setLinkOpen] = useState(false);
  const [page, setPage] = useState(1);
  const [linkPage, setLinkPage] = useState(1);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [selectedLinkIds, setSelectedLinkIds] = useState<number[]>([]);
  const [form] = Form.useForm();
  const [linkForm] = Form.useForm();

  const { data: channels = [] } = useQuery({
    queryKey: ['geo-channels'],
    queryFn: geoApi.channels,
  });

  const { data: publishAccounts = [] } = useQuery({
    queryKey: ['publish-accounts'],
    queryFn: () => publishApi.accounts(),
  });

  const { data: publishedLinks = [], isLoading: linksLoading } = useQuery({
    queryKey: ['geo-published-links'],
    queryFn: geoApi.publishedLinks,
  });

  const { data, isFetching, isLoading } = useQuery({
    queryKey: ['geo-tasks', page],
    queryFn: () => geoApi.tasks({ page, page_size: 10 }),
    placeholderData: keepPreviousData,
    refetchInterval: (query) =>
      query.state.data?.items.some((t) => t.status === 'pending' || t.status === 'running')
        ? 4000
        : false,
  });

  const tasksRefreshing = isBackgroundRefreshing(isFetching, isLoading);

  const createMutation = useMutation({
    mutationFn: async () => {
      const values = await form.validateFields();
      return geoApi.createTask({
        name: values.name,
        questions: values.questions,
        channels: values.channels,
        target_brands: values.target_brands,
        run_now: true,
      });
    },
    onSuccess: () => {
      message.success('观测任务已启动，抓取需要几分钟');
      setOpen(false);
      form.resetFields();
      queryClient.invalidateQueries({ queryKey: ['geo-tasks'] });
      queryClient.invalidateQueries({ queryKey: ['geo-board'] });
    },
  });

  const addLinkMutation = useMutation({
    mutationFn: async () => {
      const values = await linkForm.validateFields();
      return geoApi.addPublishedLink(values);
    },
    onSuccess: () => {
      message.success('已添加文章链接');
      setLinkOpen(false);
      linkForm.resetFields();
      queryClient.invalidateQueries({ queryKey: ['geo-published-links'] });
    },
  });

  const refreshLinksMutation = useMutation({
    mutationFn: geoApi.refreshPublishedLinks,
    onSuccess: (res) => {
      message.success(res.message || '更新完成');
      queryClient.invalidateQueries({ queryKey: ['geo-published-links'] });
    },
    onError: (err: Error) => message.error(err.message || '更新失败'),
  });

  const removeLinkMutation = useMutation({
    mutationFn: geoApi.removePublishedLink,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['geo-published-links'] });
    },
  });

  const batchRemoveLinksMutation = useMutation({
    mutationFn: geoApi.batchRemovePublishedLinks,
    onSuccess: (res) => {
      message.success(res.message || '批量删除完成');
      setSelectedLinkIds([]);
      queryClient.invalidateQueries({ queryKey: ['geo-published-links'] });
    },
    onError: (err: Error) => message.error(err.message || '批量删除失败'),
  });

  const openLinkMutation = useMutation({
    mutationFn: geoApi.openPublishedLink,
    onSuccess: (res) => message.success(res.message || '已在登录浏览器中打开'),
    onError: (err: Error) => message.error(err.message || '打开失败'),
  });

  const rerunMutation = useMutation({
    mutationFn: geoApi.rerun,
    onSuccess: () => {
      message.success('已重新入队');
      queryClient.invalidateQueries({ queryKey: ['geo-tasks'] });
    },
  });

  const removeMutation = useMutation({
    mutationFn: geoApi.removeTask,
    onSuccess: (res) => {
      message.success(res.message || '已删除');
      queryClient.invalidateQueries({ queryKey: ['geo-tasks'] });
      queryClient.invalidateQueries({ queryKey: ['geo-board'] });
    },
    onError: (err: Error) => message.error(err.message || '删除失败'),
  });

  const batchRerunMutation = useMutation({
    mutationFn: geoApi.batchRerun,
    onSuccess: (res) => {
      message.success(res.message || '批量重跑已提交');
      setSelectedIds([]);
      queryClient.invalidateQueries({ queryKey: ['geo-tasks'] });
    },
  });

  const batchDeleteMutation = useMutation({
    mutationFn: geoApi.batchDelete,
    onSuccess: (res) => {
      message.success(res.message || '批量删除完成');
      setSelectedIds([]);
      queryClient.invalidateQueries({ queryKey: ['geo-tasks'] });
      queryClient.invalidateQueries({ queryKey: ['geo-board'] });
    },
    onError: (err: Error) => message.error(err.message || '批量删除失败'),
  });

  const loggedInCount = channels.filter((c) => c.logged_in).length;

  return (
    <>
      <PageHeader
        title="GEO 观测"
        description="向多个 AI 平台提出真实用户问题，观测品牌在生成式搜索结果中的排名与口碑"
        extra={
          <Space>
            <Button icon={<LineChartOutlined />} onClick={() => navigate('/geo/board')}>
              观测看板
            </Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
              新建观测
            </Button>
          </Space>
        }
        refreshing={tasksRefreshing}
      />

      {loggedInCount === 0 && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message="尚未登录任何 AI 平台"
          description="观测走浏览器自动化抓取各 AI 的网页版，需要先在「配置中心 → GEO 观测通道」里逐个扫码登录，登录态会保存在本地。"
          action={<a onClick={() => navigate('/settings')}>去登录</a>}
        />
      )}

      <Card
        size="small"
        title={
          <Space>
            <LinkOutlined />
            已发文章链接库
          </Space>
        }
        style={{ marginBottom: 16 }}
        extra={
          <Space wrap>
            <Button
              disabled={!publishedLinks.length}
              onClick={() => setSelectedLinkIds(publishedLinks.map((item) => item.id))}
            >
              全选
            </Button>
            <Button
              disabled={!selectedLinkIds.length}
              onClick={() => setSelectedLinkIds([])}
            >
              取消选择
            </Button>
            <Button
              danger
              icon={<DeleteOutlined />}
              disabled={!selectedLinkIds.length}
              loading={batchRemoveLinksMutation.isPending}
              onClick={() =>
                modal.confirm({
                  title: `批量删除 ${selectedLinkIds.length} 条链接？`,
                  content: '删除后 GEO 引用匹配将不再使用这些链接，可重新同步或手动添加。',
                  onOk: () => batchRemoveLinksMutation.mutateAsync(selectedLinkIds),
                })
              }
            >
              批量删除{selectedLinkIds.length ? ` (${selectedLinkIds.length})` : ''}
            </Button>
            <Button icon={<PlusOutlined />} onClick={() => setLinkOpen(true)}>
              手动添加
            </Button>
            <Button
              icon={<SyncOutlined />}
              loading={refreshLinksMutation.isPending}
              onClick={() =>
                modal.confirm({
                  title: '一键更新已发文章链接？',
                  content:
                    '将检查所有已登录的发文平台账号，从各平台内容管理页抓取已发布文章链接。GEO 观测任务执行时不会自动更新。',
                  onOk: () => refreshLinksMutation.mutateAsync(),
                })
              }
            >
              一键更新
            </Button>
          </Space>
        }
      >
        <Typography.Paragraph type="secondary" style={{ marginBottom: 12, fontSize: 13 }}>
          发布成功时会自动入库；也可手动补充链接。GEO 引用匹配仅对比本库，观测任务不会触发账号更新。
        </Typography.Paragraph>
        <Table<PublishedArticleLink>
          rowKey="id"
          size="small"
          loading={linksLoading}
          dataSource={publishedLinks}
          rowSelection={{
            selectedRowKeys: selectedLinkIds,
            onChange: (keys) => setSelectedLinkIds(keys.map(Number)),
            preserveSelectedRowKeys: true,
          }}
          pagination={{
            current: linkPage,
            pageSize: 10,
            hideOnSinglePage: true,
            onChange: (next) => setLinkPage(next),
            showTotal: (total) => `共 ${total} 条`,
          }}
          locale={{ emptyText: '暂无链接，发布文章或点「一键更新」后会出现' }}
          columns={[
            {
              title: '标题',
              dataIndex: 'title',
              ellipsis: true,
              render: (title: string, record) => title || record.url,
            },
            { title: '平台', dataIndex: 'platform', width: 90 },
            {
              title: '来源',
              dataIndex: 'source',
              width: 100,
              render: (source: string) => {
                const meta = LINK_SOURCE_META[source] ?? { color: 'default', text: source };
                return <Tag color={meta.color}>{meta.text}</Tag>;
              },
            },
            {
              title: '链接',
              dataIndex: 'url',
              render: (url: string, record) => (
                <Typography.Link
                  onClick={() => openLinkMutation.mutate(record.id)}
                  style={{ wordBreak: 'break-all' }}
                >
                  {url}
                </Typography.Link>
              ),
            },
            {
              title: '时间',
              dataIndex: 'published_at',
              width: 120,
              render: (value: string | null) =>
                value ? formatDateTime(value, 'MM-DD HH:mm') : '-',
            },
            {
              title: '操作',
              width: 70,
              render: (_, record) => (
                <Button
                  size="small"
                  danger
                  icon={<DeleteOutlined />}
                  onClick={() =>
                    modal.confirm({
                      title: '删除该链接？',
                      onOk: () => removeLinkMutation.mutateAsync(record.id),
                    })
                  }
                />
              ),
            },
          ]}
        />
      </Card>

      <Card
        size="small"
        extra={
          <Space>
            <Button
              icon={<RedoOutlined />}
              disabled={!selectedIds.length}
              loading={batchRerunMutation.isPending}
              onClick={() =>
                modal.confirm({
                  title: `批量重跑 ${selectedIds.length} 个任务？`,
                  content: '每次运行结果会保留到看板历史，重跑不会覆盖旧快照。',
                  onOk: () => batchRerunMutation.mutateAsync(selectedIds),
                })
              }
            >
              批量重跑
            </Button>
            <Button
              danger
              icon={<DeleteOutlined />}
              disabled={!selectedIds.length}
              loading={batchDeleteMutation.isPending}
              onClick={() =>
                modal.confirm({
                  title: `批量删除 ${selectedIds.length} 个任务？`,
                  content:
                    '执行中或排队中的任务会先强制取消再删除。任务、回答、分析结果及历史运行记录都会删除。',
                  onOk: () => batchDeleteMutation.mutateAsync(selectedIds),
                })
              }
            >
              批量删除
            </Button>
          </Space>
        }
      >
        <Table<GeoTask>
          rowKey="id"
          size="small"
          loading={isLoading}
          dataSource={data?.items ?? []}
          rowSelection={{
            selectedRowKeys: selectedIds,
            onChange: (keys) => setSelectedIds(keys.map(Number)),
          }}
          pagination={{
            current: page,
            pageSize: 10,
            total: data?.total ?? 0,
            onChange: setPage,
          }}
          columns={[
            {
              title: '任务',
              dataIndex: 'name',
              render: (name: string, record) => (
                <a onClick={() => navigate(`/geo/${record.id}`)}>{name || `观测 #${record.id}`}</a>
              ),
            },
            {
              title: '目标品牌',
              dataIndex: 'target_brands',
              width: 200,
              render: (brands: string[]) => (
                <Space size={4} wrap>
                  {brands.map((brand, index) => (
                    <Tag key={brand} color={index === 0 ? 'blue' : undefined}>
                      {brand}
                    </Tag>
                  ))}
                </Space>
              ),
            },
            {
              title: '问题 / 平台',
              width: 110,
              render: (_, record) => `${record.questions.length} × ${record.channels.length}`,
            },
            {
              title: '状态',
              dataIndex: 'status',
              width: 160,
              render: (value: TaskStatus, record) =>
                value === 'running' ? (
                  <Progress percent={record.progress} size="small" />
                ) : (
                  <Tooltip title={record.error_message}>
                    <Tag color={STATUS_META[value].color}>{STATUS_META[value].text}</Tag>
                  </Tooltip>
                ),
            },
            {
              title: '我方最佳排名',
              width: 120,
              render: (_, record) => {
                const primary = record.report?.brands?.find((b) => b.is_target);
                return primary?.best_rank ? (
                  <Tag color="green">第 {primary.best_rank} 位</Tag>
                ) : (
                  <Typography.Text type="secondary">-</Typography.Text>
                );
              },
            },
            {
              title: '创建时间',
              dataIndex: 'created_at',
              width: 150,
              render: (value: string) => formatDateTime(value, 'MM-DD HH:mm'),
            },
            {
              title: '操作',
              width: 130,
              render: (_, record) => (
                <Space size={4}>
                  <Button
                    size="small"
                    icon={<RedoOutlined />}
                    disabled={record.status === 'running' || record.status === 'pending'}
                    onClick={() => rerunMutation.mutate(record.id)}
                  >
                    重跑
                  </Button>
                  <Button
                    size="small"
                    danger
                    icon={<DeleteOutlined />}
                    onClick={() =>
                      modal.confirm({
                        title: '删除该观测任务？',
                        content:
                          record.status === 'running' || record.status === 'pending'
                            ? '任务仍在执行或排队，将先强制取消再删除。关联的回答、分析结果及历史运行记录会一并删除。'
                            : '关联的回答、分析结果及历史运行记录会一并删除。',
                        onOk: () => removeMutation.mutateAsync(record.id),
                      })
                    }
                  />
                </Space>
              ),
            },
          ]}
        />
      </Card>

      <Modal
        title="手动添加已发文章链接"
        open={linkOpen}
        onCancel={() => setLinkOpen(false)}
        onOk={() => addLinkMutation.mutate()}
        confirmLoading={addLinkMutation.isPending}
        okText="添加"
      >
        <Form form={linkForm} layout="vertical">
          <Form.Item
            name="url"
            label="文章链接"
            rules={[{ required: true, message: '请填写文章 URL' }]}
          >
            <Input placeholder="https://..." />
          </Form.Item>
          <Form.Item name="title" label="标题（可选）">
            <Input placeholder="便于识别" />
          </Form.Item>
          <Form.Item name="platform" label="平台（可选）">
            <Input placeholder="如 zhihu / yidian" />
          </Form.Item>
          <Form.Item name="account_id" label="发文账号（可选）">
            <Select
              allowClear
              placeholder="选择账号"
              options={publishAccounts.map((a) => ({
                label: `${a.name}（${a.platform}）`,
                value: a.id,
              }))}
            />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="新建 GEO 观测"
        open={open}
        width={720}
        onCancel={() => setOpen(false)}
        onOk={() => createMutation.mutate()}
        confirmLoading={createMutation.isPending}
        okText="开始观测"
      >
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="任务名称">
            <Input placeholder="留空则自动命名" />
          </Form.Item>

          <Form.Item
            name="target_brands"
            label="关注的品牌 / 公司"
            rules={[{ required: true, message: '至少填一个品牌' }]}
            extra="第一个视为我方品牌，报告会围绕它展开；其余作为竞品对比"
          >
            <Select mode="tags" placeholder="回车添加" tokenSeparators={[',', '，']} />
          </Form.Item>

          <Form.Item
            name="questions"
            label="要向 AI 提的问题"
            rules={[{ required: true, message: '至少填一个问题' }]}
            extra="尽量贴近真实用户会问 AI 的说法，问题越具体，观测结果越有参考价值"
          >
            <Select
              mode="tags"
              placeholder="回车添加一条问题"
              options={SAMPLE_QUESTIONS.map((q) => ({ label: q, value: q }))}
            />
          </Form.Item>

          <Form.Item
            name="channels"
            label="观测的 AI 平台"
            rules={[{ required: true, message: '至少选一个平台' }]}
          >
            <Select
              mode="multiple"
              placeholder="选择平台"
              options={channels.map((c) => ({
                label: `${c.name}${c.logged_in ? '' : '（未登录）'}`,
                value: c.channel,
                disabled: !c.enabled,
              }))}
            />
          </Form.Item>

          <Alert
            type="info"
            showIcon
            message={`本次将执行 问题数 × 平台数 次抓取，每次约 30 秒到 2 分钟`}
          />
        </Form>
      </Modal>
    </>
  );
}
