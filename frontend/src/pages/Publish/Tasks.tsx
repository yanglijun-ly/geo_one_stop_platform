import { useState } from 'react';
import { App, Button, Card, Space, Table, Tag, Timeline, Typography } from 'antd';
import { DeleteOutlined, LinkOutlined, RedoOutlined } from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import dayjs from 'dayjs';

import { publishApi } from '@/api';
import PageHeader from '@/components/PageHeader';
import { isBackgroundRefreshing } from '@/components/BackgroundRefreshIndicator';
import type { PublishTask, TaskStatus } from '@/types';

export const STATUS_META: Record<TaskStatus, { color: string; text: string }> = {
  pending: { color: 'default', text: '排队中' },
  running: { color: 'processing', text: '执行中' },
  success: { color: 'success', text: '成功' },
  failed: { color: 'error', text: '失败' },
  cancelled: { color: 'warning', text: '已取消' },
};

export default function PublishTasksPage() {
  const queryClient = useQueryClient();
  const { message } = App.useApp();
  const [page, setPage] = useState(1);

  const { data, isFetching, isLoading } = useQuery({
    queryKey: ['publish-tasks', page],
    queryFn: () => publishApi.tasks({ page, page_size: 10 }),
    placeholderData: keepPreviousData,
    // 有任务在跑时自动刷新，跑完就停下来
    refetchInterval: (query) =>
      query.state.data?.items.some((t) => t.status === 'pending' || t.status === 'running')
        ? 3000
        : false,
  });

  const tasksRefreshing = isBackgroundRefreshing(isFetching, isLoading);

  const retryMutation = useMutation({
    mutationFn: publishApi.retry,
    onSuccess: () => {
      message.success('已重新入队');
      queryClient.invalidateQueries({ queryKey: ['publish-tasks'] });
    },
  });

  const openResultMutation = useMutation({
    mutationFn: publishApi.openResult,
    onSuccess: (res) => message.success(res.message || '已在发文登录浏览器中打开'),
    onError: () => message.error('打开失败，请确认后端已启动且该账号已登录'),
  });

  const removeMutation = useMutation({
    mutationFn: publishApi.removeTask,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['publish-tasks'] }),
  });

  return (
    <>
      <PageHeader
        title="发布记录"
        description="每条投递任务的执行状态、结果链接与日志。点「打开」会用发文登录浏览器弹出，与日常 Chrome 账号相互独立。"
        refreshing={tasksRefreshing}
      />
      <Card size="small">
        <Table<PublishTask>
          rowKey="id"
          size="small"
          loading={isLoading}
          dataSource={data?.items ?? []}
          pagination={{
            current: page,
            pageSize: 10,
            total: data?.total ?? 0,
            onChange: setPage,
          }}
          expandable={{
            expandedRowRender: (record) => (
              <Space direction="vertical" style={{ width: '100%' }}>
                {record.error_message && (
                  <Typography.Text type="danger">{record.error_message}</Typography.Text>
                )}
                {record.logs.length > 0 && (
                  <Timeline
                    items={record.logs.map((log) => ({
                      color: log.level === 'warning' ? 'orange' : 'blue',
                      children: log.message,
                    }))}
                  />
                )}
                {Object.keys(record.result_detail).length > 0 && (
                  <pre style={{ fontSize: 12, margin: 0 }}>
                    {JSON.stringify(record.result_detail, null, 2)}
                  </pre>
                )}
              </Space>
            ),
          }}
          columns={[
            { title: '#', dataIndex: 'id', width: 60 },
            { title: '平台', dataIndex: 'platform', width: 110 },
            { title: '文章 ID', dataIndex: 'article_id', width: 90 },
            {
              title: '状态',
              dataIndex: 'status',
              width: 100,
              render: (value: TaskStatus) => (
                <Tag color={STATUS_META[value].color}>{STATUS_META[value].text}</Tag>
              ),
            },
            {
              title: '结果链接',
              dataIndex: 'result_url',
              render: (url: string, record) =>
                url ? (
                  <Button
                    type="link"
                    size="small"
                    icon={<LinkOutlined />}
                    loading={openResultMutation.isPending}
                    onClick={() => openResultMutation.mutate(record.id)}
                    title="用发文登录浏览器打开（与配置中心登录同一套账号）"
                  >
                    打开
                  </Button>
                ) : (
                  '-'
                ),
            },
            {
              title: '重试',
              dataIndex: 'retry_count',
              width: 70,
            },
            {
              title: '完成时间',
              dataIndex: 'finished_at',
              width: 160,
              render: (value: string | null) =>
                value ? dayjs(value).format('MM-DD HH:mm:ss') : '-',
            },
            {
              title: '操作',
              width: 140,
              render: (_, record) => (
                <Space size={4}>
                  <Button
                    size="small"
                    icon={<RedoOutlined />}
                    loading={retryMutation.isPending}
                    onClick={() => retryMutation.mutate(record.id)}
                  >
                    重试
                  </Button>
                  <Button
                    size="small"
                    danger
                    icon={<DeleteOutlined />}
                    onClick={() => removeMutation.mutate(record.id)}
                  />
                </Space>
              ),
            },
          ]}
        />
      </Card>
    </>
  );
}
