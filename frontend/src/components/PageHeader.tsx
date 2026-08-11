import type { ReactNode } from 'react';
import { Space, Typography } from 'antd';

import BackgroundRefreshIndicator from '@/components/BackgroundRefreshIndicator';

interface Props {
  title: string;
  description?: string;
  extra?: ReactNode;
  /** 后台刷新中（非首次加载） */
  refreshing?: boolean;
}

export default function PageHeader({ title, description, extra, refreshing }: Props) {
  return (
    <div
      className="page-header"
      style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end' }}
    >
      <div>
        <h2>{title}</h2>
        {description && (
          <Typography.Text type="secondary" style={{ fontSize: 13 }}>
            {description}
          </Typography.Text>
        )}
      </div>
      {(refreshing || extra) && (
        <Space align="center">
          <BackgroundRefreshIndicator active={!!refreshing} />
          {extra}
        </Space>
      )}
    </div>
  );
}
