import { useState } from 'react';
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
  Slider,
  Space,
  Switch,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd';
import {
  ApiOutlined,
  CheckOutlined,
  DeleteOutlined,
  EditOutlined,
  EyeOutlined,
  PlusOutlined,
} from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import dayjs from 'dayjs';

import { llmProfileApi } from '@/api';
import type { LLMProfile } from '@/types';

// 都兼容 OpenAI 的 /chat/completions 协议，选一个填好 base_url 即可
const PRESETS = [
  {
    provider: 'dashscope',
    label: '阿里云百炼',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model: 'deepseek-v4-pro',
  },
  {
    provider: 'deepseek',
    label: 'DeepSeek 官方',
    base_url: 'https://api.deepseek.com/v1',
    model: 'deepseek-chat',
  },
  {
    provider: 'moonshot',
    label: '月之暗面 Kimi',
    base_url: 'https://api.moonshot.cn/v1',
    model: 'moonshot-v1-8k',
  },
  {
    provider: 'zhipu',
    label: '智谱 GLM',
    base_url: 'https://open.bigmodel.cn/api/paas/v4',
    model: 'glm-4-plus',
  },
  {
    provider: 'siliconflow',
    label: '硅基流动',
    base_url: 'https://api.siliconflow.cn/v1',
    model: 'Qwen/Qwen2.5-72B-Instruct',
  },
  {
    provider: 'volcengine',
    label: '火山方舟（豆包）',
    base_url: 'https://ark.cn-beijing.volces.com/api/v3',
    model: '',
  },
  {
    provider: 'ollama',
    label: '本地 Ollama',
    base_url: 'http://127.0.0.1:11434/v1',
    model: 'qwen2.5',
  },
  { provider: 'custom', label: '自定义', base_url: '', model: '' },
];

const EMPTY_PROFILE = {
  name: '',
  provider: 'custom',
  base_url: '',
  api_key: '',
  model: '',
  timeout: 180,
  max_retries: 2,
  temperature: 0.7,
  max_tokens: 8192,
  enabled: true,
  is_default: false,
  remark: '',
};

export default function LLMSettings() {
  const queryClient = useQueryClient();
  const { message, modal } = App.useApp();
  const [form] = Form.useForm();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<LLMProfile | null>(null);

  const { data: profiles = [], isLoading } = useQuery({
    queryKey: ['llm-profiles'],
    queryFn: llmProfileApi.list,
  });

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['llm-profiles'] });
    queryClient.invalidateQueries({ queryKey: ['settings'] });
  };

  const saveMutation = useMutation({
    mutationFn: async () => {
      const values = await form.validateFields();
      return editing
        ? llmProfileApi.update(editing.id, values)
        : llmProfileApi.create(values);
    },
    onSuccess: () => {
      message.success('已保存');
      setOpen(false);
      invalidate();
    },
  });

  const testMutation = useMutation({
    mutationFn: (profileId: number) => llmProfileApi.test({ profile_id: profileId }),
    onSuccess: (result) => {
      if (result.ok) {
        message.success(`连接成功，耗时 ${result.latency_ms}ms，模型回复：${result.reply}`);
      } else {
        message.error(`连接失败：${result.message}`);
      }
      invalidate();
    },
  });

  // 弹窗里测的是当前表单值，可以在保存前先验证一遍
  const testDraftMutation = useMutation({
    mutationFn: () => {
      const values = form.getFieldsValue();
      return llmProfileApi.test({
        profile_id: editing?.id ?? null,
        base_url: values.base_url,
        api_key: values.api_key,
        model: values.model,
      });
    },
    onSuccess: (result) => {
      if (result.ok) message.success(`连接成功，模型回复：${result.reply}`);
      else message.error(`连接失败：${result.message}`);
    },
  });

  const setDefaultMutation = useMutation({
    mutationFn: llmProfileApi.setDefault,
    onSuccess: () => {
      message.success('已设为默认');
      invalidate();
    },
  });

  const removeMutation = useMutation({
    mutationFn: llmProfileApi.remove,
    onSuccess: () => {
      message.success('已删除');
      invalidate();
    },
  });

  const openEditor = (profile: LLMProfile | null) => {
    setEditing(profile);
    form.setFieldsValue(profile ?? EMPTY_PROFILE);
    setOpen(true);
  };

  return (
    <Card
      size="small"
      extra={
        <Button type="primary" size="small" icon={<PlusOutlined />} onClick={() => openEditor(null)}>
          新增模型配置
        </Button>
      }
    >
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="统一走 OpenAI 兼容协议，可以配多套模型"
        description="阿里云百炼、DeepSeek、Kimi、智谱、火山方舟、硅基流动以及本地 Ollama / vLLM 都支持这套协议。标为「默认」的那套用于所有未显式指定模型的场景（GEO 结果分析、AI 改写）；在「AI 生文」页面可以为单次生成临时选择其他配置。"
      />

      <Table<LLMProfile>
        rowKey="id"
        size="small"
        loading={isLoading}
        dataSource={profiles}
        pagination={false}
        columns={[
          {
            title: '名称',
            dataIndex: 'name',
            render: (name: string, record) => (
              <Space size={4}>
                <strong>{name}</strong>
                {record.is_default && <Tag color="blue">默认</Tag>}
                {!record.enabled && <Tag>停用</Tag>}
              </Space>
            ),
          },
          {
            title: '模型',
            dataIndex: 'model',
            width: 180,
            render: (model: string) => <code style={{ fontSize: 12 }}>{model}</code>,
          },
          {
            title: 'Base URL',
            dataIndex: 'base_url',
            ellipsis: true,
            render: (url: string) => (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {url}
              </Typography.Text>
            ),
          },
          {
            title: 'API Key',
            dataIndex: 'api_key',
            width: 130,
            render: (key: string) =>
              key ? (
                <code style={{ fontSize: 12 }}>{key}</code>
              ) : (
                <Typography.Text type="danger" style={{ fontSize: 12 }}>
                  未填写
                </Typography.Text>
              ),
          },
          {
            title: '连通性',
            dataIndex: 'last_check_result',
            width: 150,
            render: (result: string, record) => (
              <Tooltip
                title={
                  record.last_check_message ||
                  (record.last_checked_at
                    ? dayjs(record.last_checked_at).format('YYYY-MM-DD HH:mm')
                    : '从未测试')
                }
              >
                <Tag
                  color={
                    result === 'valid' ? 'success' : result === 'invalid' ? 'error' : 'default'
                  }
                >
                  {result === 'valid' ? '正常' : result === 'invalid' ? '异常' : '未测试'}
                </Tag>
              </Tooltip>
            ),
          },
          {
            title: '操作',
            width: 250,
            render: (_, record) => (
              <Space size={4}>
                <Button
                  size="small"
                  icon={<ApiOutlined />}
                  loading={testMutation.isPending && testMutation.variables === record.id}
                  onClick={() => testMutation.mutate(record.id)}
                >
                  测试
                </Button>
                <Button size="small" icon={<EditOutlined />} onClick={() => openEditor(record)}>
                  编辑
                </Button>
                <Button
                  size="small"
                  icon={<CheckOutlined />}
                  disabled={record.is_default}
                  onClick={() => setDefaultMutation.mutate(record.id)}
                >
                  设为默认
                </Button>
                <Button
                  size="small"
                  danger
                  icon={<DeleteOutlined />}
                  onClick={() =>
                    modal.confirm({
                      title: `删除模型配置「${record.name}」？`,
                      content: '引用了这套配置的历史记录不受影响。',
                      onOk: () => removeMutation.mutateAsync(record.id),
                    })
                  }
                />
              </Space>
            ),
          },
        ]}
      />

      <Modal
        title={editing ? `编辑模型配置：${editing.name}` : '新增模型配置'}
        open={open}
        width={720}
        onCancel={() => setOpen(false)}
        footer={
          <Space>
            <Button onClick={() => setOpen(false)}>取消</Button>
            <Button
              icon={<ApiOutlined />}
              loading={testDraftMutation.isPending}
              onClick={() => testDraftMutation.mutate()}
            >
              测试连接
            </Button>
            <Button
              type="primary"
              loading={saveMutation.isPending}
              onClick={() => saveMutation.mutate()}
            >
              保存
            </Button>
          </Space>
        }
      >
        <Form form={form} layout="vertical" autoComplete="off">
          {/* 挡浏览器把登录账密填进 API Key */}
          <input
            type="text"
            name="prevent_autofill_user"
            autoComplete="username"
            tabIndex={-1}
            aria-hidden
            style={{ position: 'absolute', opacity: 0, height: 0, width: 0, border: 0, padding: 0 }}
          />
          <input
            type="password"
            name="prevent_autofill_pass"
            autoComplete="current-password"
            tabIndex={-1}
            aria-hidden
            style={{ position: 'absolute', opacity: 0, height: 0, width: 0, border: 0, padding: 0 }}
          />
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item
                name="name"
                label="配置名称"
                rules={[{ required: true, message: '给这套配置起个名字' }]}
              >
                <Input placeholder="例如：百炼 deepseek-v4-pro" autoComplete="off" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="provider" label="服务商预设" extra="选择后自动填入下面两项">
                <Select
                  options={PRESETS.map((p) => ({ label: p.label, value: p.provider }))}
                  onChange={(value) => {
                    const preset = PRESETS.find((p) => p.provider === value);
                    if (!preset || preset.provider === 'custom') return;
                    form.setFieldsValue({
                      base_url: preset.base_url,
                      model: preset.model,
                      name: form.getFieldValue('name') || `${preset.label} ${preset.model}`,
                    });
                  }}
                />
              </Form.Item>
            </Col>
          </Row>

          <Form.Item
            name="base_url"
            label="Base URL"
            rules={[{ required: true, message: '请填写 base_url' }]}
          >
            <Input placeholder="https://dashscope.aliyuncs.com/compatible-mode/v1" />
          </Form.Item>

          <Form.Item
            name="model"
            label="模型名称"
            rules={[{ required: true, message: '请填写模型名' }]}
          >
            <Input placeholder="deepseek-v4-pro" />
          </Form.Item>

          <Form.Item
            name="api_key"
            label="API Key"
            extra="加密后存本地数据库，回显为脱敏值；保持脱敏值不动表示不修改"
          >
            <Input.Password
              placeholder="sk-..."
              autoComplete="new-password"
              addonAfter={
                editing ? (
                  <Tooltip title="显示明文">
                    <EyeOutlined
                      onClick={async () => {
                        const revealed = await llmProfileApi.reveal(editing.id);
                        form.setFieldValue('api_key', revealed.api_key);
                        message.info('已显示明文');
                      }}
                    />
                  </Tooltip>
                ) : null
              }
            />
          </Form.Item>

          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="timeout" label="超时（秒）">
                <InputNumber min={10} max={1800} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="max_retries" label="重试次数">
                <InputNumber min={0} max={5} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item
                name="max_tokens"
                label="默认最大生成长度"
                tooltip="推理模型（deepseek-v4-pro、R1、QwQ 等）的思维链也占这个额度，给小了会只输出思考没有正文"
              >
                <InputNumber min={256} max={32768} step={256} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>

          <Form.Item name="temperature" label="默认 Temperature">
            <Slider min={0} max={2} step={0.1} />
          </Form.Item>

          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="is_default" label="设为默认配置" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="enabled" label="启用" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
          </Row>

          <Form.Item name="remark" label="备注">
            <Input.TextArea rows={2} placeholder="这套配置的用途、计费情况等" />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
