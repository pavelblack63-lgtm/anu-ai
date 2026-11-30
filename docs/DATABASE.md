# DATABASE — MANU AI

Структура сгенерирована из работающей PostgreSQL 16 + pgvector (`manu-postgres`)
после `alembic upgrade head` (ревизия `c8df29f34258`).

Таблиц: **22**. Все даты — UTC, первичные ключи — UUID.
Схема меняется только через Alembic (`backend/alembic/versions`).

## Таблицы

| Таблица | Строк сейчас | Колонок |
| --- | --- | --- |
| `alembic_version` | 1 | 1 |
| `approvals` | 0 | 11 |
| `audience_segments` | 0 | 7 |
| `audit_logs` | 0 | 8 |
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
| `post_versions` | 0 | 11 |
| `posts` | 0 | 10 |
| `publish_jobs` | 0 | 15 |
| `roles` | 0 | 5 |
| `rubrics` | 0 | 12 |
| `telegram_approval_messages` | 0 | 11 |
| `user_roles` | 0 | 3 |
| `users` | 0 | 8 |

## Колонки

### `alembic_version`

| Колонка | Тип | NULL |
| --- | --- | --- |
| `version_num` | character varying | нет |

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

## Ограничения (PK/UNIQUE)

```text
alembic_version|alembic_version_pkc|PRIMARY KEY (version_num)
audience_segments|audience_segments_pkey|PRIMARY KEY (id)
brand_voice_profiles|brand_voice_profiles_pkey|PRIMARY KEY (id)
channels|channels_pkey|PRIMARY KEY (id)
knowledge_documents|knowledge_documents_pkey|PRIMARY KEY (id)
roles|roles_pkey|PRIMARY KEY (id)
roles|roles_code_key|UNIQUE (code)
users|users_pkey|PRIMARY KEY (id)
brand_voice_examples|brand_voice_examples_pkey|PRIMARY KEY (id)
import_batches|import_batches_pkey|PRIMARY KEY (id)
knowledge_chunks|knowledge_chunks_pkey|PRIMARY KEY (id)
rubrics|rubrics_pkey|PRIMARY KEY (id)
user_roles|user_roles_pkey|PRIMARY KEY (id)
user_roles|uq_user_role|UNIQUE (user_id, role_id)
content_ideas|content_ideas_pkey|PRIMARY KEY (id)
imported_messages|imported_messages_pkey|PRIMARY KEY (id)
imported_messages|uq_imported_message_identity|UNIQUE (channel_id, telegram_message_id)
media_assets|media_assets_pkey|PRIMARY KEY (id)
media_assets|uq_media_asset_identity|UNIQUE (channel_id, identity)
message_themes|message_themes_pkey|PRIMARY KEY (id)
message_themes|uq_message_theme_message|UNIQUE (imported_message_id)
audit_logs|audit_logs_pkey|PRIMARY KEY (id)
posts|posts_pkey|PRIMARY KEY (id)
post_versions|post_versions_pkey|PRIMARY KEY (id)
post_versions|uq_post_version_number|UNIQUE (post_id, version_number)
approvals|approvals_pkey|PRIMARY KEY (id)
telegram_approval_messages|telegram_approval_messages_pkey|PRIMARY KEY (id)
telegram_approval_messages|uq_telegram_callback_token|UNIQUE (callback_token)
publish_jobs|publish_jobs_pkey|PRIMARY KEY (id)
publish_jobs|uq_publish_job_version|UNIQUE (post_id, content_hash)
```

## Индексы

```text
alembic_version | alembic_version_pkc
approvals | approvals_pkey
approvals | ix_approvals_post
approvals | uq_active_approval_per_post
audience_segments | audience_segments_pkey
audience_segments | ix_audience_segments_code
audit_logs | audit_logs_pkey
audit_logs | ix_audit_logs_action
audit_logs | ix_audit_logs_created_at
audit_logs | ix_audit_logs_user_id
brand_voice_examples | brand_voice_examples_pkey
brand_voice_examples | ix_brand_voice_examples_message
brand_voice_examples | ix_brand_voice_examples_profile
brand_voice_examples | ix_brand_voice_examples_profile_id
brand_voice_profiles | brand_voice_profiles_pkey
brand_voice_profiles | ix_brand_voice_profiles_channel_id
brand_voice_profiles | ix_brand_voice_profiles_is_active
channels | channels_pkey
channels | ix_channels_telegram_id
channels | ix_channels_username
content_ideas | content_ideas_pkey
content_ideas | ix_content_ideas_channel_id
content_ideas | ix_content_ideas_rubric
content_ideas | ix_content_ideas_rubric_id
content_ideas | ix_content_ideas_segment
content_ideas | ix_content_ideas_segment_id
content_ideas | ix_content_ideas_source_message_id
content_ideas | ix_content_ideas_status
import_batches | import_batches_pkey
import_batches | ix_import_batches_channel_id
import_batches | ix_import_batches_source_sha256
import_batches | ix_import_batches_status
imported_messages | imported_messages_pkey
imported_messages | ix_imported_messages_channel_date
imported_messages | ix_imported_messages_type
imported_messages | uq_imported_message_identity
knowledge_chunks | ix_knowledge_chunks_document
knowledge_chunks | ix_knowledge_chunks_document_id
knowledge_chunks | knowledge_chunks_pkey
knowledge_documents | ix_knowledge_documents_source_ref
knowledge_documents | ix_knowledge_documents_source_type
knowledge_documents | knowledge_documents_pkey
media_assets | ix_media_assets_channel_id
media_assets | ix_media_assets_kind
media_assets | ix_media_assets_message_id
media_assets | ix_media_assets_sha256
media_assets | ix_media_assets_source_type
media_assets | ix_media_assets_status
media_assets | ix_media_assets_telegram_message_id
media_assets | media_assets_pkey
media_assets | uq_media_asset_identity
message_themes | ix_message_themes_channel
message_themes | ix_message_themes_channel_id
message_themes | ix_message_themes_rubric
message_themes | ix_message_themes_rubric_id
message_themes | ix_message_themes_segment
message_themes | ix_message_themes_segment_id
message_themes | message_themes_pkey
message_themes | uq_message_theme_message
post_versions | ix_post_versions_hash
post_versions | ix_post_versions_post
post_versions | post_versions_pkey
post_versions | uq_post_version_number
posts | ix_posts_channel_id
posts | ix_posts_rubric_id
posts | ix_posts_scheduled_at
posts | ix_posts_segment_id
posts | ix_posts_status
posts | posts_pkey
publish_jobs | ix_publish_jobs_idempotency_key
publish_jobs | ix_publish_jobs_post
publish_jobs | ix_publish_jobs_status
publish_jobs | publish_jobs_pkey
publish_jobs | uq_publish_job_version
roles | roles_code_key
roles | roles_pkey
rubrics | ix_rubrics_is_active
rubrics | ix_rubrics_slug
rubrics | ix_rubrics_target_segment_id
rubrics | rubrics_pkey
```

## Инварианты (§12)

- `post_versions` неизменяемы; у каждой версии `content_hash` (SHA-256).
- `approvals` фиксируют версию, автора, время, hash и канал; изменение текста, медиа,
  времени или канала аннулирует согласование.
- `publish_jobs`: UNIQUE(`post_id`,`content_hash`) и `idempotency_key` — повторная
  задача не создаёт второй пост (`test_publish_is_idempotent`).
- `imported_messages` / `import_batches` — дедупликация импорта Telegram-архива.
- `audit_logs` — журнал действий (§6.1, §14).
- `knowledge_chunks.embedding` — `vector`, расширение создаётся миграцией.