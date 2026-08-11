import { useState } from 'react';
import {
  Alert,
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
  Tooltip,
  Typography,
} from 'antd';
import {
  CheckCircleOutlined,
  DeleteOutlined,
  EditOutlined,
  LoginOutlined,
  LogoutOutlined,
  PlusOutlined,
} from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import dayjs from 'dayjs';

import { publishApi } from '@/api';
import DynamicField from '@/components/DynamicField';
import type { PlatformInfo, PublishAccount } from '@/types';

export default function AccountSettings() {
  const queryClient = useQueryClient();
  const { message, modal } = App.useApp();
  const [form] = Form.useForm();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<PublishAccount | null>(null);
  const [platform, setPlatform] = useState<string>('');
  // 登录/检查都可能跑好几分钟，记住是哪一行在跑，只转那一行的圈
  const [busyId, setBusyId] = useState<number | null>(null);

  const { data: platforms = [] } = useQuery({
    queryKey: ['platforms'],
    queryFn: publishApi.platforms,
  });
  const { data: accounts = [], isLoading } = useQuery({
    queryKey: ['publish-accounts'],
    queryFn: () => publishApi.accounts(),
  });

  const currentPlatform: PlatformInfo | undefined = platforms.find(
    (p) => p.platform === platform,
  );
  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ['publish-accounts'] });

  const saveMutation = useMutation({
    mutationFn: async () => {
      const values = await form.validateFields();
      const payload = {
        platform: values.platform,
        name: values.name,
        remark: values.remark ?? '',
        enabled: values.enabled ?? true,
        credentials: values.credentials ?? {},
        // 封面/标签等发布选项在「自动发文」时配置，账号页只保留登录凭据
        options: {},
      };
      return editing
        ? publishApi.updateAccount(editing.id, payload)
        : publishApi.createAccount(payload);
    },
    onSuccess: () => {
      message.success('已保存');
      setOpen(false);
      invalidate();
    },
  });

  const checkMutation = useMutation({
    mutationFn: publishApi.checkAccount,
    onSettled: () => setBusyId(null),
    onSuccess: (result) => {
      if (result.ok) message.success(result.message);
      else message.warning(result.message);
      invalidate();
    },
  });

  const loginMutation = useMutation({
    mutationFn: publishApi.loginAccount,
    onSettled: () => setBusyId(null),
    onSuccess: (result) => {
      if (result.ok) message.success(result.message, 6);
      else message.warning(result.message, 8);
      invalidate();
    },
    onError: () =>
      message.error('登录请求失败，确认后端服务还在运行，且这台机器能弹出浏览器窗口'),
  });

  const logoutMutation = useMutation({
    mutationFn: publishApi.logoutAccount,
    onSuccess: (result) => {
      message.success(result.message);
      invalidate();
    },
  });

  const startLogin = (account: PublishAccount) => {
    const info = platforms.find((p) => p.platform === account.platform);
    modal.confirm({
      title: `登录 ${info?.name ?? account.platform}`,
      width: 520,
      okText: '打开浏览器登录',
      content: (
        <Typography.Paragraph style={{ marginBottom: 0 }}>
          点确定后会弹出一个浏览器窗口并自动填好账号密码。
          <br />
          <Typography.Text strong>滑块、短信验证码需要你在那个窗口里手动完成。</Typography.Text>
          <br />
          登录成功后窗口会自动关闭，登录态保存在本地，之后发文不用再登录。
          <br />
          <Typography.Text type="secondary">
            最长等待 5 分钟，期间请不要关闭浏览器窗口。
          </Typography.Text>
        </Typography.Paragraph>
      ),
      onOk: () => {
        setBusyId(account.id);
        return loginMutation.mutateAsync(account.id).catch(() => undefined);
      },
    });
  };

  const removeMutation = useMutation({
    mutationFn: publishApi.removeAccount,
    onSuccess: () => {
      message.success('已删除');
      invalidate();
    },
  });

  const openEditor = (account: PublishAccount | null) => {
    setEditing(account);
    const initialPlatform = account?.platform ?? platforms[0]?.platform ?? '';
    setPlatform(initialPlatform);
    const platformInfo = platforms.find((p) => p.platform === initialPlatform);
    const emptyCredentials = Object.fromEntries(
      (platformInfo?.credential_fields ?? []).map((f) => [f.key, '']),
    );
    form.setFieldsValue({
      platform: initialPlatform,
      name: account?.name ?? '',
      remark: account?.remark ?? '',
      enabled: account?.enabled ?? true,
      credentials: account?.credentials ?? emptyCredentials,
    });
    setOpen(true);
  };

  return (
    <Card
      size="small"
      extra={
        <Button
          type="primary"
          size="small"
          icon={<PlusOutlined />}
          onClick={() => openEditor(null)}
        >
          添加账号
        </Button>
      }
    >
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="知乎、B站、百家号：填好账号密码后点「登录」；网易号/头条/搜狐/TapTap 为验证码登录，点登录后在弹出浏览器完成短信验证即可"
        description="登录成功后登录态保存在本地，之后发文全程无头运行，不会再弹窗口，直到平台主动踢下线。密码等敏感字段加密后存本地数据库，页面上只回显尾部 4 位，不修改就保持脱敏值。每个平台可以配多个账号（矩阵号），发送时按需选择。系统会预置默认账号，首次使用仍需点「登录」完成验证。"
      />

      <Table<PublishAccount>
        rowKey="id"
        size="small"
        loading={isLoading}
        dataSource={accounts}
        pagination={false}
        columns={[
          {
            title: '平台',
            dataIndex: 'platform',
            width: 130,
            render: (value: string) =>
              platforms.find((p) => p.platform === value)?.name ?? value,
          },
          { title: '账号名称', dataIndex: 'name' },
          {
            title: '状态',
            dataIndex: 'enabled',
            width: 90,
            render: (enabled: boolean) =>
              enabled ? <Tag color="success">启用</Tag> : <Tag>停用</Tag>,
          },
          {
            title: '登录状态',
            dataIndex: 'last_check_result',
            width: 160,
            render: (result: string, record) => (
              <Tooltip
                title={
                  record.last_checked_at
                    ? `最后检测于 ${dayjs(record.last_checked_at).format('MM-DD HH:mm')}`
                    : '还没检测过'
                }
              >
                <Tag
                  color={
                    result === 'valid' ? 'success' : result === 'invalid' ? 'error' : 'default'
                  }
                >
                  {result === 'valid' ? '已登录' : result === 'invalid' ? '需要登录' : '未检测'}
                </Tag>
              </Tooltip>
            ),
          },
          { title: '备注', dataIndex: 'remark', ellipsis: true },
          {
            title: '操作',
            width: 300,
            render: (_, record) => {
              const info = platforms.find((p) => p.platform === record.platform);
              const busy = busyId === record.id;
              return (
                <Space size={4}>
                  {info?.requires_browser_login && (
                    <Button
                      size="small"
                      type="primary"
                      ghost
                      icon={<LoginOutlined />}
                      loading={busy && loginMutation.isPending}
                      onClick={() => startLogin(record)}
                    >
                      登录
                    </Button>
                  )}
                  <Button
                    size="small"
                    icon={<CheckCircleOutlined />}
                    loading={busy && checkMutation.isPending}
                    onClick={() => {
                      setBusyId(record.id);
                      checkMutation.mutate(record.id);
                    }}
                  >
                    检测
                  </Button>
                  <Button size="small" icon={<EditOutlined />} onClick={() => openEditor(record)}>
                    编辑
                  </Button>
                  {info?.requires_browser_login && (
                    <Tooltip title="清除本地登录态，用于换号或登录态出问题时重来">
                      <Button
                        size="small"
                        icon={<LogoutOutlined />}
                        onClick={() =>
                          modal.confirm({
                            title: `清除「${record.name}」的登录态？`,
                            content: '清除后需要重新点「登录」才能发文。',
                            onOk: () => logoutMutation.mutateAsync(record.id),
                          })
                        }
                      />
                    </Tooltip>
                  )}
                  <Button
                    size="small"
                    danger
                    icon={<DeleteOutlined />}
                    onClick={() =>
                      modal.confirm({
                        title: `删除账号「${record.name}」？`,
                        onOk: () => removeMutation.mutateAsync(record.id),
                      })
                    }
                  />
                </Space>
              );
            },
          },
        ]}
      />

      <Modal
        title={editing ? `编辑账号：${editing.name}` : '添加发布账号'}
        open={open}
        width={720}
        onCancel={() => setOpen(false)}
        onOk={() => saveMutation.mutate()}
        confirmLoading={saveMutation.isPending}
      >
        <Form form={form} layout="vertical" autoComplete="off">
          {/* 挡浏览器把本站登录账密填进发布平台账号/密码 */}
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
          <Space size={16} align="start" style={{ width: '100%' }}>
            <Form.Item
              name="platform"
              label="平台"
              rules={[{ required: true }]}
              style={{ width: 220 }}
            >
              <Select
                disabled={Boolean(editing)}
                onChange={(value) => {
                  setPlatform(value);
                  if (!editing) {
                    const info = platforms.find((p) => p.platform === value);
                    form.setFieldsValue({
                      credentials: Object.fromEntries(
                        (info?.credential_fields ?? []).map((f) => [f.key, '']),
                      ),
                    });
                  }
                }}
                options={platforms.map((p) => ({ label: p.name, value: p.platform }))}
              />
            </Form.Item>
            <Form.Item
              name="name"
              label="账号名称"
              rules={[{ required: true }]}
              style={{ width: 260 }}
            >
              <Input placeholder="便于区分的名字，如「品牌主号」" autoComplete="off" />
            </Form.Item>
            <Form.Item name="enabled" label="启用" valuePropName="checked">
              <Switch />
            </Form.Item>
          </Space>

          {currentPlatform && (
            <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
              {currentPlatform.notes}
            </Typography.Paragraph>
          )}

          {currentPlatform?.requires_browser_login && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 16 }}
              message="保存后记得回到列表点「登录」"
              description="这里填的账号密码只用于自动填写登录表单，真正的登录态要在弹出的浏览器里完成验证后才会生成。"
            />
          )}

          {currentPlatform && (currentPlatform.option_fields?.length ?? 0) > 0 && (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 16 }}
              message="封面、可见范围、定时发布等选项不在这里配置"
              description="请到「自动发文」页勾选对应平台后，在卡片里按次设置（例如开启「自定义封面」后再选封面图）。"
            />
          )}

          {currentPlatform?.credential_fields.map((field) => (
            <Form.Item
              key={field.key}
              name={['credentials', field.key]}
              label={field.label}
              tooltip={field.help_text || undefined}
              rules={field.required ? [{ required: true, message: `请填写${field.label}` }] : []}
            >
              <DynamicField field={field} />
            </Form.Item>
          ))}

          <Form.Item name="remark" label="备注">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
