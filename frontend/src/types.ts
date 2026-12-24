export interface Channel {
  id: string;
  telegram_id: number;
  username: string | null;
  title: string;
  channel_type: string;
  created_at: string;
}

export interface Message {
  id: string;
  telegram_message_id: number;
  date: string;
  message_type: string;
  text: string | null;
  has_media: boolean;
  media_count: number;
  views: number | null;
  forwards: number | null;
  edited_at: string | null;
  reply_to_message_id: number | null;
}

export interface MessagePage {
  items: Message[];
  meta: {
    total: number;
    limit: number;
    offset: number;
    has_more: boolean;
  };
}

export interface Rubric {
  id: string;
  name: string;
  slug: string;
  description: string | null;
  priority: number;
  target_segment_id: string | null;
  is_active: boolean;
  seasonality: string | null;
  frequency_per_week: number | null;
  content_share_percent: number | null;
  created_at: string;
  updated_at: string;
}

export interface Segment {
  id: string;
  code: string;
  name: string;
  description: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface AnalysisReport {
  channel_telegram_id: number;
  channel_title: string;
  total_messages: number;
  messages_with_text: number;
  messages_without_text: number;
  messages_classified: number;
  unclassified: number;
  classified_percent: number;
  rubric_distribution: Record<string, number>;
  segment_distribution: Record<string, number>;
  classification_method: string;
  warnings: string[];
  analyzed_at: string;
}

export interface BrandVoiceExample {
  id: string;
  profile_id: string;
  telegram_message_id: number;
  quote: string;
  why_good: string | null;
}

export interface BrandVoiceProfile {
  id: string;
  version: number;
  overall_character: string;
  b2c_characteristics: string | null;
  b2b_characteristics: string | null;
  selling_characteristics: string | null;
  expert_characteristics: string | null;
  undesirable_constructs: string[] | null;
  length_recommendation: string | null;
  structure_recommendation: string | null;
  emoji_usage: string | null;
  cta_frequency: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  examples: BrandVoiceExample[];
}

export interface MediaItem {
  id: string;
  channel_id: string;
  telegram_message_id: number | null;
  kind: string;
  source_type: string;
  status: string;
  rights_status: string | null;
  file_name: string | null;
  mime_type: string | null;
  size_bytes: number | null;
  width: number | null;
  height: number | null;
  sha256: string | null;
  local_path: string | null;
  author: string | null;
  source_url: string | null;
  license_name: string | null;
  license_url: string | null;
  description: string | null;
  provider: string | null;
  prompt: string | null;
  created_at: string;
  updated_at: string;
}

export interface MediaUsageDecision {
  allowed: boolean;
  reason: string;
  rights_status: string | null;
  has_file: boolean;
}

export interface MediaSearchResult {
  provider: string;
  provider_id: string;
  source_url: string;
  thumbnail_url: string | null;
  author: string | null;
  license_name: string | null;
  license_url: string | null;
  width: number | null;
  height: number | null;
  description: string | null;
}

export interface DashboardSummary {
  channel: {
    id: string;
    telegram_id: number;
    username: string | null;
    title: string;
  } | null;
  messages: {
    total: number;
    with_text: number;
    by_type: Record<string, number>;
  };
  import_stats: {
    batches: number;
    last_status: string | null;
    last_total: number | null;
    last_imported: number | null;
    last_finished_at: string | null;
  };
  analysis: {
    classified: number;
    rubrics: number;
    segments: number;
    brand_voice: boolean;
  };
  media: {
    total: number;
    copied: number;
    by_rights: Record<string, number>;
  };
  ideas: {
    total: number;
    by_status: Record<string, number>;
  };
  knowledge: {
    documents: number;
    chunks: number;
  };
  status: {
    database: string;
    hermes_enabled: boolean;
    llm_configured: boolean;
    llm_source?: "database" | "env" | null;
    llm_model?: string | null;
    auth_required: boolean;
  };
}

export interface PublicSettings {
  environment: string;
  auth_required: boolean;
  hermes_enabled: boolean;
  llm_configured: boolean;
  image_search_configured: boolean;
  image_generation_configured: boolean;
  telegram_bot_configured: boolean;
  publishing_configured: boolean;
}

export interface TelegramStatus {
  configured: boolean;
  bot_username: string | null;
  owner_configured: boolean;
  webhook_secret_configured: boolean;
  webhook_url_configured: boolean;
  bot_token_hint?: string | null;
  owner_user_id?: number | null;
  dashboard_url?: string | null;
  source?: string;
}

export interface PublishingStatus {
  configured: boolean;
  token_configured: boolean;
  channel_configured: boolean;
  token_hint?: string | null;
  channel?: string | null;
  source?: string;
}

export interface PublishJob {
  id: string;
  post_id: string;
  approval_id: string | null;
  channel_id: string;
  telegram_target: string | null;
  content_hash: string;
  status: string;
  attempt: number;
  telegram_message_id: number | null;
  response: Record<string, unknown> | null;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

export interface DailyPublish {
  date: string;
  published: number;
  failed: number;
  needs_review: number;
}

export interface JobBrief {
  id: string;
  post_id: string;
  post_title: string | null;
  telegram_target: string | null;
  started_at: string | null;
  status: string;
  error: string | null;
  created_at: string;
}

export interface AnalyticsOverview {
  generated_at: string;
  channel_title: string | null;
  posts: { total: number; by_status: Record<string, number> };
  publishing: {
    jobs: number;
    by_status: Record<string, number>;
    success_rate_percent: number | null;
    needs_review: number;
    last_published_at: string | null;
    avg_approval_to_publish_seconds: number | null;
    daily: DailyPublish[];
    needs_review_jobs: JobBrief[];
  };
  approvals: { active: number; invalidated: number };
  media: { total: number; copied: number; by_rights: Record<string, number> };
  ideas: { total: number; by_status: Record<string, number> };
  knowledge: Record<string, number>;
  channel: { messages: number; with_text: number; classified: number };
  limitations: string[];
}

export interface HealthDetailed {
  status: string;
  generated_at: string;
  version: string;
  components: Record<string, Record<string, unknown>>;
  jobs: Record<string, number>;
  attention: boolean;
}

export interface HermesHealth {
  ok: boolean;
  status: string;
  detail: string | null;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export interface User {
  id: string;
  email: string;
  display_name: string;
  is_active: boolean;
  telegram_user_id: number | null;
  roles: string[];
  created_at: string;
}

export interface AuditLog {
  id: string;
  user_id: string | null;
  action: string;
  entity: string | null;
  entity_id: string | null;
  detail: Record<string, unknown> | null;
  ip: string | null;
  created_at: string;
}

export interface AgentTaskResult {
  source: string;
  task_type: string;
  role: string;
  content: string;
  data: Record<string, unknown> | null;
  usage: Record<string, unknown> | null;
}

export interface PostVersion {
  id: string;
  post_id: string;
  version_number: number;
  title: string;
  content: string;
  telegram_entities: unknown[] | null;
  editor_doc: Record<string, unknown> | null;
  media_ids: string[] | null;
  content_hash: string;
  fact_check_status?: "passed" | "blocked" | null;
  fact_check_report?: {
    notes?: string;
    no_factual_claims?: boolean;
    source_urls?: string[];
  } | null;
  fact_check_advice?: {
    status: string;
    findings: { claim: string; status: string; source?: string | null;
      reason?: string | null; recommendation?: string | null }[];
    verdict: string;
  } | null;
  fact_checked_by_id?: string | null;
  fact_checked_at?: string | null;
  created_by_id: string | null;
  created_at: string;
}

export interface Approval {
  id: string;
  post_id: string;
  post_version_id: string;
  approved_by_id: string;
  approved_at: string;
  content_hash: string;
  channel_id: string;
  telegram_target: string | null;
  scheduled_at: string | null;
  status: string;
  invalidated_reason: string | null;
  invalidated_at: string | null;
}

export interface RevisionReworkJob {
  id: string;
  revision_id: string;
  version_id: string;
  status: string;
  error: string | null;
  attempts: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface Post {
  id: string;
  channel_id: string;
  rubric_id: string | null;
  segment_id: string | null;
  title: string;
  status: string;
  scheduled_at: string | null;
  revision_comment: string | null;
  revision_requested_at: string | null;
  revision_requested_by_id: string | null;
  revision_round: number;
  created_by_id: string | null;
  created_at: string;
  updated_at: string;
  current_version: PostVersion | null;
  approval: Approval | null;
  fact_check_required?: boolean;
  rework_job?: RevisionReworkJob | null;
}

export interface PostRevision {
  id: string;
  post_id: string;
  post_version_id: string;
  requested_by_id: string | null;
  comment: string | null;
  status: string;
  created_at: string;
  addressed_at: string | null;
  addressed_version_id: string | null;
}

export interface PublishCheck {
  post_id: string;
  allowed: boolean;
  reason: string;
}


// --- AI-провайдеры (§9) ---------------------------------------------------

export interface ModelConfigOut {
  id: string;
  name: string;
  provider: string;
  model: string;
  base_url: string | null;
  purpose: string;
  priority: number;
  enabled: boolean;
  max_tokens: number;
  temperature: number;
  timeout_seconds: number;
  input_cost_per_1k: number | null;
  output_cost_per_1k: number | null;
  notes: string | null;
  has_api_key: boolean;
  api_key_hint: string | null;
  created_at: string;
  updated_at: string;
}

export interface ModelTestResult {
  ok: boolean;
  provider: string;
  model: string;
  status_code: number | null;
  latency_ms: number;
  detail: string;
  uses_env_key: boolean;
}

export interface ImageSearchStatus {
  configured: boolean;
  provider: string | null;
  provider_label: string | null;
  api_key_hint: string | null;
  source: string;
}

export interface ImageGenerationStatus {
  configured: boolean;
  provider: string | null;
  base_url: string | null;
  model: string | null;
  api_key_hint: string | null;
  source: string;
}

export interface LlmStatus {
  configured: boolean;
  source: string;
  purposes: Record<string, string>;
}

export interface ProvidersStatus {
  image_search: ImageSearchStatus;
  image_generation: ImageGenerationStatus;
  llm: LlmStatus;
  available_image_search_providers: Record<string, string>;
}

export interface ProviderTestOut {
  ok: boolean;
  detail: string;
  status_code: number | null;
  latency_ms: number | null;
  results: number;
}

export interface ResearchSourceRef {
  id: string;
  title: string;
  url: string;
  source_type: string;
  trust_level: number;
}

export interface ResearchSource {
  id: string;
  title: string;
  url: string;
  author: string | null;
  published_at: string | null;
  accessed_at: string;
  summary: string;
  key_points: string[] | null;
  source_type: string;
  trust_level: number;
  topics: string[] | null;
  created_by_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface ResearchClaim {
  id: string;
  source_id: string;
  post_id: string | null;
  text: string;
  claim_type: string;
  verified: boolean;
  verified_by_id: string | null;
  verified_at: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
  source?: ResearchSourceRef | null;
}

export interface KnowledgeDocument {
  id: string;
  title: string;
  source_type: string;
  source_ref: string | null;
  content: string;
  doc_metadata: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export interface KnowledgeHit {
  chunk_id: string;
  document_id: string;
  document_title: string;
  content: string;
  distance: number;
}

export interface ContentIdea {
  id: string;
  channel_id: string;
  title: string;
  description: string;
  goal: string | null;
  format: string | null;
  suggested_date: string | null;
  information_cause: string | null;
  potential_cta: string | null;
  needs_research: boolean;
  needs_image: boolean;
  priority: number;
  status: string;
  segment_id: string | null;
  rubric_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface ModelPurposeInfo {
  purpose: string;
  description: string;
  source: string;
  model: string | null;
  host: string | null;
  chain: string[];
}

export interface ModelUsageRow {
  purpose: string | null;
  model: string | null;
  calls: number;
  total_tokens: number;
  total_cost: number;
}

export interface ModelUsageSummary {
  period_days: number;
  calls: number;
  errors: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_cost: number;
  avg_latency_ms: number | null;
  currency: string;
  by_model: ModelUsageRow[];
}

export interface AgentRoleInfo {
  code: string;
  title: string;
  allowed_without_hermes: boolean;
}

export interface ContentPlanItem {
  id: string;
  channel_id: string;
  planned_date: string;
  title: string;
  description: string | null;
  rubric_id: string | null;
  segment_id: string | null;
  status: string;
  post_id: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface RubricShareRow {
  rubric_id: string | null;
  name: string | null;
  target_percent: number | null;
  planned: number;
  planned_percent: number;
  published: number;
  published_percent: number;
}

export interface ContentPlanProportions {
  channel_id: string;
  days: number;
  planned_total: number;
  published_total: number;
  rows: RubricShareRow[];
}
