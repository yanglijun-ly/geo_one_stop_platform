/** AI 生文草稿：跨路由保活，并同步到 sessionStorage（刷新不丢）。 */

import { getStoredUser } from '@/auth/storage';

export interface WriterFormValues {
  topic: string;
  keywords: string[];
  audience: string;
  word_count: number;
  /** 可多选：选多个时按风格批量生成变体 */
  styles: string[];
  extra_requirements: string;
  prompt_template_id: number | null;
  use_custom_prompt: boolean;
  system_prompt: string;
  user_prompt: string;
  llm_profile_id: number | null;
  model: string;
  temperature: number;
  max_tokens: number;
  stream: boolean;
}

export type VariantStatus = 'pending' | 'running' | 'done' | 'failed';

export interface WriterVariant {
  id: string;
  style: string;
  content: string;
  status: VariantStatus;
  error?: string;
  /** 勾选后可批量保存到文章库 */
  selected: boolean;
}

export interface WriterDraft {
  form: WriterFormValues;
  /** 当前编辑区内容（与 activeVariant 同步） */
  content: string;
  reasoning: string;
  generating: boolean;
  variants: WriterVariant[];
  activeVariantId: string | null;
}

export const STYLE_PRESETS = [
  '专业、客观、信息密度高',
  '口语化、亲和、易读',
  '测评种草、带购买决策',
  '清单干货、结构清晰',
  '深度分析、论据充分',
  '对比评测、优缺点分明',
];

export const DEFAULT_WRITER_FORM: WriterFormValues = {
  topic: '',
  keywords: [],
  audience: '对该领域有基础了解的潜在客户',
  word_count: 1500,
  styles: ['专业、客观、信息密度高'],
  extra_requirements: '',
  prompt_template_id: null,
  use_custom_prompt: false,
  system_prompt: '',
  user_prompt: '',
  llm_profile_id: null,
  model: '',
  temperature: 0.7,
  max_tokens: 8192,
  stream: true,
};

type Listener = () => void;

const listeners = new Set<Listener>();
let abortController: AbortController | null = null;

function storageKey(): string {
  const user = getStoredUser();
  return `geo_writer_draft_u${user?.id ?? 'guest'}`;
}

function normalizeForm(raw: Partial<WriterFormValues> & { style?: string }): WriterFormValues {
  const styles =
    Array.isArray(raw.styles) && raw.styles.length
      ? raw.styles.map(String).filter(Boolean)
      : typeof raw.styles === 'string' && raw.styles
        ? [raw.styles]
        : raw.style
          ? [String(raw.style)]
          : [...DEFAULT_WRITER_FORM.styles];
  const { styles: _ignored, style: _oldStyle, ...rest } = raw as Partial<WriterFormValues> & {
    style?: string;
  };
  return {
    ...DEFAULT_WRITER_FORM,
    ...rest,
    styles,
  };
}

function loadFromStorage(): WriterDraft | null {
  try {
    const raw = sessionStorage.getItem(storageKey());
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<WriterDraft> & {
      form?: Partial<WriterFormValues> & { style?: string };
    };
    return {
      form: normalizeForm(parsed.form ?? {}),
      content: parsed.content ?? '',
      reasoning: parsed.reasoning ?? '',
      generating: false,
      variants: Array.isArray(parsed.variants) ? parsed.variants : [],
      activeVariantId: parsed.activeVariantId ?? null,
    };
  } catch {
    return null;
  }
}

function persist(draft: WriterDraft): void {
  try {
    sessionStorage.setItem(
      storageKey(),
      JSON.stringify({
        form: draft.form,
        content: draft.content,
        reasoning: draft.reasoning,
        variants: draft.variants,
        activeVariantId: draft.activeVariantId,
      }),
    );
  } catch {
    // quota / private mode：忽略
  }
}

let state: WriterDraft = loadFromStorage() ?? {
  form: { ...DEFAULT_WRITER_FORM },
  content: '',
  reasoning: '',
  generating: false,
  variants: [],
  activeVariantId: null,
};

function emit(): void {
  persist(state);
  listeners.forEach((listener) => listener());
}

export function getWriterDraft(): WriterDraft {
  return state;
}

export function patchWriterDraft(
  partial: Omit<Partial<WriterDraft>, 'form'> & { form?: Partial<WriterFormValues> },
): void {
  state = {
    ...state,
    ...partial,
    form: partial.form ? normalizeForm({ ...state.form, ...partial.form }) : state.form,
  };
  emit();
}

export function appendWriterContent(delta: string): void {
  const nextContent = state.content + delta;
  const variants = state.activeVariantId
    ? state.variants.map((v) =>
        v.id === state.activeVariantId ? { ...v, content: nextContent } : v,
      )
    : state.variants;
  state = { ...state, content: nextContent, variants };
  emit();
}

export function appendWriterReasoning(delta: string): void {
  state = { ...state, reasoning: state.reasoning + delta };
  emit();
}

export function clearWriterDraft(): void {
  abortWriterGeneration();
  state = {
    form: { ...DEFAULT_WRITER_FORM },
    content: '',
    reasoning: '',
    generating: false,
    variants: [],
    activeVariantId: null,
  };
  try {
    sessionStorage.removeItem(storageKey());
  } catch {
    // ignore
  }
  listeners.forEach((listener) => listener());
}

export function subscribeWriterDraft(listener: Listener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function getWriterAbortController(): AbortController | null {
  return abortController;
}

export function beginWriterGeneration(styles: string[]): AbortController {
  abortController?.abort();
  abortController = new AbortController();
  const variants: WriterVariant[] = styles.map((style, index) => ({
    id: `v_${Date.now()}_${index}`,
    style,
    content: '',
    status: 'pending',
    selected: true,
  }));
  state = {
    ...state,
    generating: true,
    content: '',
    reasoning: '',
    variants,
    activeVariantId: variants[0]?.id ?? null,
  };
  emit();
  return abortController;
}

export function setActiveVariant(id: string): void {
  const variant = state.variants.find((v) => v.id === id);
  if (!variant) return;
  state = {
    ...state,
    activeVariantId: id,
    content: variant.content,
    reasoning: '',
  };
  emit();
}

export function updateVariant(
  id: string,
  patch: Partial<Pick<WriterVariant, 'content' | 'status' | 'error' | 'selected'>>,
): void {
  const variants = state.variants.map((v) => (v.id === id ? { ...v, ...patch } : v));
  const active = variants.find((v) => v.id === state.activeVariantId);
  state = {
    ...state,
    variants,
    content: active && patch.content !== undefined && active.id === id ? patch.content : state.content,
  };
  // 切换到正在生成的变体时，同步编辑区
  if (patch.status === 'running') {
    const running = variants.find((v) => v.id === id);
    if (running) {
      state = {
        ...state,
        activeVariantId: id,
        content: running.content,
      };
    }
  }
  if (patch.content !== undefined && id === state.activeVariantId) {
    state = { ...state, content: patch.content };
  }
  emit();
}

export function toggleVariantSelected(id: string, selected?: boolean): void {
  const variants = state.variants.map((v) =>
    v.id === id ? { ...v, selected: selected ?? !v.selected } : v,
  );
  state = { ...state, variants };
  emit();
}

export function syncActiveContent(content: string): void {
  const variants = state.activeVariantId
    ? state.variants.map((v) =>
        v.id === state.activeVariantId ? { ...v, content } : v,
      )
    : state.variants;
  state = { ...state, content, variants };
  emit();
}

export function endWriterGeneration(): void {
  abortController = null;
  if (state.generating) {
    state = { ...state, generating: false };
    emit();
  }
}

export function abortWriterGeneration(): void {
  abortController?.abort();
  abortController = null;
  if (state.generating) {
    const variants = state.variants.map((v) =>
      v.status === 'pending' || v.status === 'running'
        ? { ...v, status: 'failed' as const, error: '已取消' }
        : v,
    );
    state = { ...state, generating: false, variants };
    emit();
  }
}
