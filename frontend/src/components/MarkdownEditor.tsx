import MDEditor from '@uiw/react-md-editor';
import '@uiw/react-md-editor/markdown-editor.css';
import '@uiw/react-markdown-preview/markdown.css';

interface Props {
  value: string;
  onChange: (value: string) => void;
  height?: number;
  preview?: 'live' | 'edit' | 'preview';
}

/** Markdown 编辑器。强制浅色主题，与 Antd 默认主题一致。 */
export default function MarkdownEditor({
  value,
  onChange,
  height = 560,
  preview = 'live',
}: Props) {
  return (
    <div className="md-editor-wrapper" data-color-mode="light">
      <MDEditor
        value={value}
        onChange={(next) => onChange(next ?? '')}
        height={height}
        preview={preview}
        visibleDragbar={false}
      />
    </div>
  );
}
