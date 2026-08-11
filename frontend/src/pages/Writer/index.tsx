import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Collapse,
  Divider,
  Form,
  Input,
  InputNumber,
  List,
  Select,
  Slider,
  Space,
  Splitter,
  Switch,
  Tag,
  Typography,
} from 'antd';
import {
  ClearOutlined,
  DownloadOutlined,
  PictureOutlined,
  ReloadOutlined,
  SaveOutlined,
  SendOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';

import { articleApi, llmProfileApi, mediaApi, promptApi, settingApi } from '@/api';
import { streamPost } from '@/api/client';
import DocumentEditor from '@/components/DocumentEditor';
import PageHeader from '@/components/PageHeader';
import type { GenerateRequest, LLMProfile, MediaAsset, PromptTemplate } from '@/types';
import {
  DEFAULT_WRITER_FORM,
  STYLE_PRESETS,
  abortWriterGeneration,
  appendWriterContent,
  appendWriterReasoning,
  beginWriterGeneration,
  clearWriterDraft,
  endWriterGeneration,
  getWriterDraft,
  patchWriterDraft,
  setActiveVariant,
  subscribeWriterDraft,
  syncActiveContent,
  toggleVariantSelected,
  updateVariant,
  type WriterFormValues,
  type WriterVariant,
} from './draftStore';

const GENERATE_CONCURRENCY = 10;
const TOPIC_RULES = [{ required: true, message: '请输入主题' }];
const STYLES_RULES = [{ required: true, message: '请至少选一种风格' }];
/** useQuery 默认值必须稳定引用，否则会触发 effect 死循环 */
const EMPTY_MEDIA: MediaAsset[] = [];
const EMPTY_PROFILES: LLMProfile[] = [];
const EMPTY_TEMPLATES: PromptTemplate[] = [];
const EMPTY_STYLES: string[] = [];

async function runWithConcurrency<T>(
  items: T[],
  limit: number,
  worker: (item: T) => Promise<void>,
  signal: AbortSignal,
): Promise<void> {
  let cursor = 0;
  const runners = Array.from({ length: Math.min(limit, items.length) || 0 }, async () => {
    while (true) {
      if (signal.aborted) return;
      const index = cursor++;
      if (index >= items.length) return;
      await worker(items[index]);
    }
  });
  await Promise.all(runners);
}

function useWriterDraft() {
  return useSyncExternalStore(subscribeWriterDraft, getWriterDraft, getWriterDraft);
}

function variantStatusTag(variant: WriterVariant) {
  if (variant.status === 'running') return <Tag color="processing">生成中</Tag>;
  if (variant.status === 'done') return <Tag color="success">完成</Tag>;
  if (variant.status === 'failed') return <Tag color="error">失败</Tag>;
  return <Tag>排队</Tag>;
}

export default function WriterPage() {
  const { message, modal } = App.useApp();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [form] = Form.useForm<WriterFormValues>();
  const draft = useWriterDraft();
  const [illustrationCount, setIllustrationCount] = useState(2);
  const [illustrationAssetIds, setIllustrationAssetIds] = useState<number[]>([]);
  const [illustrating, setIllustrating] = useState(false);
  const [applyToAllVariants, setApplyToAllVariants] = useState(false);

  const { data: templatesData } = useQuery({
    queryKey: ['prompts', 'article'],
    queryFn: () => promptApi.list('article'),
  });
  const templates = templatesData ?? EMPTY_TEMPLATES;

  const { data: illustrationData } = useQuery({
    queryKey: ['media', 'illustration'],
    queryFn: () => mediaApi.list('illustration'),
  });
  const illustrationLibrary = illustrationData ?? EMPTY_MEDIA;

  // 图库加载后默认全选；依赖用 id 列表，避免数组引用抖动
  const illustrationIdsKey = illustrationLibrary.map((i) => i.id).join(',');
  useEffect(() => {
    if (!illustrationIdsKey) {
      setIllustrationAssetIds((prev) => (prev.length ? [] : prev));
      return;
    }
    const ids = illustrationIdsKey.split(',').map(Number);
    setIllustrationAssetIds((prev) => {
      const valid = new Set(ids);
      const kept = prev.filter((id) => valid.has(id));
      if (kept.length) {
        if (kept.length === prev.length && kept.every((id, i) => id === prev[i])) return prev;
        return kept;
      }
      return ids;
    });
  }, [illustrationIdsKey]);

  const { data: profilesData } = useQuery({
    queryKey: ['llm-profiles'],
    queryFn: llmProfileApi.list,
  });
  const profiles = profilesData ?? EMPTY_PROFILES;

  const { data: writerStyles, refetch: refetchStyles } = useQuery({
    queryKey: ['writer-styles'],
    queryFn: settingApi.getWriterStyles,
  });
  const customStyles = writerStyles?.custom ?? EMPTY_STYLES;

  useEffect(() => {
    const draftForm = getWriterDraft().form;
    form.setFieldsValue({ ...DEFAULT_WRITER_FORM, ...draftForm });
    // 仅挂载时回填，勿依赖会变化的草稿引用
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [form]);

  const profileId = Form.useWatch('llm_profile_id', form);
  const activeProfile = useMemo(
    () => profiles.find((p) => p.id === profileId) ?? profiles.find((p) => p.is_default),
    [profiles, profileId],
  );

  const useCustom = Form.useWatch('use_custom_prompt', form);
  const selectedId = Form.useWatch('prompt_template_id', form);
  const watchedStylesRaw = Form.useWatch('styles', form);
  const watchedStyles = Array.isArray(watchedStylesRaw)
    ? (watchedStylesRaw as string[])
    : typeof watchedStylesRaw === 'string' && watchedStylesRaw
      ? [watchedStylesRaw]
      : [];
  const styleCount = watchedStyles.length;
  const multiStyle = styleCount > 1;

  const styleOptions = useMemo(() => {
    const presetSet = new Set(STYLE_PRESETS);
    return [
      {
        label: '预设风格',
        options: STYLE_PRESETS.map((s) => ({ label: s, value: s })),
      },
      {
        label: '我的常用',
        options: customStyles
          .filter((s) => !presetSet.has(s))
          .map((s) => ({ label: s, value: s })),
      },
    ].filter((g) => g.options.length > 0);
  }, [customStyles]);

  const unsavedCustom = useMemo(() => {
    const presetSet = new Set(STYLE_PRESETS);
    const savedSet = new Set(customStyles);
    return watchedStyles
      .map((s) => String(s).trim())
      .filter((s) => s && !presetSet.has(s) && !savedSet.has(s));
  }, [watchedStyles, customStyles]);

  const selected = useMemo(
    () => templates.find((t) => t.id === selectedId),
    [templates, selectedId],
  );

  useEffect(() => {
    const current =
      form.getFieldValue('prompt_template_id') ?? getWriterDraft().form.prompt_template_id;
    if (!templates.length || current) return;
    const fallback = templates.find((t) => t.is_default) ?? templates[0];
    form.setFieldValue('prompt_template_id', fallback.id);
    patchWriterDraft({ form: { prompt_template_id: fallback.id } });
  }, [templates, form]);

  useEffect(() => {
    if (useCustom && selected && !form.getFieldValue('system_prompt')) {
      form.setFieldsValue({
        system_prompt: selected.system_prompt,
        user_prompt: selected.user_prompt,
      });
      patchWriterDraft({
        form: {
          system_prompt: selected.system_prompt,
          user_prompt: selected.user_prompt,
        },
      });
    }
  }, [useCustom, selected, form]);

  const saveCustomStyles = async (toAdd: string[]) => {
    const next = Array.from(
      new Set([...customStyles, ...toAdd.map((s) => s.trim()).filter(Boolean)]),
    );
    await settingApi.saveWriterStyles({ custom: next });
    await queryClient.invalidateQueries({ queryKey: ['writer-styles'] });
    message.success(`已保存 ${toAdd.length} 个常用风格`);
  };

  const handleSaveCurrentStyles = async () => {
    if (!unsavedCustom.length) {
      message.info('当前没有可保存的新自定义风格');
      return;
    }
    await saveCustomStyles(unsavedCustom);
  };

  const handleManageCustomStyles = () => {
    if (!customStyles.length) {
      message.info('还没有已保存的常用风格');
      return;
    }
    let pending = [...customStyles];
    modal.confirm({
      title: '管理常用风格',
      width: 480,
      content: (
        <div style={{ marginTop: 12 }}>
          <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
            取消勾选后点确定即可删除
          </Typography.Paragraph>
          <Checkbox.Group
            defaultValue={customStyles}
            style={{ display: 'flex', flexDirection: 'column', gap: 8 }}
            options={customStyles.map((s) => ({ label: s, value: s }))}
            onChange={(vals) => {
              pending = vals as string[];
            }}
          />
        </div>
      ),
      onOk: async () => {
        await settingApi.saveWriterStyles({ custom: pending });
        await refetchStyles();
        message.success('已更新常用风格');
      },
    });
  };

  const buildPayload = (
    values: WriterFormValues,
    style: string,
    save: boolean,
  ): GenerateRequest => ({
    topic: values.topic,
    keywords: values.keywords ?? [],
    prompt_template_id: values.use_custom_prompt ? null : values.prompt_template_id,
    system_prompt: values.use_custom_prompt ? values.system_prompt : null,
    user_prompt: values.use_custom_prompt ? values.user_prompt : null,
    variables: {
      audience: values.audience,
      word_count: values.word_count,
      style,
      extra_requirements: values.extra_requirements || '无',
    },
    llm_profile_id: values.llm_profile_id ?? null,
    model: values.model || null,
    temperature: values.temperature,
    max_tokens: values.max_tokens,
    save,
  });

  const handleGenerate = async () => {
    const values = await form.validateFields();
    const styles = (values.styles ?? []).map((s) => s.trim()).filter(Boolean);
    if (!styles.length) {
      message.warning('请至少选择一种文章风格');
      return;
    }
    patchWriterDraft({ form: { ...values, styles } });
    const controller = beginWriterGeneration(styles);
    const variants = getWriterDraft().variants;
    const batch = variants.length > 1;
    // 多风格并发；超过 10 路自动排队。单风格且开启流式时仍走流式。
    const useStream = !batch && values.stream;

    try {
      if (useStream) {
        const variant = variants[0];
        updateVariant(variant.id, { status: 'running', content: '', error: undefined });
        await streamPost(
          '/articles/generate/stream',
          buildPayload(values, variant.style, false),
          {
            onDelta: (delta) => appendWriterContent(delta),
            onReasoning: (delta) => appendWriterReasoning(delta),
          },
          controller.signal,
        );
        updateVariant(variant.id, {
          status: 'done',
          content: getWriterDraft().content,
        });
      } else {
        await runWithConcurrency(
          variants,
          GENERATE_CONCURRENCY,
          async (variant) => {
            if (controller.signal.aborted) return;
            updateVariant(variant.id, { status: 'running', content: '', error: undefined });
            try {
              const result = await articleApi.generate(
                buildPayload(values, variant.style, false),
                controller.signal,
              );
              if (controller.signal.aborted) return;
              updateVariant(variant.id, { status: 'done', content: result.content });
              if (getWriterDraft().activeVariantId === variant.id) {
                patchWriterDraft({ content: result.content });
              }
            } catch (error) {
              const name = (error as Error).name;
              if (
                name === 'AbortError' ||
                name === 'CanceledError' ||
                controller.signal.aborted
              ) {
                return;
              }
              updateVariant(variant.id, {
                status: 'failed',
                error: (error as Error).message || '生成失败',
              });
            }
          },
          controller.signal,
        );
      }

      const latest = getWriterDraft().variants;
      const ok = latest.filter((v) => v.status === 'done').length;
      const fail = latest.filter((v) => v.status === 'failed').length;
      if (ok && !fail) {
        message.success(
          batch
            ? `已并发生成 ${ok} 篇不同风格 Word 文稿，可在下方直接编辑格式、配图并勾选保存`
            : '生成完成，可在下方直接编辑格式、配图并下载 Word',
        );
      } else if (ok && fail) {
        message.warning(`完成 ${ok} 篇，失败 ${fail} 篇`);
      } else if (fail) {
        message.error('全部生成失败');
      }
    } catch (error) {
      if ((error as Error).name !== 'AbortError' && (error as Error).name !== 'CanceledError') {
        message.error((error as Error).message || '生成失败');
      }
    } finally {
      endWriterGeneration();
    }
  };

  const handleIllustrate = async () => {
    const { content, variants, activeVariantId } = getWriterDraft();
    if (!content.trim()) {
      message.warning('请先生成文章');
      return;
    }
    if (!illustrationLibrary.length) {
      message.warning('配图库为空，请先到「配置中心 → 图片库」上传配图');
      return;
    }
    if (!illustrationAssetIds.length) {
      message.warning('请至少勾选一张可用配图');
      return;
    }
    if (illustrationCount <= 0) {
      message.warning('配图数量至少为 1');
      return;
    }

    const targets =
      applyToAllVariants && variants.length
        ? variants.filter((v) => v.status === 'done' && v.content.trim())
        : activeVariantId
          ? variants.filter((v) => v.id === activeVariantId && v.content.trim())
          : [];

    const items =
      targets.length > 0
        ? targets
        : content.trim()
          ? [{ id: 'single', content }]
          : [];

    if (!items.length) {
      message.warning('没有可配图的文章');
      return;
    }

    setIllustrating(true);
    try {
      let totalInserted = 0;
      for (const item of items) {
        const result = await mediaApi.illustrate({
          content: item.content,
          count: illustrationCount,
          asset_ids: illustrationAssetIds,
          replace_existing: true,
        });
        totalInserted += result.inserted;
        if (item.id === 'single') {
          syncActiveContent(result.content);
        } else {
          updateVariant(item.id, { content: result.content });
          if (item.id === getWriterDraft().activeVariantId) {
            patchWriterDraft({ content: result.content });
          }
        }
      }
      if (totalInserted > 0) {
        message.success(
          items.length > 1
            ? `已为 ${items.length} 篇重新随机配图（共插入 ${totalInserted} 张）`
            : `已随机插入 ${totalInserted} 张配图，可再次点击重新随机`,
        );
      } else {
        message.warning('未能插入配图：段落过少或可选图片不足，请调整数量/范围');
      }
    } catch (error) {
      message.error((error as Error).message || '配图失败');
    } finally {
      setIllustrating(false);
    }
  };

  const handleStop = () => {
    abortWriterGeneration();
  };

  const handleSaveSelected = async (thenPublish: boolean) => {
    const { variants, content, form: draftForm } = getWriterDraft();
    const ready = variants.filter((v) => v.selected && v.status === 'done' && v.content.trim());

    // 兼容：没有变体列表时，保存当前编辑区
    const items =
      ready.length > 0
        ? ready
        : content.trim()
          ? [
              {
                id: 'single',
                style: draftForm.styles[0] || '默认',
                content,
                status: 'done' as const,
                selected: true,
              },
            ]
          : [];

    if (!items.length) {
      message.warning('请先勾选至少一篇已生成的文章');
      return;
    }

    const values = form.getFieldsValue(true);
    const createdIds: number[] = [];
    for (const item of items) {
      const article = await articleApi.create({
        content: item.content,
        tags: [...(values.keywords ?? []), `风格:${item.style}`].filter(Boolean),
        status: 'draft',
      });
      createdIds.push(article.id);
    }

    clearWriterDraft();
    form.setFieldsValue(DEFAULT_WRITER_FORM);
    message.success(`已保存 ${createdIds.length} 篇文章到文章库`);
    if (thenPublish && createdIds.length === 1) {
      navigate(`/publish?articleId=${createdIds[0]}`);
    } else {
      navigate(createdIds.length === 1 ? `/articles/${createdIds[0]}` : '/articles');
    }
  };

  const handleClear = () => {
    modal.confirm({
      title: '清空当前内容？',
      content: '未保存的内容会丢失。',
      onOk: () => {
        clearWriterDraft();
        form.setFieldsValue(DEFAULT_WRITER_FORM);
      },
    });
  };

  const selectedCount = draft.variants.filter(
    (v) => v.selected && v.status === 'done' && v.content.trim(),
  ).length;
  const canSave =
    selectedCount > 0 || (!draft.variants.length && Boolean(draft.content.trim()));

  return (
    <>
      <PageHeader
        title="AI 生文"
        description="同一主题可选多种风格并发生成（最多 10 路并行），生成后可在 Word 式编辑器中直接改格式，再下载或入库"
      />
      <Splitter className="page-splitter" style={{ minHeight: 720 }}>
        <Splitter.Panel defaultSize="32%" min={280} max="48%" collapsible>
          <Card size="small" title="生成配置" style={{ height: '100%' }}>
            <Form
              form={form}
              layout="vertical"
              initialValues={DEFAULT_WRITER_FORM}
              size="small"
              onValuesChange={(_, all) => {
                // 避免无实质变化时反复写草稿触发整页重渲，进而和 Form.Item 形成更新死循环
                const prev = getWriterDraft().form;
                const next = { ...prev, ...all };
                if (JSON.stringify(prev) === JSON.stringify(next)) return;
                patchWriterDraft({ form: all });
              }}
            >
              <Form.Item name="topic" label="文章主题" rules={TOPIC_RULES}>
                <Input.TextArea
                  rows={2}
                  placeholder="例如：2026 年国产协作办公软件选型指南"
                />
              </Form.Item>

              <Form.Item name="keywords" label="关键词">
                <Select
                  mode="tags"
                  placeholder="回车添加，会作为文章标签"
                  tokenSeparators={[',', '，']}
                />
              </Form.Item>

              <Form.Item
                name="styles"
                label="文章风格"
                rules={STYLES_RULES}
                extra="多风格并发生成（上限 10）；输出 Word 文档结构"
              >
                <Select
                  mode="tags"
                  placeholder="选择预设 / 我的常用，或输入后回车自定义"
                  tokenSeparators={[',', '，']}
                  options={styleOptions}
                />
              </Form.Item>
              <Space size={8} wrap style={{ marginTop: -12, marginBottom: 12 }}>
                <Button
                  type="link"
                  size="small"
                  style={{ padding: 0, height: 'auto' }}
                  disabled={!unsavedCustom.length}
                  onClick={handleSaveCurrentStyles}
                >
                  保存自定义风格
                  {unsavedCustom.length ? `（${unsavedCustom.length}）` : ''}
                </Button>
                <Button
                  type="link"
                  size="small"
                  style={{ padding: 0, height: 'auto' }}
                  onClick={handleManageCustomStyles}
                >
                  管理常用
                </Button>
              </Space>

              <Form.Item name="word_count" label="期望字数">
                <InputNumber min={300} max={8000} step={100} style={{ width: '100%' }} />
              </Form.Item>

              <Form.Item name="audience" label="目标读者">
                <Input />
              </Form.Item>

              <Form.Item name="extra_requirements" label="额外要求">
                <Input.TextArea rows={2} placeholder="例如：必须包含一个横向对比表格" />
              </Form.Item>

              <Divider style={{ margin: '8px 0' }} />

              <Form.Item
                name="use_custom_prompt"
                label="自定义提示词"
                valuePropName="checked"
                extra="关闭时使用下方选中的模板；开启后可直接编辑本次使用的提示词"
              >
                <Switch size="small" />
              </Form.Item>

              {!useCustom && (
                <Form.Item name="prompt_template_id" label="提示词模板">
                  <Select
                    options={templates.map((t) => ({
                      label: t.is_default ? `${t.name}（默认）` : t.name,
                      value: t.id,
                    }))}
                    placeholder="选择模板"
                  />
                </Form.Item>
              )}

              {!useCustom && selected && (
                <Collapse
                  size="small"
                  ghost
                  items={[
                    {
                      key: 'preview',
                      label: '查看当前模板内容',
                      children: (
                        <Space direction="vertical" size={4} style={{ width: '100%' }}>
                          <Typography.Text type="secondary">系统提示词</Typography.Text>
                          <Typography.Paragraph
                            style={{ fontSize: 12, whiteSpace: 'pre-wrap', marginBottom: 8 }}
                          >
                            {selected.system_prompt}
                          </Typography.Paragraph>
                          <Typography.Text type="secondary">用户提示词</Typography.Text>
                          <Typography.Paragraph
                            style={{ fontSize: 12, whiteSpace: 'pre-wrap', marginBottom: 0 }}
                          >
                            {selected.user_prompt}
                          </Typography.Paragraph>
                          <Space wrap size={4}>
                            {selected.variables.map((v) => (
                              <Tag key={v}>{`{${v}}`}</Tag>
                            ))}
                          </Space>
                        </Space>
                      ),
                    },
                  ]}
                />
              )}

              {useCustom && (
                <>
                  <Form.Item name="system_prompt" label="系统提示词">
                    <Input.TextArea rows={6} />
                  </Form.Item>
                  <Form.Item
                    name="user_prompt"
                    label="用户提示词"
                    extra="可用占位符：{topic} {keywords} {audience} {word_count} {style} {extra_requirements}；请输出 HTML 以生成 Word"
                  >
                    <Input.TextArea rows={5} />
                  </Form.Item>
                </>
              )}

              <Divider style={{ margin: '8px 0' }} />

              <Form.Item
                name="llm_profile_id"
                label="生文模型"
                extra={
                  activeProfile
                    ? `将使用 ${activeProfile.model} @ ${activeProfile.base_url}`
                    : '还没有可用的模型配置，请先到配置中心添加'
                }
              >
                <Select
                  allowClear
                  placeholder="使用默认模型配置"
                  options={profiles.map((p) => ({
                    label: `${p.name}${p.is_default ? '（默认）' : ''} · ${p.model}`,
                    value: p.id,
                    disabled: !p.enabled,
                  }))}
                />
              </Form.Item>

              <Collapse
                size="small"
                ghost
                items={[
                  {
                    key: 'model',
                    label: '模型参数',
                    children: (
                      <>
                        <Form.Item
                          name="model"
                          label="临时覆盖模型名"
                          extra="留空则用上面所选配置自带的模型"
                        >
                          <Input placeholder="deepseek-v4-pro" />
                        </Form.Item>
                        <Form.Item name="temperature" label="Temperature">
                          <Slider min={0} max={2} step={0.1} />
                        </Form.Item>
                        <Form.Item
                          name="max_tokens"
                          label="最大生成长度"
                          extra="推理模型的思考过程也占这个额度，建议不低于 8192"
                        >
                          <InputNumber min={256} max={32768} step={256} style={{ width: '100%' }} />
                        </Form.Item>
                        <Form.Item
                          name="stream"
                          label="流式输出"
                          valuePropName="checked"
                          extra={
                            multiStyle
                              ? '多风格并发生成时自动改用非流式（上限 10 路）'
                              : '单风格时可边生成边看输出'
                          }
                        >
                          <Switch size="small" disabled={multiStyle} />
                        </Form.Item>
                      </>
                    ),
                  },
                ]}
              />

              <Space style={{ marginTop: 12 }}>
                {draft.generating ? (
                  <Button danger onClick={handleStop}>
                    停止生成
                  </Button>
                ) : (
                  <Button
                    type="primary"
                    icon={<ThunderboltOutlined />}
                    onClick={handleGenerate}
                  >
                    {multiStyle
                      ? `并发生成（${styleCount} 种风格，上限 ${GENERATE_CONCURRENCY}）`
                      : '生成 Word 文稿'}
                  </Button>
                )}
                <Button
                  icon={<ClearOutlined />}
                  onClick={handleClear}
                  disabled={!draft.content && !draft.reasoning && !draft.variants.length}
                >
                  清空
                </Button>
              </Space>
            </Form>
          </Card>
        </Splitter.Panel>

        <Splitter.Panel defaultSize="68%" min={420} collapsible>
          <Card
            size="small"
            style={{ height: '100%', marginLeft: 8 }}
            title={
              <Space>
                <span>文章内容</span>
                {draft.generating && <Tag color="processing">生成中…</Tag>}
                {draft.variants.length > 1 && (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {draft.variants.filter((v) => v.status === 'done').length}/
                    {draft.variants.length} 篇完成
                  </Typography.Text>
                )}
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {draft.content.length} 字符
                </Typography.Text>
              </Space>
            }
            extra={
              <Space>
                <Button
                  icon={<DownloadOutlined />}
                  disabled={!draft.content.trim() || draft.generating}
                  onClick={async () => {
                    try {
                      const title =
                        form.getFieldValue('topic') ||
                        getWriterDraft().variants.find(
                          (v) => v.id === getWriterDraft().activeVariantId,
                        )?.style ||
                        'article';
                      await articleApi.renderDocx({
                        content: getWriterDraft().content,
                        title,
                      });
                      message.success('已开始下载 Word');
                    } catch {
                      message.error('导出 Word 失败');
                    }
                  }}
                >
                  下载 Word
                </Button>
                <Button
                  icon={<SaveOutlined />}
                  onClick={() => handleSaveSelected(false)}
                  disabled={!canSave || draft.generating}
                >
                  {selectedCount > 1
                    ? `保存所选（${selectedCount}）`
                    : '保存到文章库'}
                </Button>
                <Button
                  type="primary"
                  icon={<SendOutlined />}
                  onClick={() => handleSaveSelected(true)}
                  disabled={!canSave || draft.generating || selectedCount > 1}
                >
                  保存并去发送
                </Button>
              </Space>
            }
          >
            {!draft.content && !draft.generating && !draft.variants.length && (
              <Alert
                type="info"
                showIcon
                style={{ marginBottom: 12 }}
                message="左侧填写主题并选择风格；多风格将并发生成（最多 10 路）。生成结果可在下方像 Word 一样直接编辑格式，再下载 .docx 或入库。"
              />
            )}

            {draft.variants.length > 0 && (
              <List
                size="small"
                bordered
                style={{ marginBottom: 12 }}
                dataSource={draft.variants}
                renderItem={(item) => (
                  <List.Item
                    style={{
                      cursor: 'pointer',
                      background:
                        item.id === draft.activeVariantId ? 'rgba(22,119,255,0.06)' : undefined,
                    }}
                    onClick={() => setActiveVariant(item.id)}
                    actions={[
                      <Checkbox
                        key="sel"
                        checked={item.selected}
                        disabled={item.status !== 'done' || !item.content.trim()}
                        onClick={(e) => e.stopPropagation()}
                        onChange={(e) => toggleVariantSelected(item.id, e.target.checked)}
                      >
                        保存
                      </Checkbox>,
                    ]}
                  >
                    <Space>
                      {variantStatusTag(item)}
                      <span
                        style={{
                          maxWidth: 360,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                          display: 'inline-block',
                          verticalAlign: 'bottom',
                        }}
                        title={item.style}
                      >
                        {item.style}
                      </span>
                      {item.error && (
                        <Typography.Text type="danger" style={{ fontSize: 12 }}>
                          {item.error}
                        </Typography.Text>
                      )}
                    </Space>
                  </List.Item>
                )}
              />
            )}

            {draft.reasoning && (
              <Collapse
                size="small"
                style={{ marginBottom: 12 }}
                defaultActiveKey={draft.generating && !draft.content ? ['reasoning'] : []}
                items={[
                  {
                    key: 'reasoning',
                    label: (
                      <Space size={6}>
                        <span>模型思考过程</span>
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          {draft.generating && !draft.content
                            ? '思考中，正文稍后开始输出…'
                            : `${draft.reasoning.length} 字符`}
                        </Typography.Text>
                      </Space>
                    ),
                    children: (
                      <div className="answer-text" style={{ maxHeight: 220 }}>
                        {draft.reasoning}
                      </div>
                    ),
                  },
                ]}
              />
            )}

            {((draft.content || '').trim() ||
              draft.variants.some((v) => v.status === 'done')) &&
              !draft.generating && (
                <Card
                  size="small"
                  type="inner"
                  style={{ marginBottom: 12 }}
                  title={
                    <Space>
                      <PictureOutlined />
                      <span>正文配图</span>
                      <Typography.Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}>
                        生成完成后操作；可指定图片范围并反复重新随机
                      </Typography.Text>
                    </Space>
                  }
                >
                  {!illustrationLibrary.length ? (
                    <Alert
                      type="warning"
                      showIcon
                      message="配图库为空"
                      description="请先到「配置中心 → 图片库 → 配图库」上传图片"
                    />
                  ) : (
                    <Space direction="vertical" size={12} style={{ width: '100%' }}>
                      <Space wrap align="center">
                        <Typography.Text>配图数量</Typography.Text>
                        <InputNumber
                          min={1}
                          max={Math.min(20, illustrationAssetIds.length || 1)}
                          value={illustrationCount}
                          onChange={(v) => setIllustrationCount(Number(v) || 1)}
                        />
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          从下方勾选范围内随机抽取，插入段落后（不在文首/文末，图片不连续）
                        </Typography.Text>
                      </Space>

                      <div>
                        <Space style={{ marginBottom: 8 }}>
                          <Typography.Text>可用图片范围</Typography.Text>
                          <Button
                            type="link"
                            size="small"
                            style={{ padding: 0 }}
                            onClick={() =>
                              setIllustrationAssetIds(illustrationLibrary.map((i) => i.id))
                            }
                          >
                            全选
                          </Button>
                          <Button
                            type="link"
                            size="small"
                            style={{ padding: 0 }}
                            onClick={() => setIllustrationAssetIds([])}
                          >
                            清空
                          </Button>
                          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                            已选 {illustrationAssetIds.length} / {illustrationLibrary.length}
                          </Typography.Text>
                        </Space>
                        <div
                          style={{
                            display: 'grid',
                            gridTemplateColumns: 'repeat(auto-fill, minmax(88px, 1fr))',
                            gap: 8,
                            maxHeight: 200,
                            overflow: 'auto',
                            padding: 4,
                            border: '1px solid #f0f0f0',
                            borderRadius: 8,
                          }}
                        >
                          {illustrationLibrary.map((item) => {
                            const checked = illustrationAssetIds.includes(item.id);
                            return (
                              <div
                                key={item.id}
                                role="button"
                                tabIndex={0}
                                onClick={() =>
                                  setIllustrationAssetIds((prev) =>
                                    checked
                                      ? prev.filter((id) => id !== item.id)
                                      : [...prev, item.id],
                                  )
                                }
                                onKeyDown={(e) => {
                                  if (e.key === 'Enter' || e.key === ' ') {
                                    e.preventDefault();
                                    setIllustrationAssetIds((prev) =>
                                      checked
                                        ? prev.filter((id) => id !== item.id)
                                        : [...prev, item.id],
                                    );
                                  }
                                }}
                                style={{
                                  border: checked ? '2px solid #1677ff' : '1px solid #f0f0f0',
                                  borderRadius: 6,
                                  padding: 4,
                                  background: checked ? 'rgba(22,119,255,0.06)' : '#fff',
                                  cursor: 'pointer',
                                  textAlign: 'left',
                                }}
                              >
                                <img
                                  src={item.url}
                                  alt={item.name || item.filename}
                                  style={{
                                    width: '100%',
                                    height: 64,
                                    objectFit: 'cover',
                                    borderRadius: 4,
                                    display: 'block',
                                  }}
                                />
                                <div
                                  style={{
                                    fontSize: 11,
                                    marginTop: 2,
                                    overflow: 'hidden',
                                    textOverflow: 'ellipsis',
                                    whiteSpace: 'nowrap',
                                  }}
                                >
                                  {item.name || item.filename || `#${item.id}`}
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>

                      <Space wrap>
                        <Button
                          type="primary"
                          icon={<ReloadOutlined />}
                          loading={illustrating}
                          onClick={handleIllustrate}
                        >
                          随机配图 / 重新随机
                        </Button>
                        {draft.variants.filter((v) => v.status === 'done').length > 1 && (
                          <Checkbox
                            checked={applyToAllVariants}
                            onChange={(e) => setApplyToAllVariants(e.target.checked)}
                          >
                            应用到全部已完成变体
                          </Checkbox>
                        )}
                      </Space>
                    </Space>
                  )}
                </Card>
              )}

            <DocumentEditor
              value={draft.content}
              onChange={(value) => syncActiveContent(value)}
              height={620}
            />
          </Card>
        </Splitter.Panel>
      </Splitter>
    </>
  );
}
