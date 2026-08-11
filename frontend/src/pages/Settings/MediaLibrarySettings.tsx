import { useState } from 'react';
import {
  App,
  Button,
  Card,
  Empty,
  Image,
  Input,
  Modal,
  Space,
  Tabs,
  Typography,
  Upload,
} from 'antd';
import { DeleteOutlined, EditOutlined, PlusOutlined } from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { mediaApi } from '@/api';
import type { MediaAsset, MediaKind } from '@/types';

const KIND_META: Record<MediaKind, { label: string; tip: string }> = {
  illustration: {
    label: '配图库',
    tip: 'AI 生文时按配图数量从此库随机抽取，插入段落后',
  },
  cover: {
    label: '封面图库',
    tip: '自动发文时可从此库挑选各平台封面',
  },
};

function LibraryPane({ kind }: { kind: MediaKind }) {
  const queryClient = useQueryClient();
  const { message, modal } = App.useApp();
  const [editing, setEditing] = useState<MediaAsset | null>(null);
  const [name, setName] = useState('');
  const [remark, setRemark] = useState('');

  const { data: items = [], isLoading } = useQuery({
    queryKey: ['media', kind],
    queryFn: () => mediaApi.list(kind),
  });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['media', kind] });

  const uploadMutation = useMutation({
    mutationFn: (file: File) => mediaApi.upload(file, kind),
    onSuccess: () => {
      message.success('已加入图库');
      invalidate();
    },
  });

  const updateMutation = useMutation({
    mutationFn: () => mediaApi.update(editing!.id, { name, remark }),
    onSuccess: () => {
      message.success('已保存');
      setEditing(null);
      invalidate();
    },
  });

  const removeMutation = useMutation({
    mutationFn: mediaApi.remove,
    onSuccess: () => {
      message.success('已删除');
      invalidate();
    },
  });

  return (
    <Card
      size="small"
      loading={isLoading}
      extra={
        <Upload
          accept="image/*"
          showUploadList={false}
          multiple
          beforeUpload={(file) => {
            uploadMutation.mutate(file);
            return false;
          }}
        >
          <Button type="primary" size="small" icon={<PlusOutlined />} loading={uploadMutation.isPending}>
            上传图片
          </Button>
        </Upload>
      }
    >
      <Typography.Paragraph type="secondary" style={{ fontSize: 13 }}>
        {KIND_META[kind].tip}
      </Typography.Paragraph>

      {items.length === 0 ? (
        <Empty description="暂无图片，点击右上角上传" />
      ) : (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(140px, 1fr))',
            gap: 12,
          }}
        >
          {items.map((item) => (
            <div
              key={item.id}
              style={{
                border: '1px solid #f0f0f0',
                borderRadius: 8,
                padding: 8,
                background: '#fafafa',
              }}
            >
              <Image
                src={item.url}
                alt={item.name || item.filename}
                style={{ width: '100%', height: 110, objectFit: 'cover', borderRadius: 4 }}
              />
              <Typography.Text
                ellipsis
                style={{ display: 'block', marginTop: 6, fontSize: 12 }}
                title={item.name || item.filename}
              >
                {item.name || item.filename || `图片 #${item.id}`}
              </Typography.Text>
              <Space size={4} style={{ marginTop: 6 }}>
                <Button
                  size="small"
                  icon={<EditOutlined />}
                  onClick={() => {
                    setEditing(item);
                    setName(item.name);
                    setRemark(item.remark);
                  }}
                />
                <Button
                  size="small"
                  danger
                  icon={<DeleteOutlined />}
                  onClick={() =>
                    modal.confirm({
                      title: '删除这张图片？',
                      content: '会从本图库移除，并删除本地上传文件。',
                      onOk: () => removeMutation.mutateAsync(item.id),
                    })
                  }
                />
              </Space>
            </div>
          ))}
        </div>
      )}

      <Modal
        title="编辑图片信息"
        open={Boolean(editing)}
        onCancel={() => setEditing(null)}
        onOk={() => updateMutation.mutate()}
        confirmLoading={updateMutation.isPending}
      >
        <Space direction="vertical" style={{ width: '100%' }}>
          <div>
            <Typography.Text type="secondary">名称</Typography.Text>
            <Input value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div>
            <Typography.Text type="secondary">备注</Typography.Text>
            <Input.TextArea rows={2} value={remark} onChange={(e) => setRemark(e.target.value)} />
          </div>
        </Space>
      </Modal>
    </Card>
  );
}

export default function MediaLibrarySettings() {
  return (
    <Tabs
      items={(Object.keys(KIND_META) as MediaKind[]).map((kind) => ({
        key: kind,
        label: KIND_META[kind].label,
        children: <LibraryPane kind={kind} />,
      }))}
    />
  );
}
