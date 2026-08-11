import axios from 'axios';

import { http } from './client';
import type {
  Article,
  ArticleBrief,
  ArticleVersion,
  AuthUser,
  DashboardStats,
  GenerateRequest,
  GenerateResponse,
  GeoBoardOverview,
  GeoChannelInfo,
  GeoRuntimeConfig,
  PublishedArticleLink,
  PublishedLinkRefreshResult,
  GeoTask,
  GeoTaskBatchResult,
  GeoTaskDetail,
  GeoTaskRun,
  PublishedArticleLink,
  PublishedLinkRefreshResult,
  LLMConfig,
  LLMProfile,
  LLMTestResult,
  MediaAsset,
  MediaKind,
  OkResponse,
  PageResult,
  PlatformInfo,
  PolishResponse,
  PromptTemplate,
  PublishAccount,
  PublishPreview,
  PublishTask,
  SettingsBundle,
  TokenResponse,
} from '@/types';

export const authApi = {
  register: (payload: { email: string; password: string; display_name?: string }) =>
    http.post<TokenResponse>('/auth/register', payload).then((r) => r.data),
  login: (payload: { email: string; password: string }) =>
    http.post<TokenResponse>('/auth/login', payload).then((r) => r.data),
  me: () => http.get<AuthUser>('/auth/me').then((r) => r.data),
};

export const dashboardApi = {
  stats: () => http.get<DashboardStats>('/dashboard/stats').then((r) => r.data),
};

export const articleApi = {
  list: (params: {
    page?: number;
    page_size?: number;
    keyword?: string;
    status?: string;
  }) =>
    http
      .get<PageResult<ArticleBrief>>('/articles', { params })
      .then((r) => r.data),
  get: (id: number) => http.get<Article>(`/articles/${id}`).then((r) => r.data),
  create: (payload: Partial<Article>) =>
    http.post<Article>('/articles', payload).then((r) => r.data),
  importDocx: (file: File) => {
    const form = new FormData();
    form.append('file', file);
    return http
      .post<Article>('/articles/import-docx', form, {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 120_000,
      })
      .then((r) => r.data);
  },
  renderDocx: async (payload: { content: string; title?: string }) => {
    const res = await http.post<Blob>('/articles/render-docx', payload, {
      responseType: 'blob',
      timeout: 60_000,
    });
    const blob = res.data;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${(payload.title || 'article').replace(/[\\/:*?"<>|]+/g, '_')}.docx`;
    a.click();
    URL.revokeObjectURL(url);
  },
  exportDocx: async (id: number, title?: string) => {
    const res = await http.get<Blob>(`/articles/${id}/export-docx`, {
      responseType: 'blob',
      timeout: 60_000,
    });
    const blob = res.data;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${(title || `article_${id}`).replace(/[\\/:*?"<>|]+/g, '_')}.docx`;
    a.click();
    URL.revokeObjectURL(url);
  },
  update: (id: number, payload: Partial<Article> & { save_version?: boolean; version_note?: string }) =>
    http.patch<Article>(`/articles/${id}`, payload).then((r) => r.data),
  remove: (id: number) =>
    http.delete<OkResponse>(`/articles/${id}`).then((r) => r.data),
  generate: (payload: GenerateRequest, signal?: AbortSignal) =>
    http
      .post<GenerateResponse>('/articles/generate', payload, { signal })
      .then((r) => r.data),
  polish: (
    id: number,
    payload: {
      instruction: string;
      selection?: string | null;
      llm_profile_id?: number | null;
    },
  ) => http.post<PolishResponse>(`/articles/${id}/polish`, payload).then((r) => r.data),
  versions: (id: number) =>
    http.get<ArticleVersion[]>(`/articles/${id}/versions`).then((r) => r.data),
  restore: (id: number, versionId: number) =>
    http
      .post<Article>(`/articles/${id}/versions/${versionId}/restore`)
      .then((r) => r.data),
};

export const promptApi = {
  list: (scene?: string) =>
    http
      .get<PromptTemplate[]>('/prompts', { params: scene ? { scene } : {} })
      .then((r) => r.data),
  create: (payload: Partial<PromptTemplate>) =>
    http.post<PromptTemplate>('/prompts', payload).then((r) => r.data),
  update: (id: number, payload: Partial<PromptTemplate>) =>
    http.patch<PromptTemplate>(`/prompts/${id}`, payload).then((r) => r.data),
  duplicate: (id: number) =>
    http.post<PromptTemplate>(`/prompts/${id}/duplicate`).then((r) => r.data),
  remove: (id: number) =>
    http.delete<OkResponse>(`/prompts/${id}`).then((r) => r.data),
};

export const publishApi = {
  platforms: () =>
    http.get<PlatformInfo[]>('/publish/platforms').then((r) => r.data),
  accounts: (platform?: string) =>
    http
      .get<PublishAccount[]>('/publish/accounts', {
        params: platform ? { platform } : {},
      })
      .then((r) => r.data),
  createAccount: (payload: Partial<PublishAccount>) =>
    http.post<PublishAccount>('/publish/accounts', payload).then((r) => r.data),
  updateAccount: (id: number, payload: Partial<PublishAccount>) =>
    http
      .patch<PublishAccount>(`/publish/accounts/${id}`, payload)
      .then((r) => r.data),
  removeAccount: (id: number) =>
    http.delete<OkResponse>(`/publish/accounts/${id}`).then((r) => r.data),
  checkAccount: (id: number) =>
    http.post<OkResponse>(`/publish/accounts/${id}/check`, undefined, { timeout: 120_000 })
      .then((r) => r.data),
  // 会一直等到用户在弹出的浏览器里完成登录，后端上限 5 分钟
  loginAccount: (id: number) =>
    http
      .post<OkResponse>(`/publish/accounts/${id}/login`, undefined, { timeout: 330_000 })
      .then((r) => r.data),
  logoutAccount: (id: number) =>
    http.post<OkResponse>(`/publish/accounts/${id}/logout`).then((r) => r.data),
  preview: (articleId: number, platform: string, payload: Record<string, unknown> = {}) =>
    http
      .post<PublishPreview>('/publish/preview', payload, {
        params: { article_id: articleId, platform },
      })
      .then((r) => r.data),
  dispatch: (payload: {
    article_id: number;
    targets: { platform: string; account_id?: number | null; payload?: Record<string, unknown> }[];
  }) => http.post<PublishTask[]>('/publish/dispatch', payload).then((r) => r.data),
  tasks: (params: { page?: number; page_size?: number; article_id?: number; status?: string }) =>
    http
      .get<PageResult<PublishTask>>('/publish/tasks', { params })
      .then((r) => r.data),
  retry: (id: number) =>
    http.post<PublishTask>(`/publish/tasks/${id}/retry`).then((r) => r.data),
  openResult: (id: number) =>
    http
      .post<OkResponse>(`/publish/tasks/${id}/open-result`, undefined, { timeout: 30_000 })
      .then((r) => r.data),
  removeTask: (id: number) =>
    http.delete<OkResponse>(`/publish/tasks/${id}`).then((r) => r.data),
};

export const geoApi = {
  channels: () => http.get<GeoChannelInfo[]>('/geo/channels').then((r) => r.data),
  updateChannel: (channel: string, payload: { enabled?: boolean; overrides?: Record<string, unknown> }) =>
    http.patch<OkResponse>(`/geo/channels/${channel}`, payload).then((r) => r.data),
  // 弹出浏览器等用户扫码，后端最长阻塞 5 分钟；窗口被手动关闭时
  // 还会追加一次无头复核，所以超时要比 5 分钟再宽裕些
  login: (channel: string) =>
    http
      .post<OkResponse>(`/geo/channels/${channel}/login`, null, { timeout: 420_000 })
      .then((r) => r.data),
  check: (channel: string) =>
    http
      .post<OkResponse>(`/geo/channels/${channel}/check`, null, { timeout: 120_000 })
      .then((r) => r.data),
  logout: (channel: string) =>
    http.post<OkResponse>(`/geo/channels/${channel}/logout`).then((r) => r.data),
  reload: () => http.post<OkResponse>('/geo/channels/reload').then((r) => r.data),
  createTask: (payload: {
    name?: string;
    questions: string[];
    channels: string[];
    target_brands: string[];
    run_now?: boolean;
  }) => http.post<GeoTask>('/geo/tasks', payload).then((r) => r.data),
  tasks: (params: { page?: number; page_size?: number; status?: string }) =>
    http.get<PageResult<GeoTask>>('/geo/tasks', { params }).then((r) => r.data),
  task: (id: number) =>
    http.get<GeoTaskDetail>(`/geo/tasks/${id}`).then((r) => r.data),
  rerun: (id: number) =>
    http.post<GeoTask>(`/geo/tasks/${id}/rerun`).then((r) => r.data),
  cancel: (id: number) =>
    http.post<OkResponse>(`/geo/tasks/${id}/cancel`).then((r) => r.data),
  removeTask: (id: number) =>
    http.delete<OkResponse>(`/geo/tasks/${id}`).then((r) => r.data),
  batchRerun: (task_ids: number[]) =>
    http
      .post<GeoTaskBatchResult>('/geo/tasks/batch-rerun', { task_ids })
      .then((r) => r.data),
  batchDelete: (task_ids: number[]) =>
    http
      .post<GeoTaskBatchResult>('/geo/tasks/batch-delete', { task_ids })
      .then((r) => r.data),
  board: (brand?: string) =>
    http
      .get<GeoBoardOverview>('/geo/board', { params: brand ? { brand } : undefined })
      .then((r) => r.data),
  taskRuns: (id: number) =>
    http.get<GeoTaskRun[]>(`/geo/tasks/${id}/runs`).then((r) => r.data),
  publishedLinks: () =>
    http.get<PublishedArticleLink[]>('/geo/published-links').then((r) => r.data),
  addPublishedLink: (payload: {
    url: string;
    title?: string;
    platform?: string;
    account_id?: number | null;
  }) =>
    http
      .post<PublishedArticleLink>('/geo/published-links', payload)
      .then((r) => r.data),
  removePublishedLink: (id: number) =>
    http.delete<OkResponse>(`/geo/published-links/${id}`).then((r) => r.data),
  batchRemovePublishedLinks: async (link_ids: number[]) => {
    try {
      return await http
        .post<GeoTaskBatchResult>(
          '/geo/published-links/batch-delete',
          { link_ids },
          { skipErrorToast: true },
        )
        .then((r) => r.data);
    } catch (error) {
      const status = axios.isAxiosError(error) ? error.response?.status : undefined;
      if (status !== 404 && status !== 405) {
        throw error;
      }
      let ok = 0;
      let failed = 0;
      for (const id of link_ids) {
        try {
          await http.delete<OkResponse>(`/geo/published-links/${id}`);
          ok += 1;
        } catch {
          failed += 1;
        }
      }
      return {
        ok,
        failed,
        message: `已删除 ${ok} 条，失败 ${failed} 条`,
      };
    }
  },
  openPublishedLink: (id: number) =>
    http
      .post<OkResponse>(`/geo/published-links/${id}/open`, null, { timeout: 30_000 })
      .then((r) => r.data),
  openPublishedLinkUrl: (payload: {
    url: string;
    account_id?: number | null;
    platform?: string;
  }) =>
    http
      .post<OkResponse>('/geo/published-links/open', payload, { timeout: 30_000 })
      .then((r) => r.data),
  openGeoAnswer: (answerId: number) =>
    http
      .post<OkResponse>(`/geo/answers/${answerId}/open`, null, { timeout: 30_000 })
      .then((r) => r.data),
  refreshPublishedLinks: () =>
    http
      .post<PublishedLinkRefreshResult>('/geo/published-links/refresh', null, {
        timeout: 600_000,
      })
      .then((r) => r.data),
};

export const settingApi = {
  get: () => http.get<SettingsBundle>('/settings').then((r) => r.data),
  saveGeoRuntime: (payload: GeoRuntimeConfig) =>
    http.put<GeoRuntimeConfig>('/settings/geo-runtime', payload).then((r) => r.data),
  getWriterStyles: () =>
    http.get<{ custom: string[] }>('/settings/writer-styles').then((r) => r.data),
  saveWriterStyles: (payload: { custom: string[] }) =>
    http
      .put<{ custom: string[] }>('/settings/writer-styles', payload)
      .then((r) => r.data),
};

export const mediaApi = {
  list: (kind?: MediaKind) =>
    http
      .get<MediaAsset[]>('/media', { params: kind ? { kind } : {} })
      .then((r) => r.data),
  upload: (file: File, kind: MediaKind, extra?: { name?: string; remark?: string }) => {
    const form = new FormData();
    form.append('file', file);
    form.append('kind', kind);
    if (extra?.name) form.append('name', extra.name);
    if (extra?.remark) form.append('remark', extra.remark);
    return http
      .post<MediaAsset>('/media/upload', form, {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 120_000,
      })
      .then((r) => r.data);
  },
  update: (id: number, payload: { name?: string; remark?: string }) =>
    http.patch<MediaAsset>(`/media/${id}`, payload).then((r) => r.data),
  remove: (id: number) =>
    http.delete<OkResponse>(`/media/${id}`).then((r) => r.data),
  illustrate: (payload: {
    content: string;
    count: number;
    asset_ids?: number[];
    replace_existing?: boolean;
  }) =>
    http
      .post<{ content: string; inserted: number }>('/media/illustrate', payload)
      .then((r) => r.data),
};

export const llmProfileApi = {
  list: () => http.get<LLMProfile[]>('/settings/llm-profiles').then((r) => r.data),
  create: (payload: Partial<LLMProfile>) =>
    http.post<LLMProfile>('/settings/llm-profiles', payload).then((r) => r.data),
  update: (id: number, payload: Partial<LLMProfile>) =>
    http.patch<LLMProfile>(`/settings/llm-profiles/${id}`, payload).then((r) => r.data),
  setDefault: (id: number) =>
    http.post<LLMProfile>(`/settings/llm-profiles/${id}/default`).then((r) => r.data),
  remove: (id: number) =>
    http.delete<OkResponse>(`/settings/llm-profiles/${id}`).then((r) => r.data),
  reveal: (id: number) =>
    http.get<LLMConfig>(`/settings/llm-profiles/${id}/reveal`).then((r) => r.data),
  test: (payload: {
    profile_id?: number | null;
    base_url?: string;
    api_key?: string;
    model?: string;
  }) =>
    http
      .post<LLMTestResult>('/settings/llm-profiles/test', payload, { timeout: 90_000 })
      .then((r) => r.data),
};
