import { useMemo, useState } from 'react';
import { Alert, App, Button, Card, Form, Input, Tabs, Typography } from 'antd';
import { LockOutlined, MailOutlined, UserOutlined } from '@ant-design/icons';
import { useNavigate, useSearchParams } from 'react-router-dom';

import { authApi } from '@/api';
import { setAuth } from '@/auth/storage';

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/i;

export default function LoginPage() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const { message } = App.useApp();
  const [tab, setTab] = useState<'login' | 'register'>('login');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [loginForm] = Form.useForm();
  const [registerForm] = Form.useForm();

  const redirectTo = useMemo(() => {
    const raw = params.get('redirect') || '/dashboard';
    return raw.startsWith('/') ? raw : '/dashboard';
  }, [params]);

  const afterAuth = (token: string, user: { id: number; email: string; display_name: string; is_active: boolean; created_at?: string | null }) => {
    setAuth(token, user);
    message.success(tab === 'login' ? '登录成功' : '注册成功');
    navigate(redirectTo, { replace: true });
  };

  const onLogin = async (values: { email: string; password: string }) => {
    setError('');
    setLoading(true);
    try {
      const result = await authApi.login({
        email: values.email.trim(),
        password: values.password,
      });
      afterAuth(result.access_token, result.user);
    } catch (err: unknown) {
      const text =
        (err as { response?: { data?: { message?: string } } })?.response?.data
          ?.message || '登录失败';
      setError(text);
    } finally {
      setLoading(false);
    }
  };

  const onRegister = async (values: {
    email: string;
    password: string;
    display_name?: string;
  }) => {
    setError('');
    setLoading(true);
    try {
      const result = await authApi.register({
        email: values.email.trim(),
        password: values.password,
        display_name: values.display_name?.trim() || '',
      });
      afterAuth(result.access_token, result.user);
    } catch (err: unknown) {
      const text =
        (err as { response?: { data?: { message?: string } } })?.response?.data
          ?.message || '注册失败';
      setError(text);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="auth-page">
      <Card className="auth-card" bordered={false}>
        <div className="auth-brand">
          <Typography.Title level={3} style={{ marginBottom: 4 }}>
            GEO 一站式平台
          </Typography.Title>
          <Typography.Text type="secondary">
            多账号数据独立 · 智能客服小组开发
          </Typography.Text>
        </div>

        <Tabs
          activeKey={tab}
          onChange={(key) => {
            setTab(key as 'login' | 'register');
            setError('');
          }}
          items={[
            {
              key: 'login',
              label: '登录',
              children: (
                <Form form={loginForm} layout="vertical" onFinish={onLogin}>
                  {error && tab === 'login' && (
                    <Alert type="error" showIcon message={error} style={{ marginBottom: 16 }} />
                  )}
                  <Form.Item
                    name="email"
                    label="邮箱账号"
                    rules={[
                      { required: true, message: '请输入邮箱' },
                      {
                        validator: (_, value) =>
                          !value || EMAIL_RE.test(value)
                            ? Promise.resolve()
                            : Promise.reject(new Error('邮箱格式不正确')),
                      },
                    ]}
                  >
                    <Input prefix={<MailOutlined />} placeholder="name@example.com" size="large" />
                  </Form.Item>
                  <Form.Item
                    name="password"
                    label="密码"
                    rules={[{ required: true, message: '请输入密码' }]}
                  >
                    <Input.Password prefix={<LockOutlined />} placeholder="密码" size="large" />
                  </Form.Item>
                  <Button type="primary" htmlType="submit" block size="large" loading={loading}>
                    登录
                  </Button>
                </Form>
              ),
            },
            {
              key: 'register',
              label: '注册',
              children: (
                <Form form={registerForm} layout="vertical" onFinish={onRegister}>
                  {error && tab === 'register' && (
                    <Alert type="error" showIcon message={error} style={{ marginBottom: 16 }} />
                  )}
                  <Form.Item
                    name="email"
                    label="邮箱账号"
                    rules={[
                      { required: true, message: '请输入邮箱' },
                      {
                        validator: (_, value) =>
                          !value || EMAIL_RE.test(value)
                            ? Promise.resolve()
                            : Promise.reject(new Error('邮箱格式不正确')),
                      },
                    ]}
                  >
                    <Input prefix={<MailOutlined />} placeholder="name@example.com" size="large" />
                  </Form.Item>
                  <Form.Item name="display_name" label="显示名称（可选）">
                    <Input prefix={<UserOutlined />} placeholder="怎么称呼你" size="large" />
                  </Form.Item>
                  <Form.Item
                    name="password"
                    label="密码"
                    rules={[
                      { required: true, message: '请输入密码' },
                      { min: 6, message: '密码至少 6 位' },
                    ]}
                  >
                    <Input.Password
                      prefix={<LockOutlined />}
                      placeholder="至少 6 位"
                      size="large"
                    />
                  </Form.Item>
                  <Form.Item
                    name="confirm"
                    label="确认密码"
                    dependencies={['password']}
                    rules={[
                      { required: true, message: '请再次输入密码' },
                      ({ getFieldValue }) => ({
                        validator(_, value) {
                          if (!value || getFieldValue('password') === value) {
                            return Promise.resolve();
                          }
                          return Promise.reject(new Error('两次密码不一致'));
                        },
                      }),
                    ]}
                  >
                    <Input.Password prefix={<LockOutlined />} placeholder="再次输入密码" size="large" />
                  </Form.Item>
                  <Button type="primary" htmlType="submit" block size="large" loading={loading}>
                    注册并登录
                  </Button>
                </Form>
              ),
            },
          ]}
        />
      </Card>
    </div>
  );
}
