import { Tabs } from 'antd';
import {
  ApiOutlined,
  FileTextOutlined,
  PictureOutlined,
  RobotOutlined,
  SendOutlined,
} from '@ant-design/icons';
import { useSearchParams } from 'react-router-dom';

import PageHeader from '@/components/PageHeader';
import AccountSettings from './AccountSettings';
import GeoChannelSettings from './GeoChannelSettings';
import LLMSettings from './LLMSettings';
import MediaLibrarySettings from './MediaLibrarySettings';
import PromptSettings from './PromptSettings';

export default function SettingsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const activeKey = searchParams.get('tab') ?? 'llm';

  return (
    <>
      <PageHeader
        title="配置中心"
        description="模型配置、提示词模板、图片库、发布平台账号与 GEO 观测通道"
      />
      <Tabs
        activeKey={activeKey}
        onChange={(key) => setSearchParams({ tab: key })}
        items={[
          {
            key: 'llm',
            label: (
              <span>
                <ApiOutlined /> 模型配置
              </span>
            ),
            children: <LLMSettings />,
          },
          {
            key: 'prompts',
            label: (
              <span>
                <FileTextOutlined /> 提示词模板
              </span>
            ),
            children: <PromptSettings />,
          },
          {
            key: 'media',
            label: (
              <span>
                <PictureOutlined /> 图片库
              </span>
            ),
            children: <MediaLibrarySettings />,
          },
          {
            key: 'accounts',
            label: (
              <span>
                <SendOutlined /> 发布平台账号
              </span>
            ),
            children: <AccountSettings />,
          },
          {
            key: 'geo',
            label: (
              <span>
                <RobotOutlined /> GEO 观测通道
              </span>
            ),
            children: <GeoChannelSettings />,
          },
        ]}
      />
    </>
  );
}
