import { useEffect, useMemo, type ReactNode } from 'react';
import { Button, Divider, Select, Space, Tooltip } from 'antd';
import {
  AlignCenterOutlined,
  AlignLeftOutlined,
  AlignRightOutlined,
  BoldOutlined,
  ItalicOutlined,
  OrderedListOutlined,
  RedoOutlined,
  UnderlineOutlined,
  UndoOutlined,
  UnorderedListOutlined,
} from '@ant-design/icons';
import { EditorContent, useEditor } from '@tiptap/react';
import StarterKit from '@tiptap/starter-kit';
import Underline from '@tiptap/extension-underline';
import TextAlign from '@tiptap/extension-text-align';
import Placeholder from '@tiptap/extension-placeholder';
import Image from '@tiptap/extension-image';
import { Color, FontFamily, FontSize, TextStyle } from '@tiptap/extension-text-style';

interface Props {
  value: string;
  onChange: (value: string) => void;
  height?: number;
}

const FONT_OPTIONS = [
  { label: '微软雅黑', value: 'Microsoft YaHei, sans-serif' },
  { label: '宋体', value: 'SimSun, serif' },
  { label: '黑体', value: 'SimHei, sans-serif' },
  { label: '楷体', value: 'KaiTi, serif' },
  { label: '仿宋', value: 'FangSong, serif' },
  { label: 'Arial', value: 'Arial, sans-serif' },
  { label: 'Times New Roman', value: '"Times New Roman", serif' },
];

const SIZE_OPTIONS = [
  { label: '12', value: '12px' },
  { label: '14', value: '14px' },
  { label: '16', value: '16px' },
  { label: '18', value: '18px' },
  { label: '20', value: '20px' },
  { label: '24', value: '24px' },
  { label: '28', value: '28px' },
  { label: '32', value: '32px' },
];

function looksLikeHtml(text: string): boolean {
  const sample = (text || '').trim().slice(0, 300).toLowerCase();
  if (!sample.startsWith('<')) return false;
  return ['<h1', '<h2', '<h3', '<p', '<div', '<ul', '<ol', '<table', '<img'].some((t) =>
    sample.includes(t),
  );
}

function lightSanitize(html: string): string {
  return html
    .replace(/<script[\s\S]*?>[\s\S]*?<\/script>/gi, '')
    .replace(/on\w+\s*=\s*(['"]).*?\1/gi, '')
    .replace(/javascript:/gi, '');
}

function toEditorHtml(raw: string): string {
  const text = (raw || '').trim();
  if (!text) return '';
  if (looksLikeHtml(text)) return lightSanitize(text);
  return text
    .split(/\n{2,}/)
    .map((block) => `<p>${block.replace(/\n/g, '<br>')}</p>`)
    .join('');
}

function ToolbarButton({
  title,
  active,
  disabled,
  onClick,
  children,
}: {
  title: string;
  active?: boolean;
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <Tooltip title={title}>
      <Button
        type={active ? 'primary' : 'text'}
        size="small"
        disabled={disabled}
        onMouseDown={(e) => e.preventDefault()}
        onClick={onClick}
      >
        {children}
      </Button>
    </Tooltip>
  );
}

/** Word 式所见即所得编辑：工具栏 + 正文，存储仍为 HTML。 */
export default function DocumentEditor({ value, onChange, height = 560 }: Props) {
  const extensions = useMemo(
    () => [
      StarterKit.configure({
        heading: { levels: [1, 2, 3] },
      }),
      Underline,
      TextStyle,
      FontFamily,
      FontSize,
      Color,
      TextAlign.configure({
        types: ['heading', 'paragraph'],
      }),
      Image.configure({
        inline: false,
        allowBase64: true,
      }),
      Placeholder.configure({
        placeholder: '在此直接编辑文章：可改标题级别、字体、字号与段落格式',
      }),
    ],
    [],
  );

  const editor = useEditor({
    immediatelyRender: false,
    extensions,
    content: toEditorHtml(value),
    editorProps: {
      attributes: {
        class: 'doc-wysiwyg',
      },
    },
    onUpdate: ({ editor: ed }) => {
      const html = ed.getHTML();
      onChange(html === '<p></p>' ? '' : html);
    },
  });

  // 外部内容变化（生成完成、切变体、配图）时同步，避免无意义 setContent 打断光标
  useEffect(() => {
    if (!editor || editor.isDestroyed) return;
    const next = toEditorHtml(value);
    const current = editor.getHTML();
    if (next === current) return;
    if ((next === '' && current === '<p></p>') || (next === '<p></p>' && current === '')) {
      return;
    }
    editor.commands.setContent(next || '', { emitUpdate: false });
  }, [value, editor]);

  if (!editor) {
    return <div className="doc-editor-wrapper" style={{ height }} />;
  }

  const fontFamily = (editor.getAttributes('textStyle').fontFamily as string) || undefined;
  const fontSize = (editor.getAttributes('textStyle').fontSize as string) || undefined;

  return (
    <div className="doc-editor-wrapper doc-editor-wysiwyg" style={{ height }}>
      <div className="doc-toolbar">
        <Space size={4} wrap>
          <ToolbarButton
            title="撤销"
            disabled={!editor.can().undo()}
            onClick={() => editor.chain().focus().undo().run()}
          >
            <UndoOutlined />
          </ToolbarButton>
          <ToolbarButton
            title="重做"
            disabled={!editor.can().redo()}
            onClick={() => editor.chain().focus().redo().run()}
          >
            <RedoOutlined />
          </ToolbarButton>

          <Divider type="vertical" />

          <Select
            size="small"
            style={{ width: 100 }}
            placeholder="样式"
            value={
              editor.isActive('heading', { level: 1 })
                ? 'h1'
                : editor.isActive('heading', { level: 2 })
                  ? 'h2'
                  : editor.isActive('heading', { level: 3 })
                    ? 'h3'
                    : 'p'
            }
            options={[
              { label: '正文', value: 'p' },
              { label: '标题 1', value: 'h1' },
              { label: '标题 2', value: 'h2' },
              { label: '标题 3', value: 'h3' },
            ]}
            onMouseDown={(e) => e.preventDefault()}
            onChange={(v) => {
              const chain = editor.chain().focus();
              if (v === 'p') chain.setParagraph().run();
              else if (v === 'h1') chain.toggleHeading({ level: 1 }).run();
              else if (v === 'h2') chain.toggleHeading({ level: 2 }).run();
              else if (v === 'h3') chain.toggleHeading({ level: 3 }).run();
            }}
            getPopupContainer={() => document.body}
          />

          <Select
            size="small"
            style={{ width: 130 }}
            placeholder="字体"
            allowClear
            value={fontFamily}
            options={FONT_OPTIONS}
            onMouseDown={(e) => e.preventDefault()}
            onChange={(v) => {
              if (!v) editor.chain().focus().unsetFontFamily().run();
              else editor.chain().focus().setFontFamily(v).run();
            }}
            getPopupContainer={() => document.body}
          />

          <Select
            size="small"
            style={{ width: 72 }}
            placeholder="字号"
            allowClear
            value={fontSize}
            options={SIZE_OPTIONS}
            onMouseDown={(e) => e.preventDefault()}
            onChange={(v) => {
              if (!v) editor.chain().focus().unsetFontSize().run();
              else editor.chain().focus().setFontSize(v).run();
            }}
            getPopupContainer={() => document.body}
          />

          <Divider type="vertical" />

          <ToolbarButton
            title="加粗"
            active={editor.isActive('bold')}
            onClick={() => editor.chain().focus().toggleBold().run()}
          >
            <BoldOutlined />
          </ToolbarButton>
          <ToolbarButton
            title="斜体"
            active={editor.isActive('italic')}
            onClick={() => editor.chain().focus().toggleItalic().run()}
          >
            <ItalicOutlined />
          </ToolbarButton>
          <ToolbarButton
            title="下划线"
            active={editor.isActive('underline')}
            onClick={() => editor.chain().focus().toggleUnderline().run()}
          >
            <UnderlineOutlined />
          </ToolbarButton>

          <Divider type="vertical" />

          <ToolbarButton
            title="左对齐"
            active={editor.isActive({ textAlign: 'left' })}
            onClick={() => editor.chain().focus().setTextAlign('left').run()}
          >
            <AlignLeftOutlined />
          </ToolbarButton>
          <ToolbarButton
            title="居中"
            active={editor.isActive({ textAlign: 'center' })}
            onClick={() => editor.chain().focus().setTextAlign('center').run()}
          >
            <AlignCenterOutlined />
          </ToolbarButton>
          <ToolbarButton
            title="右对齐"
            active={editor.isActive({ textAlign: 'right' })}
            onClick={() => editor.chain().focus().setTextAlign('right').run()}
          >
            <AlignRightOutlined />
          </ToolbarButton>

          <Divider type="vertical" />

          <ToolbarButton
            title="无序列表"
            active={editor.isActive('bulletList')}
            onClick={() => editor.chain().focus().toggleBulletList().run()}
          >
            <UnorderedListOutlined />
          </ToolbarButton>
          <ToolbarButton
            title="有序列表"
            active={editor.isActive('orderedList')}
            onClick={() => editor.chain().focus().toggleOrderedList().run()}
          >
            <OrderedListOutlined />
          </ToolbarButton>
        </Space>
      </div>

      <div className="doc-editor-surface">
        <EditorContent editor={editor} />
      </div>
    </div>
  );
}
