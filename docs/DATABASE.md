# DATABASE — MANU AI

Структура сгенерирована из работающей PostgreSQL 16 + pgvector (`manu-postgres`)
после `alembic upgrade head` (ревизия `e1b7c4a92d05`).

Таблиц: **27**. Все даты — UTC, первичные ключи — UUID.
Схема меняется только через Alembic (`backend/alembic/versions`).

## Таблицы

| Таблица | Строк сейчас | Колонок |
| --- | --- | --- |
| `alembic_version` | 1 | 1 |
| `app_settings` | 0 | 4 |
| `approvals` | 0 | 11 |
| `audience_segments` | 0 | 7 |
| `audit_logs` | 14 | 8 |
| `brand_voice_examples` | 0 | 5 |
| `brand_voice_profiles` | 0 | 16 |
| `channels` | 0 | 7 |
| `content_ideas` | 0 | 18 |
| `import_batches` | 0 | 17 |
| `imported_messages` | 0 | 16 |
| `knowledge_chunks` | 0 | 6 |
| `knowledge_documents` | 0 | 8 |
| `media_assets` | 0 | 29 |
| `message_themes` | 0 | 10 |
| `model_calls` | 6 | 17 |
| `model_configs` | 0 | 19 |
| `post_versions` | 0 | 11 |
| `posts` | 0 | 10 |
| `publish_jobs` | 0 | 15 |
| `research_claims` | 0 | 11 |
| `research_sources` | 0 | 14 |
| `roles` | 3 | 5 |
| `rubrics` | 0 | 12 |
| `telegram_approval_messages` | 0 | 11 |
| `user_roles` | 1 | 3 |
| `users` | 1 | 8 |

## Колонки

### `alembic_version`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `version_num` | character varying | нет |

### `app_settings`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `key` | character varying | нет |
| `value` | text | да |
| `is_secret` | boolean | нет |
| `updated_at` | timestamp with time zone | нет |

### `approvals`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `post_id` | uuid | нет |
| `post_version_id` | uuid | нет |
| `approved_by_id` | uuid | нет |
| `approved_at` | timestamp with time zone | нет |
| `content_hash` | character varying | нет |
| `channel_id` | uuid | нет |
| `scheduled_at` | timestamp with time zone | да |
| `status` | character varying | нет |
| `invalidated_reason` | text | да |
| `invalidated_at` | timestamp with time zone | да |

### `audience_segments`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `code` | character varying | нет |
| `name` | character varying | нет |
| `description` | text | да |
| `is_active` | boolean | нет |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |

### `audit_logs`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `user_id` | uuid | да |
| `action` | character varying | нет |
| `entity` | character varying | да |
| `entity_id` | character varying | да |
| `detail` | jsonb | да |
| `ip` | character varying | да |
| `created_at` | timestamp with time zone | нет |

### `brand_voice_examples`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `profile_id` | uuid | нет |
| `telegram_message_id` | bigint | нет |
| `quote` | text | нет |
| `why_good` | text | да |

### `brand_voice_profiles`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `version` | integer | нет |
| `overall_character` | text | нет |
| `b2c_characteristics` | text | да |
| `b2b_characteristics` | text | да |
| `selling_characteristics` | text | да |
| `expert_characteristics` | text | да |
| `undesirable_constructs` | jsonb | да |
| `length_recommendation` | text | да |
| `structure_recommendation` | text | да |
| `emoji_usage` | text | да |
| `cta_frequency` | text | да |
| `is_active` | boolean | нет |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |
| `channel_id` | uuid | нет |

### `channels`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `telegram_id` | bigint | нет |
| `username` | character varying | да |
| `title` | text | нет |
| `channel_type` | character varying | нет |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |

### `content_ideas`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `title` | character varying | нет |
| `description` | text | нет |
| `goal` | text | да |
| `format` | character varying | да |
| `suggested_date` | timestamp with time zone | да |
| `information_cause` | text | да |
| `potential_cta` | text | да |
| `needs_research` | boolean | нет |
| `needs_image` | boolean | нет |
| `priority` | integer | нет |
| `status` | character varying | нет |
| `source_message_id` | bigint | да |
| `segment_id` | uuid | да |
| `rubric_id` | uuid | да |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |
| `channel_id` | uuid | нет |

### `import_batches`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `channel_id` | uuid | нет |
| `source_path` | text | нет |
| `source_sha256` | character varying | нет |
| `source_size_bytes` | bigint | нет |
| `status` | character varying | нет |
| `total_messages` | integer | нет |
| `imported_messages` | integer | нет |
| `skipped_duplicates` | integer | нет |
| `error_count` | integer | нет |
| `media_referenced` | integer | нет |
| `report` | jsonb | да |
| `error` | text | да |
| `started_at` | timestamp with time zone | да |
| `finished_at` | timestamp with time zone | да |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |

### `imported_messages`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `channel_id` | uuid | нет |
| `import_batch_id` | uuid | да |
| `telegram_message_id` | bigint | нет |
| `date` | timestamp with time zone | нет |
| `message_type` | character varying | нет |
| `text` | text | да |
| `raw` | jsonb | да |
| `has_media` | boolean | нет |
| `media_count` | integer | нет |
| `reply_to_message_id` | bigint | да |
| `edited_at` | timestamp with time zone | да |
| `views` | bigint | да |
| `forwards` | bigint | да |
| `reactions` | jsonb | да |
| `imported_at` | timestamp with time zone | нет |

### `knowledge_chunks`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `document_id` | uuid | нет |
| `chunk_index` | integer | нет |
| `content` | text | нет |
| `embedding` | USER-DEFINED | да |
| `doc_metadata` | jsonb | да |

### `knowledge_documents`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `title` | character varying | нет |
| `source_type` | character varying | нет |
| `source_ref` | character varying | да |
| `content` | text | нет |
| `doc_metadata` | jsonb | да |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |

### `media_assets`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `channel_id` | uuid | нет |
| `message_id` | uuid | да |
| `identity` | character varying | нет |
| `telegram_message_id` | bigint | да |
| `kind` | character varying | нет |
| `source_path` | text | да |
| `file_name` | character varying | да |
| `mime_type` | character varying | да |
| `size_bytes` | bigint | да |
| `width` | integer | да |
| `height` | integer | да |
| `sha256` | character varying | да |
| `local_path` | text | да |
| `status` | character varying | нет |
| `license_info` | jsonb | да |
| `rights_status` | character varying | да |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |
| `source_type` | character varying | нет |
| `provider` | character varying | да |
| `prompt` | text | да |
| `author` | character varying | да |
| `source_url` | text | да |
| `license_name` | character varying | да |
| `license_url` | text | да |
| `description` | text | да |
| `rights_notes` | text | да |
| `is_active` | boolean | нет |

### `message_themes`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `channel_id` | uuid | нет |
| `imported_message_id` | uuid | нет |
| `rubric_id` | uuid | да |
| `segment_id` | uuid | да |
| `confidence` | numeric | нет |
| `source_ref` | character varying | нет |
| `keywords_matched` | jsonb | да |
| `classification_method` | character varying | нет |
| `classified_at` | timestamp with time zone | нет |

### `model_calls`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `model_config_id` | uuid | да |
| `purpose` | character varying | нет |
| `provider` | character varying | да |
| `model` | character varying | да |
| `operation` | character varying | нет |
| `status` | character varying | нет |
| `prompt_tokens` | integer | да |
| `completion_tokens` | integer | да |
| `total_tokens` | integer | да |
| `input_cost` | numeric | да |
| `output_cost` | numeric | да |
| `total_cost` | numeric | да |
| `currency` | character varying | нет |
| `latency_ms` | integer | да |
| `error` | character varying | да |
| `created_at` | timestamp with time zone | нет |

### `model_configs`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `name` | character varying | нет |
| `provider` | character varying | нет |
| `model` | character varying | нет |
| `base_url` | character varying | да |
| `api_key_ciphertext` | text | да |
| `api_key_hint` | character varying | да |
| `purpose` | character varying | нет |
| `priority` | integer | нет |
| `enabled` | boolean | нет |
| `max_tokens` | integer | нет |
| `temperature` | double precision | нет |
| `timeout_seconds` | integer | нет |
| `input_cost_per_1k` | numeric | да |
| `output_cost_per_1k` | numeric | да |
| `notes` | text | да |
| `created_by_id` | uuid | да |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |

### `post_versions`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `post_id` | uuid | нет |
| `version_number` | integer | нет |
| `title` | character varying | нет |
| `content` | text | нет |
| `telegram_entities` | jsonb | да |
| `media_ids` | jsonb | да |
| `content_hash` | character varying | нет |
| `created_by_id` | uuid | да |
| `created_at` | timestamp with time zone | нет |
| `editor_doc` | jsonb | да |

### `posts`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `channel_id` | uuid | нет |
| `rubric_id` | uuid | да |
| `segment_id` | uuid | да |
| `title` | character varying | нет |
| `status` | character varying | нет |
| `scheduled_at` | timestamp with time zone | да |
| `created_by_id` | uuid | да |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |

### `publish_jobs`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `post_id` | uuid | нет |
| `approval_id` | uuid | да |
| `channel_id` | uuid | нет |
| `content_hash` | character varying | нет |
| `idempotency_key` | character varying | нет |
| `status` | character varying | нет |
| `attempt` | integer | нет |
| `telegram_message_id` | bigint | да |
| `response` | jsonb | да |
| `error` | text | да |
| `started_at` | timestamp with time zone | да |
| `finished_at` | timestamp with time zone | да |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |

### `research_claims`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `source_id` | uuid | нет |
| `post_id` | uuid | да |
| `text` | text | нет |
| `claim_type` | character varying | нет |
| `verified` | boolean | нет |
| `verified_by_id` | uuid | да |
| `verified_at` | timestamp with time zone | да |
| `notes` | text | да |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |

### `research_sources`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `title` | character varying | нет |
| `url` | character varying | нет |
| `author` | character varying | да |
| `published_at` | timestamp with time zone | да |
| `accessed_at` | timestamp with time zone | нет |
| `summary` | text | нет |
| `key_points` | jsonb | да |
| `source_type` | character varying | нет |
| `trust_level` | integer | нет |
| `topics` | jsonb | да |
| `created_by_id` | uuid | да |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |

### `roles`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `code` | character varying | нет |
| `name` | character varying | нет |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |

### `rubrics`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `name` | character varying | нет |
| `slug` | character varying | нет |
| `description` | text | да |
| `priority` | integer | нет |
| `target_segment_id` | uuid | да |
| `is_active` | boolean | нет |
| `seasonality` | character varying | да |
| `frequency_per_week` | integer | да |
| `content_share_percent` | numeric | да |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |

### `telegram_approval_messages`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `post_id` | uuid | нет |
| `post_version_id` | uuid | нет |
| `chat_id` | bigint | нет |
| `message_id` | bigint | да |
| `callback_token` | character varying | нет |
| `status` | character varying | нет |
| `responded_by_user_id` | uuid | да |
| `responded_at` | timestamp with time zone | да |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |

### `user_roles`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `user_id` | uuid | нет |
| `role_id` | uuid | нет |

### `users`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `id` | uuid | нет |
| `email` | character varying | нет |
| `display_name` | character varying | нет |
| `password_hash` | character varying | да |
| `telegram_user_id` | bigint | да |
| `is_active` | boolean | нет |
| `created_at` | timestamp with time zone | нет |
| `updated_at` | timestamp with time zone | нет |
