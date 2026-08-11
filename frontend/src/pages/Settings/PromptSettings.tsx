import { useState } from 'react';
import {
  App,
  Button,
  Card,
  Form,
  Input,
  Modal,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from 'antd';
import { CopyOutlined, DeleteOutlined, EditOutlined, PlusOutlined } from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { promptApi } from '@/api';
import type { PromptTemplate } from '@/types';

const SCENE_LABEL: Record<string, string> = {
  article: 'AI 生文',
  geo_analyze: 'GEO 分析',
};

export default function PromptSettings() {
  const queryClient = useQueryClient();
  const { message, modal } = App.useApp();
  const [form] = Form.useForm();
  const [editing, setEditing] = useState<PromptTemplate | null>(null);
  const [open, setOpen] = useState(false);

  const { data: templates = [], isLoading } = useQuery({
    queryKey: ['prompts'],
    queryFn: () => promptApi.list(),
  });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['prompts'] });

  const saveMutation = useMutation({
    mutationFn: async () => {
      const values = await form.validateFields();
      return editing
        ? promptApi.update(editing.id, values)
        : promptApi.create(values);
    },
    onSuccess: () => {
      message.success('已保存');
      setOpen(false);
      invalidate();
    },
  });

  const duplicateMutation = useMutation({
    mutationFn: promptApi.duplicate,
    onSuccess: () => {
      message.success('已创建副本');
      invalidate();
    },
  });

  const removeMutation = useMutation({
    mutationFn: promptApi.remove,
    onSuccess: () => {
      message.success('已删除');
      invalidate();
    },
  });

  const openEditor = (template: PromptTemplate | null) => {
    setEditing(template);
    form.setFieldsValue(
      template ?? {
        name: '',
        scene: 'article',
        system_prompt: '',
        user_prompt: '',
        description: '',
        is_default: false,
      },
    );
    setOpen(true);
  };

  return (
    <Card
      size="small"
      extra={
        <Button type="primary" size="small" icon={<PlusOutlined />} onClick={() => openEditor(null)}>
          新建模板
        </Button>
      }
    >
      <Typography.Paragraph type="secondary" style={{ fontSize: 13 }}>
        每个场景可以设一个默认模板，生成时不指定就用它。内置模板不能删改，
        需要调整时点「复制」得到副本再编辑。用户提示词里的 <code>{'{变量名}'}</code>{' '}
        会在生成时被替换。
      </Typography.Paragraph>

      <Table<PromptTemplate>
        rowKey="id"
        size="small"
        loading={isLoading}
        dataSource={templates}
        pagination={false}
        columns={[
          {
            title: '名称',
            dataIndex: 'name',
            render: (name: string, record) => (
              <Space size={4}>
                <span>{name}</span>
                {record.is_default && <Tag color="blue">默认</Tag>}
                {record.is_builtin && <Tag>内置</Tag>}
              </Space>
            ),
          },
          {
            title: '场景',
            dataIndex: 'scene',
            width: 110,
            render: (scene: string) => SCENE_LABEL[scene] ?? scene,
          },
          { title: '说明', dataIndex: 'description', ellipsis: true },
          {
            title: '变量',
            dataIndex: 'variables',
            width: 220,
            render: (variables: string[]) => (
              <Space size={2} wrap>
                {variables.map((v) => (
                  <Tag key={v} style={{ fontSize: 11 }}>{`{${v}}`}</Tag>
                ))}
              </Space>
            ),
          },
          {
            title: '操作',
            width: 170,
            render: (_, record) => (
              <Space size={4}>
                <Button
                  size="small"
                  icon={<EditOutlined />}
                  disabled={record.is_builtin}
                  onClick={() => openEditor(record)}
                >
                  编辑
                </Button>
                <Button
                  size="small"
                  icon={<CopyOutlined />}
                  onClick={() => duplicateMutation.mutate(record.id)}
                />
                <Button
                  size="small"
                  danger
                  icon={<DeleteOutlined />}
                  disabled={record.is_builtin}
                  onClick={() =>
                    modal.confirm({
                      title: `删除模板「${record.name}」？`,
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
        title={editing ? `编辑：${editing.name}` : '新建提示词模板'}
        open={open}
        width={860}
        onCancel={() => setOpen(false)}
        onOk={() => saveMutation.mutate()}
        confirmLoading={saveMutation.isPending}
      >
        <Form form={form} layout="vertical">
          <Space size={16} style={{ width: '100%' }} align="start">
            <Form.Item
              name="name"
              label="模板名称"
              rules={[{ required: true }]}
              style={{ width: 320 }}
            >
              <Input />
            </Form.Item>
            <Form.Item name="scene" label="适用场景" style={{ width: 180 }}>
              <Select
                disabled={Boolean(editing)}
                options={Object.entries(SCENE_LABEL).map(([value, label]) => ({
                  value,
                  label,
                }))}
              />
            </Form.Item>
            <Form.Item name="is_default" label="设为该场景默认" valuePropName="checked">
              <Switch />
            </Form.Item>
          </Space>

          <Form.Item name="description" label="说明">
            <Input placeholder="这个模板适合什么内容" />
          </Form.Item>

          <Form.Item name="system_prompt" label="系统提示词">
            <Input.TextArea rows={10} />
          </Form.Item>

          <Form.Item
            name="user_prompt"
            label="用户提示词"
            extra="保存时会自动识别其中的 {变量名} 并登记"
          >
            <Input.TextArea rows={8} />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
