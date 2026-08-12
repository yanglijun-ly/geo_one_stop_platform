import { useEffect, useState } from 'react';
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  Form,
  Input,
  InputNumber,
  Modal,
  Row,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from 'antd';
import {
  LoginOutlined,
  LogoutOutlined,
  ReloadOutlined,
  SaveOutlined,
  SettingOutlined,
  SyncOutlined,
} from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import dayjs from 'dayjs';

import { geoApi, settingApi } from '@/api';
import type { GeoChannelInfo, GeoRuntimeConfig } from '@/types';

// 与 backend/app/services/geo/channels.yaml 的字段一一对应
const OVERRIDE_FIELDS: { key: string; label: string; help?: string }[] = [
  { key: 'entry_url', label: '入口地址' },
  { key: 'logged_in_marker', label: '已登录标志选择器' },
  { key: 'login_marker', label: '未登录标志选择器', help: '游客态登录按钮等，出现则视为未登录' },
  { key: 'input', label: '输入框选择器' },
  { key: 'send_button', label: '发送按钮选择器', help: '留空则用回车发送' },
  { key: 'answer_blocks', label: '回答区域选择器', help: '取最后一个匹配元素作为回答' },
  { key: 'generating_marker', label: '生成中标志选择器', help: '通常是"停止生成"按钮' },
  { key: 'web_search_toggle', label: '联网开关选择器' },
  { key: 'citation_links', label: '引用链接选择器' },
  { key: 'new_chat', label: '新建对话选择器' },
];

type PendingAction = { type: 'login' | 'check'; channel: string } | null;

export default function GeoChannelSettings() {
  const queryClient = useQueryClient();
  const { message } = App.useApp();
  const [runtimeForm] = Form.useForm<GeoRuntimeConfig>();
  const [overrideForm] = Form.useForm();
  const [editing, setEditing] = useState<GeoChannelInfo | null>(null);
  const [pendingAction, setPendingAction] = useState<PendingAction>(null);

  const { data: channels = [], isLoading } = useQuery({
    queryKey: ['geo-channels'],
    queryFn: geoApi.channels,
  });
  const { data: settings } = useQuery({ queryKey: ['settings'], queryFn: settingApi.get });

  useEffect(() => {
    if (settings?.geo_runtime) {
      const rt = settings.geo_runtime;
      runtimeForm.setFieldsValue({
        ...rt,
        enable_web_search: rt.enable_web_search ?? true,
        screenshot_on_error: rt.screenshot_on_error ?? true,
        concurrency: rt.concurrency ?? 2,
        answer_timeout: rt.answer_timeout ?? 180,
        idle_settle_ms: rt.idle_settle_ms ?? 2500,
        slow_mo_ms: rt.slow_mo_ms ?? 0,
        llm_profile_id: rt.llm_profile_id ?? null,
        // 缺省按无头；已保存的 false 仍保留
        headless: rt.headless ?? true,
      });
    }
  }, [settings, runtimeForm]);

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['geo-channels'] });

  const loginMutation = useMutation({
    mutationFn: geoApi.login,
    onMutate: (channel) => setPendingAction({ type: 'login', channel }),
    onSuccess: (result) => {
      if (result.ok) message.success(result.message);
      else message.warning(result.message);
    },
    onSettled: () => {
      setPendingAction(null);
      invalidate();
    },
  });

  const checkMutation = useMutation({
    mutationFn: geoApi.check,
    onMutate: (channel) => setPendingAction({ type: 'check', channel }),
    onSuccess: (result) => {
      if (result.ok) message.success(result.message);
      else message.warning(result.message);
    },
    onSettled: () => {
      setPendingAction(null);
      invalidate();
    },
  });

  const logoutMutation = useMutation({
    mutationFn: geoApi.logout,
    onSuccess: () => {
      message.success('已清除登录态');
      invalidate();
    },
  });

  const toggleMutation = useMutation({
    mutationFn: ({ channel, enabled }: { channel: string; enabled: boolean }) =>
      geoApi.updateChannel(channel, { enabled }),
    onSuccess: invalidate,
  });

  const overrideMutation = useMutation({
    mutationFn: async () => {
      const values = await overrideForm.validateFields();
      const overrides = Object.fromEntries(
        Object.entries(values as Record<string, string>).filter(
          ([, value]) => String(value ?? '').trim() !== '',
        ),
      );
      return geoApi.updateChannel(editing!.channel, { overrides });
    },
    onSuccess: () => {
      message.success('已保存，下次抓取生效');
      setEditing(null);
      invalidate();
    },
  });

  const runtimeMutation = useMutation({
    mutationFn: async () => settingApi.saveGeoRuntime(await runtimeForm.validateFields()),
    onSuccess: () => {
      message.success('已保存');
      queryClient.invalidateQueries({ queryKey: ['settings'] });
    },
  });

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <Card
        size="small"
        title="观测通道"
        extra={
          <Button
            size="small"
            icon={<ReloadOutlined />}
            onClick={async () => {
              await geoApi.reload();
              message.success('已重新加载 channels.yaml');
              invalidate();
            }}
          >
            重载选择器配置
          </Button>
        }
      >
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message="观测通过浏览器自动化抓取各 AI 的网页版，需要先登录"
          description="点「登录」会弹出真实浏览器，扫码或输入账号完成登录后窗口自动关闭，登录态保存在本地 backend/data/browser_profiles 下，之后可无头运行。各家网页改版会导致选择器失效，此时改 channels.yaml 或点「选择器」按通道覆盖即可，不用改代码。"
        />

        <Table<GeoChannelInfo>
          rowKey="channel"
          size="small"
          loading={isLoading}
          dataSource={channels}
          pagination={false}
          columns={[
            {
              title: '平台',
              dataIndex: 'name',
              render: (name: string, record) => (
                <Space direction="vertical" size={0}>
                  <strong>{name}</strong>
                  <Typography.Link
                    href={record.entry_url}
                    target="_blank"
                    style={{ fontSize: 12 }}
                    ellipsis
                  >
                    {record.entry_url}
                  </Typography.Link>
                </Space>
              ),
            },
            {
              title: '登录状态',
              dataIndex: 'logged_in',
              width: 120,
              render: (loggedIn: boolean, record) =>
                !record.requires_login ? (
                  <Tag>无需登录</Tag>
                ) : loggedIn ? (
                  <Tag color="success">已登录</Tag>
                ) : (
                  <Tag color="default">未登录</Tag>
                ),
            },
            {
              title: '最近检查',
              dataIndex: 'last_checked_at',
              width: 140,
              render: (value: string | null, record) => (
                <Space direction="vertical" size={0}>
                  <span>{value ? dayjs(value).format('MM-DD HH:mm') : '-'}</span>
                  {record.last_error && (
                    <Typography.Text
                      type="danger"
                      style={{ fontSize: 11, maxWidth: 130 }}
                      ellipsis={{ tooltip: record.last_error }}
                    >
                      {record.last_error}
                    </Typography.Text>
                  )}
                </Space>
              ),
            },
            {
              title: '启用',
              dataIndex: 'enabled',
              width: 70,
              render: (enabled: boolean, record) => (
                <Switch
                  size="small"
                  checked={enabled}
                  onChange={(value) =>
                    toggleMutation.mutate({ channel: record.channel, enabled: value })
                  }
                />
              ),
            },
            {
              title: '操作',
              width: 280,
              render: (_, record) => (
                <Space size={4}>
                  <Button
                    size="small"
                    type="primary"
                    icon={<LoginOutlined />}
                    loading={
                      pendingAction?.type === 'login' &&
                      pendingAction.channel === record.channel
                    }
                    disabled={Boolean(pendingAction)}
                    onClick={() => {
                      message.info('正在打开浏览器，请在弹出的窗口中完成登录');
                      loginMutation.mutate(record.channel);
                    }}
                  >
                    登录
                  </Button>
                  <Button
                    size="small"
                    icon={<SyncOutlined />}
                    loading={
                      pendingAction?.type === 'check' &&
                      pendingAction.channel === record.channel
                    }
                    disabled={Boolean(pendingAction)}
                    onClick={() => checkMutation.mutate(record.channel)}
                  >
                    检查
                  </Button>
                  <Button
                    size="small"
                    icon={<SettingOutlined />}
                    disabled={Boolean(pendingAction)}
                    onClick={() => {
                      setEditing(record);
                      overrideForm.setFieldsValue(record.overrides ?? {});
                    }}
                  >
                    选择器
                  </Button>
                  <Button
                    size="small"
                    danger
                    icon={<LogoutOutlined />}
                    onClick={() => logoutMutation.mutate(record.channel)}
                  />
                </Space>
              ),
            },
          ]}
        />
      </Card>

      <Card size="small" title="抓取运行参数">
        <Form form={runtimeForm} layout="vertical" style={{ maxWidth: 720 }}>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item
                name="headless"
                label="无头模式"
                valuePropName="checked"
                tooltip="默认开启。关闭后能看到浏览器操作过程，便于调试选择器；登录扫码仍会弹出有头窗口"
              >
                <Switch />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item
                name="enable_web_search"
                label="尽量开启联网检索"
                valuePropName="checked"
              >
                <Switch />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="screenshot_on_error" label="失败时截图" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
          </Row>

          <Row gutter={16}>
            <Col span={6}>
              <Form.Item
                name="concurrency"
                label="并发通道数"
                tooltip="同一平台的多个问题必须串行，这里控制的是不同平台之间的并行度"
              >
                <InputNumber min={1} max={8} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={6}>
              <Form.Item name="answer_timeout" label="等待回答超时（秒）">
                <InputNumber min={30} max={900} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={6}>
              <Form.Item
                name="idle_settle_ms"
                label="判定生成结束的静默时长（ms）"
                tooltip="回答文本连续这么久没有变化，就认为生成完成"
              >
                <InputNumber min={500} max={15000} step={500} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={6}>
              <Form.Item name="slow_mo_ms" label="操作放慢（ms）">
                <InputNumber min={0} max={2000} step={50} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>

          <Row gutter={16}>
            <Col span={12}>
              <Form.Item
                name="llm_profile_id"
                label="GEO 分析模型"
                tooltip="用于从回答中抽取品牌评价、以及生成观测结论。不选则用系统默认模型（默认 deepseek-v4-pro @ 百炼）"
              >
                <Select
                  allowClear
                  placeholder="使用系统默认模型"
                  options={(settings?.llm_profiles ?? [])
                    .filter((p) => p.enabled)
                    .map((p) => ({
                      value: p.id,
                      label: `${p.name}（${p.model}）${
                        p.id === settings?.default_profile_id ? ' · 默认' : ''
                      }`,
                    }))}
                />
              </Form.Item>
            </Col>
          </Row>

          <Button
            type="primary"
            icon={<SaveOutlined />}
            loading={runtimeMutation.isPending}
            onClick={() => runtimeMutation.mutate()}
          >
            保存
          </Button>
        </Form>
      </Card>

      <Modal
        title={`选择器覆盖 - ${editing?.name ?? ''}`}
        open={Boolean(editing)}
        width={720}
        onCancel={() => setEditing(null)}
        onOk={() => overrideMutation.mutate()}
        confirmLoading={overrideMutation.isPending}
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="留空的字段沿用 channels.yaml 里的默认值"
          description="支持标准 CSS 选择器，也支持 Playwright 的 text=xxx 写法。浏览器 F12 选中元素复制 selector 即可。"
        />
        <Form form={overrideForm} layout="vertical" size="small">
          {OVERRIDE_FIELDS.map((field) => (
            <Form.Item key={field.key} name={field.key} label={field.label} extra={field.help}>
              <Input placeholder="留空表示不覆盖" />
            </Form.Item>
          ))}
        </Form>
      </Modal>
    </Space>
  );
}
