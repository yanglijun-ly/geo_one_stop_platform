import { useEffect, useState } from 'react';
import {
  App,
  Button,
  Card,
  Drawer,
  Form,
  Input,
  List,
  Modal,
  Select,
  Space,
  Splitter,
  Tag,
  Typography,
} from 'antd';
import {
  HistoryOutlined,
  RollbackOutlined,
  SaveOutlined,
  SendOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useParams } from 'react-router-dom';
import dayjs from 'dayjs';

import { articleApi, llmProfileApi } from '@/api';
import DocumentEditor from '@/components/DocumentEditor';
import PageHeader from '@/components/PageHeader';
import type { ArticleStatus } from '@/types';

const QUICK_INSTRUCTIONS = [
  '润色语言，让表达更专业流畅',
  '扩写，补充更多具体数据和案例',
  '精简，删掉冗余表达，压缩到八成篇幅',
  '增强 GEO 友好度：结论前置、拆分小标题、补充问答式段落',
  '改写成更口语化、更适合社区平台的风格',
];

export default function ArticleEditorPage() {
  const { id } = useParams();
  const articleId = Number(id);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { message } = App.useApp();

  const [content, setContent] = useState('');
  const [title, setTitle] = useState('');
  const [tags, setTags] = useState<string[]>([]);
  const [status, setStatus] = useState<ArticleStatus>('draft');
  const [historyOpen, setHistoryOpen] = useState(false);
  const [polishOpen, setPolishOpen] = useState(false);
  const [instruction, setInstruction] = useState(QUICK_INSTRUCTIONS[0]);
  const [polishResult, setPolishResult] = useState<string | null>(null);
  const [polishProfileId, setPolishProfileId] = useState<number | null>(null);

  const { data: article } = useQuery({
    queryKey: ['article', articleId],
    queryFn: () => articleApi.get(articleId),
    enabled: Number.isFinite(articleId),
  });

  const { data: versions = [] } = useQuery({
    queryKey: ['article-versions', articleId],
    queryFn: () => articleApi.versions(articleId),
    enabled: historyOpen,
  });

  const { data: profiles = [] } = useQuery({
    queryKey: ['llm-profiles'],
    queryFn: llmProfileApi.list,
  });

  useEffect(() => {
    if (!article) return;
    setContent(article.content);
    setTitle(article.title);
    setTags(article.tags);
    setStatus(article.status);
  }, [article]);

  const saveMutation = useMutation({
    mutationFn: (saveVersion: boolean) =>
      articleApi.update(articleId, {
        title,
        content,
        tags,
        status,
        save_version: saveVersion,
        version_note: saveVersion ? '手动存档' : '',
      }),
    onSuccess: () => {
      message.success('已保存');
      queryClient.invalidateQueries({ queryKey: ['article', articleId] });
      queryClient.invalidateQueries({ queryKey: ['articles'] });
    },
  });

  const polishMutation = useMutation({
    mutationFn: () =>
      articleApi.polish(articleId, { instruction, llm_profile_id: polishProfileId }),
    onSuccess: (data) => setPolishResult(data.revised),
  });

  const restoreMutation = useMutation({
    mutationFn: (versionId: number) => articleApi.restore(articleId, versionId),
    onSuccess: (data) => {
      message.success('已回滚');
      setContent(data.content);
      setTitle(data.title);
      setHistoryOpen(false);
      queryClient.invalidateQueries({ queryKey: ['article-versions', articleId] });
    },
  });

  return (
    <>
      <PageHeader
        title="编辑文章"
        description={
          article
            ? `创建于 ${dayjs(article.created_at).format('YYYY-MM-DD HH:mm')} · ${article.word_count} 字`
            : ''
        }
        extra={
          <>
            <Button icon={<HistoryOutlined />} onClick={() => setHistoryOpen(true)}>
              版本历史
            </Button>
            <Button
              icon={<ThunderboltOutlined />}
              onClick={() => {
                setPolishResult(null);
                setPolishOpen(true);
              }}
            >
              AI 改写
            </Button>
            <Button
              icon={<SaveOutlined />}
              loading={saveMutation.isPending}
              onClick={() => saveMutation.mutate(true)}
            >
              保存并存档
            </Button>
            <Button
              type="primary"
              icon={<SendOutlined />}
              onClick={async () => {
                await saveMutation.mutateAsync(false);
                navigate(`/publish?articleId=${articleId}`);
              }}
            >
              去发送
            </Button>
          </>
        }
      />

      <Splitter className="page-splitter" style={{ minHeight: 680 }}>
        <Splitter.Panel defaultSize="76%" min={480} collapsible>
          <Card size="small" style={{ height: '100%', marginRight: 8 }}>
            <DocumentEditor value={content} onChange={setContent} height={640} />
          </Card>
        </Splitter.Panel>
        <Splitter.Panel defaultSize="24%" min={220} max={420} collapsible>
          <Card size="small" title="文章属性">
            <Form layout="vertical" size="small">
              <Form.Item label="标题">
                <Input value={title} onChange={(e) => setTitle(e.target.value)} />
              </Form.Item>
              <Form.Item label="标签">
                <Select
                  mode="tags"
                  value={tags}
                  onChange={setTags}
                  style={{ width: '100%' }}
                  tokenSeparators={[',', '，']}
                />
              </Form.Item>
              <Form.Item label="状态">
                <Select
                  value={status}
                  onChange={setStatus}
                  options={[
                    { value: 'draft', label: '草稿' },
                    { value: 'ready', label: '待发布' },
                    { value: 'published', label: '已发布' },
                    { value: 'archived', label: '已归档' },
                  ]}
                />
              </Form.Item>
            </Form>
          </Card>

          {article?.gen_meta && Object.keys(article.gen_meta).length > 0 && (
            <Card size="small" title="生成信息" style={{ marginTop: 12 }}>
              <Space direction="vertical" size={4} style={{ fontSize: 12 }}>
                <Typography.Text type="secondary">
                  模型：{String(article.gen_meta.model ?? '-')}
                </Typography.Text>
                <Typography.Text type="secondary">
                  耗时：{String(article.gen_meta.latency_ms ?? '-')} ms
                </Typography.Text>
                <Typography.Text type="secondary">
                  Tokens：{String(article.gen_meta.prompt_tokens ?? 0)} +{' '}
                  {String(article.gen_meta.completion_tokens ?? 0)}
                </Typography.Text>
              </Space>
            </Card>
          )}
        </Splitter.Panel>
      </Splitter>

      <Drawer
        title="版本历史"
        width={520}
        open={historyOpen}
        onClose={() => setHistoryOpen(false)}
      >
        <List
          dataSource={versions}
          renderItem={(item) => (
            <List.Item
              actions={[
                <Button
                  key="restore"
                  size="small"
                  icon={<RollbackOutlined />}
                  onClick={() => restoreMutation.mutate(item.id)}
                >
                  回滚
                </Button>,
              ]}
            >
              <List.Item.Meta
                title={
                  <Space>
                    <span>v{item.version}</span>
                    <Tag>{item.change_source}</Tag>
                    {item.note && <Typography.Text type="secondary">{item.note}</Typography.Text>}
                  </Space>
                }
                description={dayjs(item.created_at).format('YYYY-MM-DD HH:mm:ss')}
              />
            </List.Item>
          )}
        />
      </Drawer>

      <Modal
        title="AI 改写"
        open={polishOpen}
        width={880}
        onCancel={() => setPolishOpen(false)}
        footer={
          <Space>
            <Button onClick={() => setPolishOpen(false)}>取消</Button>
            <Button
              type="primary"
              loading={polishMutation.isPending}
              onClick={() => polishMutation.mutate()}
            >
              生成改写
            </Button>
            <Button
              type="primary"
              disabled={!polishResult}
              onClick={() => {
                if (polishResult) setContent(polishResult);
                setPolishOpen(false);
                message.success('已应用改写结果，记得保存');
              }}
            >
              应用到编辑器
            </Button>
          </Space>
        }
      >
        <Space direction="vertical" style={{ width: '100%' }}>
          <Select
            style={{ width: '100%' }}
            allowClear
            placeholder="使用默认模型配置"
            value={polishProfileId}
            onChange={setPolishProfileId}
            options={profiles.map((p) => ({
              label: `${p.name}${p.is_default ? '（默认）' : ''} · ${p.model}`,
              value: p.id,
              disabled: !p.enabled,
            }))}
          />
          <Select
            style={{ width: '100%' }}
            value={instruction}
            onChange={setInstruction}
            options={QUICK_INSTRUCTIONS.map((v) => ({ value: v, label: v }))}
          />
          <Input.TextArea
            rows={2}
            value={instruction}
            onChange={(e) => setInstruction(e.target.value)}
            placeholder="也可以直接写自定义改写要求"
          />
          {polishResult && (
            <div className="answer-text" style={{ maxHeight: 400 }}>
              {polishResult}
            </div>
          )}
        </Space>
      </Modal>
    </>
  );
}
