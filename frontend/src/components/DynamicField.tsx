import { useEffect, useState } from 'react';
import {
  Button,
  Checkbox,
  DatePicker,
  Empty,
  Image,
  Input,
  InputNumber,
  Modal,
  Select,
  Space,
  Switch,
  Upload,
} from 'antd';
import { PictureOutlined, PlusOutlined } from '@ant-design/icons';
import type { UploadFile } from 'antd/es/upload/interface';
import { useQuery } from '@tanstack/react-query';
import dayjs, { type Dayjs } from 'dayjs';

import { mediaApi } from '@/api';
import { getToken } from '@/auth/storage';
import type { CredentialField } from '@/types';

/** 按后端 CredentialField 描述动态渲染表单控件。

注意：外层 Form.Item 应使用默认 valuePropName="value"（不要对 Switch 设 checked），
由本组件把 value 映射到 Switch 的 checked。
*/
export default function DynamicField({
  field,
  value,
  checked,
  onChange,
}: {
  field: CredentialField;
  value?: unknown;
  /** 兼容误用 valuePropName="checked" 的 Form.Item */
  checked?: boolean;
  onChange?: (value: unknown) => void;
}) {
  const common = { placeholder: field.placeholder || undefined };
  const switchChecked = typeof checked === 'boolean' ? checked : Boolean(value);

  switch (field.type) {
    case 'password':
      return (
        <Input.Password
          {...common}
          autoComplete="new-password"
          value={value as string}
          onChange={(e) => onChange?.(e.target.value)}
        />
      );
    case 'textarea':
      return (
        <Input.TextArea
          rows={3}
          {...common}
          value={value as string}
          onChange={(e) => onChange?.(e.target.value)}
        />
      );
    case 'select':
      return (
        <Select
          options={field.options}
          allowClear={!field.required}
          {...common}
          value={(value as string | undefined) || undefined}
          onChange={(v) => onChange?.(v)}
          style={{ width: '100%' }}
          getPopupContainer={() => document.body}
          popupMatchSelectWidth={false}
        />
      );
    case 'switch':
      return (
        <Switch
          checked={switchChecked}
          onChange={(next) => onChange?.(next)}
          checkedChildren="开"
          unCheckedChildren="关"
        />
      );
    case 'number':
      return (
        <InputNumber
          style={{ width: '100%' }}
          value={value as number | null}
          onChange={(v) => onChange?.(v)}
        />
      );
    case 'checkboxes':
      return (
        <Checkbox.Group
          options={field.options.map((o) => ({ label: o.label, value: o.value }))}
          value={(value as string[]) || []}
          onChange={(v) => onChange?.(v)}
          style={{ display: 'flex', flexDirection: 'column', gap: 8 }}
        />
      );
    case 'datetime':
      return (
        <DatePicker
          showTime
          style={{ width: '100%' }}
          value={value ? dayjs(value as string) : null}
          onChange={(d: Dayjs | null) => onChange?.(d ? d.toISOString() : '')}
          getPopupContainer={() => document.body}
        />
      );
    case 'image':
      return <ImageField value={(value as string) || ''} onChange={(v) => onChange?.(v)} />;
    default:
      return (
        <Input
          {...common}
          autoComplete={field.key === 'username' || field.key === 'email' ? 'off' : undefined}
          value={value as string}
          onChange={(e) => onChange?.(e.target.value)}
        />
      );
  }
}

function ImageField({
  value,
  onChange,
}: {
  value: string;
  onChange: (url: string) => void;
}) {
  const [fileList, setFileList] = useState<UploadFile[]>([]);
  const [libraryOpen, setLibraryOpen] = useState(false);

  const { data: covers = [], isFetching } = useQuery({
    queryKey: ['media', 'cover'],
    queryFn: () => mediaApi.list('cover'),
    enabled: libraryOpen,
  });

  useEffect(() => {
    if (!value) {
      setFileList([]);
      return;
    }
    setFileList((prev) => {
      const current = prev[0];
      const currentUrl =
        current?.url || (current?.response as { url?: string } | undefined)?.url;
      if (currentUrl === value) return prev;
      return [{ uid: '-1', name: 'cover', status: 'done', url: value }];
    });
  }, [value]);

  const token = getToken();

  return (
    <Space direction="vertical" size={8} style={{ width: '100%' }}>
      <Upload
        listType="picture-card"
        accept="image/*"
        maxCount={1}
        fileList={fileList}
        action="/api/v1/uploads/image"
        headers={token ? { Authorization: `Bearer ${token}` } : undefined}
        onChange={({ fileList: next }) => {
          setFileList(next);
          const done = next.find((f) => f.status === 'done');
          const url =
            (done?.response as { url?: string } | undefined)?.url || done?.url || '';
          if (done && url && url !== value) onChange(url);
          if (!next.length && value) onChange('');
        }}
        onRemove={() => {
          onChange('');
          return true;
        }}
      >
        {fileList.length >= 1 ? null : (
          <div>
            <PlusOutlined />
            <div style={{ marginTop: 8 }}>上传封面</div>
          </div>
        )}
      </Upload>
      <Button
        size="small"
        icon={<PictureOutlined />}
        onClick={() => setLibraryOpen(true)}
      >
        从封面图库选择
      </Button>

      <Modal
        title="选择封面"
        open={libraryOpen}
        onCancel={() => setLibraryOpen(false)}
        footer={null}
        width={720}
      >
        {isFetching ? (
          <Empty description="加载中…" />
        ) : covers.length === 0 ? (
          <Empty description="封面图库为空，请先到「配置中心 → 图片库」上传" />
        ) : (
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fill, minmax(120px, 1fr))',
              gap: 10,
            }}
          >
            {covers.map((item) => {
              const selected = item.url === value;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    onChange(item.url);
                    setLibraryOpen(false);
                  }}
                  style={{
                    border: selected ? '2px solid #1677ff' : '1px solid #f0f0f0',
                    borderRadius: 8,
                    padding: 6,
                    background: '#fff',
                    cursor: 'pointer',
                    textAlign: 'left',
                  }}
                >
                  <Image
                    src={item.url}
                    alt={item.name || item.filename}
                    preview={false}
                    style={{ width: '100%', height: 90, objectFit: 'cover', borderRadius: 4 }}
                  />
                  <div
                    style={{
                      marginTop: 4,
                      fontSize: 12,
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    {item.name || item.filename || `#${item.id}`}
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </Modal>
    </Space>
  );
}
