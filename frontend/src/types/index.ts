// 与后端 app/schemas 保持一致，改后端 schema 时记得同步这里

export type TaskStatus = 'pending' | 'running' | 'success' | 'failed' | 'cancelled';
export type ArticleStatus = 'draft' | 'ready' | 'published' | 'archived';
export type PromptScene = 'article' | 'geo_analyze';
export type Sentiment = 'positive' | 'neutral' | 'negative' | 'absent';
export type MediaKind = 'illustration' | 'cover';

export interface MediaAsset {
  id: number;
  kind: MediaKind;
  url: string;
  filename: string;
  name: string;
  remark: string;
  created_at: string;
  updated_at: string;
}

export interface PageResult<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface OkResponse {
  ok: boolean;
  message: string;
}

export interface AuthUser {
  id: number;
  email: string;
  display_name: string;
  is_active: boolean;
  created_at?: string | null;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  user: AuthUser;
}

// ---------------- 提示词 ----------------
export interface PromptTemplate {
  id: number;
  name: string;
  scene: PromptScene;
  system_prompt: string;
  user_prompt: string;
  description: string;
  is_builtin: boolean;
  is_default: boolean;
  variables: string[];
  created_at: string;
  updated_at: string;
}

// ---------------- 文章 ----------------
export interface Article {
  id: number;
  title: string;
  content: string;
  summary: string;
  status: ArticleStatus;
  tags: string[];
  cover_url: string;
  prompt_template_id: number | null;
  gen_meta: Record<string, unknown>;
  word_count: number;
  created_at: string;
  updated_at: string;
}

export type ArticleBrief = Omit<Article, 'content' | 'cover_url' | 'prompt_template_id' | 'gen_meta'>;

export interface ArticleVersion {
  id: number;
  article_id: number;
  version: number;
  title: string;
  content: string;
  change_source: string;
  note: string;
  created_at: string;
}

export interface GenerateRequest {
  topic?: string;
  keywords?: string[];
  prompt_template_id?: number | null;
  system_prompt?: string | null;
  user_prompt?: string | null;
  variables?: Record<string, unknown>;
  llm_profile_id?: number | null;
  model?: string | null;
  temperature?: number;
  max_tokens?: number;
  save?: boolean;
}

export interface GenerateResponse {
  article: Article | null;
  content: string;
  gen_meta: Record<string, unknown>;
}

export interface PolishResponse {
  original: string;
  revised: string;
  is_selection: boolean;
  model: string;
  latency_ms: number;
}

// ---------------- 发文 ----------------
export interface CredentialField {
  key: string;
  label: string;
  type:
    | 'text'
    | 'password'
    | 'textarea'
    | 'select'
    | 'switch'
    | 'number'
    | 'checkboxes'
    | 'image'
    | 'datetime';
  required: boolean;
  placeholder: string;
  help_text: string;
  options: { label: string; value: string }[];
  default: unknown;
  secret: boolean;
}

export interface PlatformInfo {
  platform: string;
  name: string;
  icon: string;
  auth_mode: 'api' | 'browser' | 'mock';
  implemented: boolean;
  max_title_length: number;
  supports_markdown: boolean;
  supports_cover: boolean;
  supports_tags: boolean;
  supports_schedule: boolean;
  /** 需要在配置页点「登录」弹浏览器，而不是手填 Cookie */
  requires_browser_login: boolean;
  supports_draft: boolean;
  notes: string;
  credential_fields: CredentialField[];
  option_fields: CredentialField[];
}

export interface PublishAccount {
  id: number;
  platform: string;
  name: string;
  credentials: Record<string, unknown>;
  options: Record<string, unknown>;
  enabled: boolean;
  remark: string;
  last_checked_at: string | null;
  last_check_result: 'unknown' | 'valid' | 'invalid';
  created_at: string;
  updated_at: string;
}

export interface PublishTask {
  id: number;
  article_id: number;
  platform: string;
  account_id: number | null;
  status: TaskStatus;
  payload: Record<string, unknown>;
  result_url: string;
  result_detail: Record<string, unknown>;
  error_message: string;
  logs: { level: string; message: string }[];
  retry_count: number;
  scheduled_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

export interface PublishPreview {
  platform: string;
  title: string;
  content: string;
  warnings: string[];
}

// ---------------- GEO ----------------
export interface GeoChannelInfo {
  channel: string;
  name: string;
  entry_url: string;
  implemented: boolean;
  requires_login: boolean;
  logged_in: boolean;
  enabled: boolean;
  last_checked_at: string | null;
  last_error: string;
  overrides?: Record<string, string>;
}

export interface GeoCitation {
  url: string;
  title: string;
  source_platform: string;
  is_own?: boolean;
  matched_article_id?: number | null;
  matched_publish_task_id?: number | null;
  matched_account_id?: number | null;
  matched_platform?: string;
  matched_title?: string;
  matched_url?: string;
  channel?: string;
}

export interface GeoOwnCitationArticleStat {
  article_id: number;
  title: string;
  url: string;
  platform: string;
  account_id: number | null;
  citation_count: number;
  cited_channels: string[];
}

export interface GeoOwnCitationSummary {
  tracked_link_count: number;
  total_citations: number;
  matched_citation_count: number;
  matched_article_count: number;
  match_rate: number;
  by_article: GeoOwnCitationArticleStat[];
  by_channel: Record<string, number>;
}

export interface PublishedArticleLink {
  id: number;
  account_id: number | null;
  platform: string;
  article_id: number;
  publish_task_id: number | null;
  source: 'publish' | 'manual' | 'account_sync' | string;
  title: string;
  url: string;
  normalized_url: string;
  published_at: string | null;
  created_at: string;
}

export interface PublishedLinkRefreshResult {
  account_count: number;
  fetched: number;
  upserted: number;
  skipped_accounts: string[];
  errors: string[];
  message: string;
}

export interface GeoBrandChannelCell {
  channel: string;
  rank: number | null;
  evaluation: string;
  evaluations: string[];
  citations: GeoCitation[];
  new_chat_ok: boolean;
  answer_ids: number[];
}

export interface GeoBrandMatrixRow {
  brand: string;
  is_target: boolean;
  by_channel: Record<string, GeoBrandChannelCell>;
}

export interface GeoBrandSummary {
  brand: string;
  is_target: boolean;
  mention_count: number;
  total_answers: number;
  mention_rate: number;
  best_rank: number | null;
  avg_rank: number | null;
  avg_score?: number | null;
  sentiment_dist: Record<string, number>;
  avg_sentiment_score: number;
  rank_by_channel: Record<string, number | null>;
  highlights: string[];
}

export interface GeoReport {
  task_id: number;
  generated_at: string | null;
  brands: GeoBrandSummary[];
  brand_matrix: GeoBrandMatrixRow[];
  channel_stats: Record<string, {
    answers: number;
    primary_mentioned: number;
    primary_best_rank: number | null;
    primary_avg_rank: number | null;
  }>;
  conclusion: string;
  suggestions: string[];
  new_chat_warnings: number;
  own_citation_summary?: GeoOwnCitationSummary | null;
}

export interface GeoAnswer {
  id: number;
  task_id: number;
  channel: string;
  question: string;
  status: TaskStatus;
  answer_text: string;
  citations: GeoCitation[];
  error_message: string;
  latency_ms: number;
  new_chat_ok: boolean;
  created_at: string;
}

export interface GeoBrandMention {
  id: number;
  answer_id: number;
  channel: string;
  question: string;
  brand: string;
  is_target: boolean;
  rank: number | null;
  sentiment: Sentiment;
  sentiment_score: number;
  evaluation: string;
  evidence: string;
}

export interface GeoTask {
  id: number;
  name: string;
  questions: string[];
  channels: string[];
  target_brands: string[];
  status: TaskStatus;
  progress: number;
  error_message: string;
  report: Partial<GeoReport>;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

export interface GeoTaskDetail extends GeoTask {
  answers: GeoAnswer[];
  mentions: GeoBrandMention[];
  brand_matrix: GeoBrandMatrixRow[];
}

export interface GeoTaskBatchResult {
  ok: number;
  failed: number;
  message: string;
}

export interface GeoTaskRun {
  id: number;
  task_id: number;
  run_no: number;
  name: string;
  questions: string[];
  channels: string[];
  target_brands: string[];
  status: string;
  primary_brand: string;
  mention_rate: number | null;
  positive_ratio: number | null;
  avg_rank: number | null;
  question_avg_ranks: Record<string, number>;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

export interface GeoSeriesPoint {
  run_id: number;
  task_id: number;
  run_no: number;
  task_name: string;
  finished_at: string | null;
  primary_brand: string;
  value?: number;
  avg_rank?: number;
  avg_score?: number;
}

export interface GeoQuestionRankSeries {
  question: string;
  points: GeoSeriesPoint[];
}

export interface GeoBoardOverview {
  run_count: number;
  task_count: number;
  target_brands: string[];
  selected_brand: string;
  mention_rate: number | null;
  positive_ratio: number | null;
  avg_rank: number | null;
  mention_rate_series: GeoSeriesPoint[];
  positive_ratio_series: GeoSeriesPoint[];
  avg_rank_series: GeoSeriesPoint[];
  question_rank_series: GeoQuestionRankSeries[];
  recent_runs: GeoTaskRun[];
}

// ---------------- 配置 ----------------
export interface LLMConfig {
  base_url: string;
  api_key: string;
  model: string;
  timeout: number;
  max_retries: number;
  temperature: number;
  max_tokens: number;
  extra_headers: Record<string, string>;
}

/** 一套可用的模型配置。可以配多套，生文时选择用哪套。 */
export interface LLMProfile {
  id: number;
  name: string;
  provider: string;
  base_url: string;
  api_key: string; // 脱敏值
  model: string;
  timeout: number;
  max_retries: number;
  temperature: number;
  max_tokens: number;
  extra_headers: Record<string, string>;
  is_default: boolean;
  enabled: boolean;
  remark: string;
  last_checked_at: string | null;
  last_check_result: 'unknown' | 'valid' | 'invalid';
  last_check_message: string;
  created_at: string;
  updated_at: string;
}

export interface LLMTestResult {
  ok: boolean;
  message: string;
  latency_ms: number;
  reply: string;
}

export interface GeoRuntimeConfig {
  headless: boolean;
  concurrency: number;
  answer_timeout: number;
  idle_settle_ms: number;
  enable_web_search: boolean;
  screenshot_on_error: boolean;
  slow_mo_ms: number;
  /** GEO 分析/报告用的模型配置；空则用系统默认模型 */
  llm_profile_id?: number | null;
}

export interface SettingsBundle {
  llm_profiles: LLMProfile[];
  default_profile_id: number | null;
  geo_runtime: GeoRuntimeConfig;
}

export interface DashboardStats {
  articles: { total: number; published: number };
  publish: { accounts: number; tasks: number; success: number; failed: number };
  geo: { tasks: number; running: number };
  runner: { running_keys: string[] };
}
