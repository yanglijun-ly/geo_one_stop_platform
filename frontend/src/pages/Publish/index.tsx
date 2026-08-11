import { useEffect, useMemo, useState } from 'react';
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Col,
  Empty,
  Form,
  Modal,
  Row,
  Select,
  Space,
  Tag,
  Tooltip,
  Typography,
} from 'antd';
import { EyeOutlined, SaveOutlined, SendOutlined, ThunderboltOutlined } from '@ant-design/icons';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useNavigate, useSearchParams } from 'react-router-dom';

import { articleApi, publishApi } from '@/api';
import DynamicField from '@/components/DynamicField';
import PageHeader from '@/components/PageHeader';
import type { CredentialField, PlatformInfo, PublishPreview } from '@/types';
import {
  formatPresetTime,
  loadPublishPreset,
  savePublishPreset,
  type PublishPreset,
} from '@/utils/publishPreset';

const AUTH_MODE_LABEL: Record<string, { color: string; text: string }> = {
  api: { color: 'blue', text: '开放平台 API' },
  browser: { color: 'purple', text: '浏览器自动化' },
  mock: { color: 'default', text: '模拟' },
};

/** 按后端 option_fields 描述动态渲染发布选项；封面/定时等随开关显隐。 */
function OptionFields({ fields, prefix }: { fields: CredentialField[]; prefix: string[] }) {
  const watched = Form.useWatch(prefix) as Record<string, unknown> | undefined;
  const hasCustomCoverSwitch = fields.some((f) => f.key === 'custom_cover');
  const hasUseCoverSwitch = fields.some((f) => f.key === 'use_cover');

  const visibleFields = fields.filter((field) => {
    // 有「自定义封面」开关时才跟随开关；否则（如知乎）封面本身即为可选字段，始终展示
    if (field.key === 'cover_image') {
      if (hasCustomCoverSwitch) return Boolean(watched?.custom_cover);
      if (hasUseCoverSwitch) return watched?.use_cover !== false;
      const layout = String(watched?.cover_layout ?? '');
      // 网易：自动封面不需要上传；单图/三图/大图才显示
      if (layout === 'auto' || layout === 'none' || layout === 'default') return false;
      if (layout === 'single' || layout === 'three' || layout === 'large') return true;
      return true;
    }
    if (field.key === 'schedule_at') return Boolean(watched?.schedule_enabled);
    return true;
  });

  return (
    <div className="publish-option-fields">
      <Typography.Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 8 }}>
        本次发布选项（可直接开关 / 下拉选择）
      </Typography.Text>
      {visibleFields.map((field) => (
        <Form.Item
          key={field.key}
          name={[...prefix, field.key]}
          label={field.label}
          tooltip={field.help_text || undefined}
          initialValue={field.default ?? (field.type === 'switch' ? false : undefined)}
          rules={field.required ? [{ required: true, message: `请填写${field.label}` }] : []}
          style={{ marginBottom: 10 }}
        >
          <DynamicField field={field} />
        </Form.Item>
      ))}
    </div>
  );
}

export default function PublishPage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const { message } = App.useApp();
  const [form] = Form.useForm();

  const [articleId, setArticleId] = useState<number | undefined>(
    searchParams.get('articleId') ? Number(searchParams.get('articleId')) : undefined,
  );
  const [selected, setSelected] = useState<string[]>([]);
  const [preview, setPreview] = useState<PublishPreview | null>(null);
  const [savedPreset, setSavedPreset] = useState<PublishPreset | null>(() => loadPublishPreset());

  const { data: articleList } = useQuery({
    queryKey: ['articles', 'picker'],
    queryFn: () => articleApi.list({ page: 1, page_size: 100 }),
  });
  const { data: platforms = [] } = useQuery({
    queryKey: ['platforms'],
    queryFn: publishApi.platforms,
  });
  const { data: accounts = [] } = useQuery({
    queryKey: ['publish-accounts'],
    queryFn: () => publishApi.accounts(),
  });
  const { data: article } = useQuery({
    queryKey: ['article', articleId],
    queryFn: () => articleApi.get(articleId!),
    enabled: Boolean(articleId),
  });

  const accountsByPlatform = useMemo(() => {
    const map: Record<string, typeof accounts> = {};
    accounts.forEach((account) => {
      (map[account.platform] ??= []).push(account);
    });
    return map;
  }, [accounts]);

  // 已配好账号的平台默认勾上，减少重复操作
  useEffect(() => {
    if (!platforms.length || selected.length) return;
    const withAccount = platforms
      .filter((p) => (accountsByPlatform[p.platform]?.length ?? 0) > 0)
      .map((p) => p.platform);
    if (withAccount.length) setSelected(withAccount);
  }, [platforms, accountsByPlatform, selected.length]);

  // 勾选平台时补齐默认选项，避免 Switch 初始值为 undefined 点不动的错觉
  useEffect(() => {
    if (!platforms.length || !selected.length) return;
    const targets = { ...(form.getFieldValue('targets') || {}) };
    let changed = false;
    for (const code of selected) {
      const platform = platforms.find((p) => p.platform === code);
      if (!platform) continue;
      const current = { ...(targets[code] || {}) };
      for (const field of platform.option_fields) {
        if (current[field.key] !== undefined) continue;
        if (field.default !== undefined && field.default !== null) {
          current[field.key] = field.default;
          changed = true;
        } else if (field.type === 'switch') {
          current[field.key] = false;
          changed = true;
        } else if (field.type === 'checkboxes') {
          current[field.key] = [];
          changed = true;
        }
      }
      targets[code] = current;
    }
    if (changed) form.setFieldsValue({ targets });
  }, [selected, platforms, form]);

  const previewMutation = useMutation({
    mutationFn: (platform: string) =>
      publishApi.preview(
        articleId!,
        platform,
        form.getFieldValue(['targets', platform]) ?? {},
      ),
    onSuccess: setPreview,
  });

  const dispatchMutation = useMutation({
    mutationFn: async () => {
      const values = form.getFieldsValue(true);
      return publishApi.dispatch({
        article_id: articleId!,
        targets: selected.map((platform) => ({
          platform,
          account_id: values.accounts?.[platform] ?? null,
          payload: values.targets?.[platform] ?? {},
        })),
      });
    },
    onSuccess: (tasks) => {
      message.success(`已投递 ${tasks.length} 个平台，去发布记录查看进度`);
      navigate('/publish/tasks');
    },
  });

  const handleSavePreset = () => {
    const values = form.getFieldsValue(true);
    const preset = savePublishPreset({
      selected,
      accounts: values.accounts ?? {},
      targets: values.targets ?? {},
    });
    setSavedPreset(preset);
    message.success('已保存本次发文配置，下次可一键应用');
  };

  const handleApplyPreset = () => {
    const preset = loadPublishPreset();
    if (!preset) {
      message.warning('还没有保存的配置，请先点击「保存配置」');
      return;
    }

    const validPlatforms = new Set(platforms.map((p) => p.platform));
    const nextSelected = preset.selected.filter((code) => validPlatforms.has(code));
    const accounts: Record<string, number | null | undefined> = {};
    const targets: Record<string, Record<string, unknown>> = {};

    for (const code of nextSelected) {
      if (preset.accounts[code] !== undefined) {
        accounts[code] = preset.accounts[code];
      }
      if (preset.targets[code]) {
        targets[code] = { ...preset.targets[code] };
      }
    }

    setSelected(nextSelected);
    form.setFieldsValue({ accounts, targets });
    setSavedPreset(preset);
    message.success(
      nextSelected.length
        ? `已应用保存的配置（${nextSelected.length} 个平台）`
        : '保存的配置中没有可用平台，请重新保存',
    );
  };

  const renderPlatformCard = (platform: PlatformInfo) => {
    const platformAccounts = accountsByPlatform[platform.platform] ?? [];
    const checked = selected.includes(platform.platform);
    const authMeta = AUTH_MODE_LABEL[platform.auth_mode] ?? AUTH_MODE_LABEL.mock;
    const wide = platform.option_fields.length >= 5;

    return (
      <Col xs={24} md={wide ? 12 : 12} lg={wide ? 12 : 8} key={platform.platform}>
        <Card
          size="small"
          className="publish-platform-card"
          style={{ height: '100%', borderColor: checked ? '#4f46e5' : undefined }}
          styles={{ body: { overflow: 'visible' } }}
          title={
            <Checkbox
              checked={checked}
              onChange={(e) =>
                setSelected((prev) =>
                  e.target.checked
                    ? [...prev, platform.platform]
                    : prev.filter((p) => p !== platform.platform),
                )
              }
            >
              <Space size={4}>
                <strong>{platform.name}</strong>
                <Tag color={authMeta.color}>{authMeta.text}</Tag>
                {!platform.implemented && <Tag color="orange">占位</Tag>}
              </Space>
            </Checkbox>
          }
          extra={
            <Tooltip title="预览适配后的内容">
              <Button
                size="small"
                type="text"
                icon={<EyeOutlined />}
                disabled={!articleId}
                onClick={() => previewMutation.mutate(platform.platform)}
              />
            </Tooltip>
          }
        >
          <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
            {platform.notes}
          </Typography.Paragraph>

          <Form.Item
            name={['accounts', platform.platform]}
            label="发布账号"
            style={{ marginBottom: 8 }}
          >
            <Select
              size="small"
              allowClear
              placeholder={
                platformAccounts.length ? '选择账号' : '未配置账号，去配置中心添加'
              }
              disabled={!platformAccounts.length}
              getPopupContainer={() => document.body}
              options={platformAccounts.map((a) => ({
                label: a.enabled ? a.name : `${a.name}（已停用）`,
                value: a.id,
                disabled: !a.enabled,
              }))}
            />
          </Form.Item>

          {checked && platform.option_fields.length > 0 ? (
            <OptionFields
              fields={platform.option_fields}
              prefix={['targets', platform.platform]}
            />
          ) : (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              勾选上方平台后，可配置封面、可见范围等本次发布选项
            </Typography.Text>
          )}
        </Card>
      </Col>
    );
  };

  return (
    <>
      <PageHeader
        title="自动发文"
        description="选择一篇文章，勾选目标平台后一次性投递"
        extra={
          <Button onClick={() => navigate('/publish/tasks')}>查看发布记录</Button>
        }
      />

      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="已接入：网易号、今日头条、搜狐号、TapTap、百家号、B站专栏、知乎、一点号；默认直接发布"
        description="自定义封面、可见范围、定时发布等选项在本页勾选平台后配置（不在配置中心账号里）。真实投递前请到「配置中心 → 发布平台账号」完成登录。"
      />

      <Card size="small" style={{ marginBottom: 16 }}>
        <Space align="start" size={16} style={{ width: '100%' }}>
          <div style={{ minWidth: 420 }}>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              待发布文章
            </Typography.Text>
            <Select
              style={{ width: '100%', marginTop: 4 }}
              showSearch
              optionFilterProp="label"
              placeholder="选择文章"
              value={articleId}
              onChange={setArticleId}
              getPopupContainer={() => document.body}
              options={(articleList?.items ?? []).map((a) => ({
                label: a.title || `未命名 #${a.id}`,
                value: a.id,
              }))}
            />
          </div>
          {article && (
            <div>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {article.word_count} 字 · {article.tags.join('、') || '无标签'}
              </Typography.Text>
              <div>
                <Typography.Text>{article.summary}</Typography.Text>
              </div>
            </div>
          )}
        </Space>
      </Card>

      <Form form={form} layout="vertical" size="small">
        {platforms.length ? (
          <Row gutter={[12, 12]}>{platforms.map(renderPlatformCard)}</Row>
        ) : (
          <Empty description="未获取到平台列表" />
        )}
      </Form>

      <Card size="small" style={{ marginTop: 16 }}>
        <Space wrap align="center">
          <Button
            type="primary"
            size="middle"
            icon={<SendOutlined />}
            disabled={!articleId || !selected.length}
            loading={dispatchMutation.isPending}
            onClick={() => dispatchMutation.mutate()}
          >
            去发送（{selected.length} 个平台）
          </Button>
          <Button icon={<SaveOutlined />} onClick={handleSavePreset}>
            保存配置
          </Button>
          <Button
            icon={<ThunderboltOutlined />}
            disabled={!savedPreset}
            onClick={handleApplyPreset}
          >
            一键配置
          </Button>
          <Typography.Text type="secondary">
            投递后会立即返回，发布过程在后台执行
            {savedPreset?.savedAt
              ? ` · 已保存配置：${formatPresetTime(savedPreset.savedAt)}`
              : ''}
          </Typography.Text>
        </Space>
      </Card>

      <Modal
        title={`内容预览 - ${preview?.platform ?? ''}`}
        open={Boolean(preview)}
        onCancel={() => setPreview(null)}
        footer={null}
        width={760}
      >
        {preview && (
          <Space direction="vertical" style={{ width: '100%' }}>
            {preview.warnings.map((warning) => (
              <Alert key={warning} type="warning" showIcon message={warning} />
            ))}
            <Typography.Title level={5} style={{ marginBottom: 0 }}>
              {preview.title}
            </Typography.Title>
            <div className="answer-text">{preview.content}</div>
          </Space>
        )}
      </Modal>
    </>
  );
}
