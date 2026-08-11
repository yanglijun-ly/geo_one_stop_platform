import { useMemo, useState } from 'react';
import { App, Button, Layout, Menu, Space, Tag, Typography } from 'antd';
import {
  BarChartOutlined,
  DashboardOutlined,
  EditOutlined,
  FileTextOutlined,
  LineChartOutlined,
  LogoutOutlined,
  SendOutlined,
  SettingOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';

import { clearAuth, getStoredUser } from '@/auth/storage';

const { Sider, Header, Content } = Layout;

const MENU_ITEMS = [
  { key: '/dashboard', icon: <DashboardOutlined />, label: '概览' },
  { key: '/writer', icon: <EditOutlined />, label: 'AI 生文' },
  { key: '/articles', icon: <FileTextOutlined />, label: '文章库' },
  { key: '/publish', icon: <SendOutlined />, label: '自动发文' },
  { key: '/publish/tasks', icon: <ThunderboltOutlined />, label: '发布记录' },
  { key: '/geo', icon: <BarChartOutlined />, label: 'GEO 观测' },
  { key: '/geo/board', icon: <LineChartOutlined />, label: 'GEO 看板' },
  { key: '/settings', icon: <SettingOutlined />, label: '配置中心' },
];

const TITLES: Record<string, { title: string; desc: string }> = {
  '/dashboard': { title: '概览', desc: '内容生产与 GEO 表现的整体情况' },
  '/writer': { title: 'AI 生文', desc: '并发生成文稿，在 Word 式编辑器中直接改格式后下载或入库' },
  '/articles': { title: '文章库', desc: '管理已生成的文章，在 Word 式编辑器中改格式后一键投递' },
  '/publish': { title: '自动发文', desc: '选择文章与目标平台，批量投递' },
  '/publish/tasks': { title: '发布记录', desc: '查看每条投递任务的状态与结果链接' },
  '/geo': { title: 'GEO 观测', desc: '向多个 AI 平台提问，观测品牌在生成式搜索中的表现' },
  '/geo/board': {
    title: 'GEO 看板',
    desc: '历史运行的提及率、情感与排名趋势',
  },
  '/settings': { title: '配置中心', desc: '模型、图片库、平台账号、观测通道与提示词模板' },
};

export default function MainLayout() {
  const navigate = useNavigate();
  const location = useLocation();
  const { message } = App.useApp();
  const [collapsed, setCollapsed] = useState(false);
  const user = getStoredUser();

  const selectedKey = useMemo(() => {
    const path = location.pathname;
    const matched = MENU_ITEMS.map((i) => i.key)
      .filter((key) => path === key || path.startsWith(`${key}/`))
      .sort((a, b) => b.length - a.length)[0];
    return matched ?? '/dashboard';
  }, [location.pathname]);

  const meta = TITLES[selectedKey] ?? TITLES['/dashboard'];

  const logout = () => {
    clearAuth();
    message.success('已退出登录');
    navigate('/login', { replace: true });
  };

  return (
    <Layout className="app-layout">
      <Sider
        className="app-sider"
        collapsible
        collapsed={collapsed}
        onCollapse={setCollapsed}
        width={210}
      >
        <div className="logo">
          <ThunderboltOutlined style={{ fontSize: 20 }} />
          {!collapsed && <span>GEO 一站式平台</span>}
        </div>
        <Menu
          theme="dark"
          mode="inline"
          selectedKeys={[selectedKey]}
          items={MENU_ITEMS}
          onClick={({ key }) => navigate(key)}
        />
        {!collapsed && (
          <div className="sider-credit">智能客服小组开发</div>
        )}
      </Sider>
      <Layout>
        <Header className="app-header">
          <div>
            <Typography.Text strong style={{ fontSize: 15 }}>
              {meta.title}
            </Typography.Text>
            <Typography.Text type="secondary" style={{ marginLeft: 12, fontSize: 12 }}>
              {meta.desc}
            </Typography.Text>
          </div>
          <Space size={12} align="center">
            <span className="header-credit">智能客服小组开发</span>
            <Tag color="processing">多账号</Tag>
            {user && (
              <Typography.Text style={{ fontSize: 13 }}>
                {user.display_name || user.email}
              </Typography.Text>
            )}
            <Button type="text" icon={<LogoutOutlined />} onClick={logout}>
              退出
            </Button>
          </Space>
        </Header>
        <Content className="app-content">
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  );
}
