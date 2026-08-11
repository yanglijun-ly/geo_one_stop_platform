import { useState } from 'react';
import { App, Button, Card, Input, Select, Space, Table, Tag, Upload } from 'antd';
import {
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  SendOutlined,
  UploadOutlined,
} from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import dayjs from 'dayjs';

import { articleApi } from '@/api';
import PageHeader from '@/components/PageHeader';
import type { ArticleBrief, ArticleStatus } from '@/types';

const STATUS_META: Record<ArticleStatus, { color: string; text: string }> = {
  draft: { color: 'default', text: '草稿' },
  ready: { color: 'blue', text: '待发布' },
  published: { color: 'success', text: '已发布' },
  archived: { color: 'warning', text: '已归档' },
};

export default function ArticleListPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { modal, message } = App.useApp();
  const [page, setPage] = useState(1);
  const [keyword, setKeyword] = useState('');
  const [status, setStatus] = useState<string | undefined>();
  const [uploading, setUploading] = useState(false);

  const { data, isLoading } = useQuery({
    queryKey: ['articles', page, keyword, status],
    queryFn: () => articleApi.list({ page, page_size: 10, keyword, status }),
  });

  const removeMutation = useMutation({
    mutationFn: articleApi.remove,
    onSuccess: () => {
      message.success('已删除');
      queryClient.invalidateQueries({ queryKey: ['articles'] });
    },
  });

  const handleUpload = async (file: File) => {
    const name = file.name.toLowerCase();
    if (!name.endsWith('.docx')) {
      message.error(`仅支持 .docx Word 文件：${file.name}`);
      return Upload.LIST_IGNORE;
    }
    setUploading(true);
    try {
      const article = await articleApi.importDocx(file);
      message.success(`已导入《${article.title}》`);
      queryClient.invalidateQueries({ queryKey: ['articles'] });
    } catch (err) {
      message.error(
        (err as { response?: { data?: { message?: string } } })?.response?.data
          ?.message || `导入失败：${file.name}`,
      );
      console.error(err);
    } finally {
      setUploading(false);
    }
    return false;
  };

  const handleExport = async (record: ArticleBrief) => {
    try {
      await articleApi.exportDocx(record.id, record.title);
      message.success('已开始下载 Word');
    } catch {
      message.error('导出失败');
    }
  };

  return (
    <>
      <PageHeader
        title="文章库"
        description="管理已生成的文章，也可上传本地 Word（.docx）入库后编辑投递"
        extra={
          <Space>
            <Upload
              accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
              showUploadList={false}
              multiple
              beforeUpload={(file) => handleUpload(file)}
            >
              <Button icon={<UploadOutlined />} loading={uploading}>
                上传 Word
              </Button>
            </Upload>
            <Button type="primary" onClick={() => navigate('/writer')}>
              去生成新文章
            </Button>
          </Space>
        }
      />
      <Card size="small">
        <Space style={{ marginBottom: 12 }}>
          <Input.Search
            allowClear
            placeholder="搜索标题或正文"
            style={{ width: 260 }}
            onSearch={(value) => {
              setKeyword(value);
              setPage(1);
            }}
          />
          <Select
            allowClear
            placeholder="全部状态"
            style={{ width: 140 }}
            value={status}
            onChange={(value) => {
              setStatus(value);
              setPage(1);
            }}
            options={Object.entries(STATUS_META).map(([value, meta]) => ({
              value,
              label: meta.text,
            }))}
          />
        </Space>

        <Table<ArticleBrief>
          rowKey="id"
          loading={isLoading || uploading}
          dataSource={data?.items ?? []}
          pagination={{
            current: page,
            pageSize: 10,
            total: data?.total ?? 0,
            onChange: setPage,
            showTotal: (total) => `共 ${total} 篇`,
          }}
          columns={[
            {
              title: '标题',
              dataIndex: 'title',
              render: (title: string, record) => (
                <a onClick={() => navigate(`/articles/${record.id}`)}>{title || '未命名'}</a>
              ),
            },
            {
              title: '摘要',
              dataIndex: 'summary',
              ellipsis: true,
              width: 320,
            },
            {
              title: '标签',
              dataIndex: 'tags',
              width: 200,
              render: (tags: string[]) => (
                <Space size={4} wrap>
                  {tags.slice(0, 3).map((tag) => (
                    <Tag key={tag}>{tag}</Tag>
                  ))}
                </Space>
              ),
            },
            {
              title: '字数',
              dataIndex: 'word_count',
              width: 80,
            },
            {
              title: '状态',
              dataIndex: 'status',
              width: 90,
              render: (value: ArticleStatus) => (
                <Tag color={STATUS_META[value]?.color}>{STATUS_META[value]?.text}</Tag>
              ),
            },
            {
              title: '更新时间',
              dataIndex: 'updated_at',
              width: 160,
              render: (value: string) => dayjs(value).format('YYYY-MM-DD HH:mm'),
            },
            {
              title: '操作',
              width: 260,
              render: (_, record) => (
                <Space size={4}>
                  <Button
                    size="small"
                    icon={<EditOutlined />}
                    onClick={() => navigate(`/articles/${record.id}`)}
                  >
                    编辑
                  </Button>
                  <Button
                    size="small"
                    icon={<DownloadOutlined />}
                    onClick={() => handleExport(record)}
                  >
                    Word
                  </Button>
                  <Button
                    size="small"
                    type="primary"
                    icon={<SendOutlined />}
                    onClick={() => navigate(`/publish?articleId=${record.id}`)}
                  >
                    去发送
                  </Button>
                  <Button
                    size="small"
                    danger
                    icon={<DeleteOutlined />}
                    onClick={() =>
                      modal.confirm({
                        title: `删除《${record.title}》？`,
                        content: '该操作不可恢复。',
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
    </>
  );
}
