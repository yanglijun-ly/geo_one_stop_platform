import { SyncOutlined } from '@ant-design/icons';
import { Tooltip } from 'antd';

/** 后台轮询刷新时在页头展示的轻量指示，避免整块 loading 遮罩闪烁。 */
export default function BackgroundRefreshIndicator({ active }: { active: boolean }) {
  if (!active) return null;
  return (
    <Tooltip title="正在刷新">
      <SyncOutlined spin style={{ color: '#1677ff', fontSize: 14 }} />
    </Tooltip>
  );
}

export function isBackgroundRefreshing(isFetching: boolean, isLoading: boolean) {
  return isFetching && !isLoading;
}
