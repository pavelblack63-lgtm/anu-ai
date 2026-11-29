"""Анализ Telegram-канала (Этап 4).

Тематическое профилирование импортированных сообщений:

* рубрикатор — 9 рубрик (§5.3 МАСТЕР-ПРОМПТ);
* сегменты аудитории — B2C_STYLE, B2B_FASHION, GENERAL_FASHION (§5.2);
* классификация каждого сообщения с confidence и списком ключевых слов;
* Brand Voice Profile на основе реальных публикаций.

Все выводы имеют ссылку на исходное сообщение
(`source_ref = telegram_message_id`) — §5.5.

Классификация — прозрачная эвристика по ключевым словам. Это НЕ точная
статистика: для каждой метки сохраняются метод, confidence и найденные
ключевые слова, чтобы владелец мог проверить и скорректировать результат.
Отчёт явно сообщает об этом в `warnings`.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterError, AIUnavailable
from app.agents.orchestrator import AITaskRunner
from app.domain.models import (
    AudienceSegment,
    BrandVoiceExample,
    BrandVoiceProfile,
    Channel,
    ImportedMessage,
    MessageTheme,
    Rubric,
)

# =====================================================================
# Ключевые слова (основы слов; сравнение по подстроке, регистронезависимо)
# =====================================================================

RUBRIC_KEYWORDS: dict[str, list[str]] = {
    "Стиль и личность": [
        "стиль",
        "имидж",
        "образ",
        "типаж",
        "архетип",
        "личность",
        "внешность",
        "характер",
        "самовыражен",
        "фигура",
    ],
    "Гардероб": [
        "гардероб",
        "капсул",
        "вещ",
        "одежд",
        "шопинг",
        "базовый",
        "аксессуар",
        "сочетан",
        "комплект",
        "разбор гардероба",
    ],
    "Модные тенденции": [
        "тренд",
        "тенденц",
        "мода",
        "сезон",
        "новинк",
        "показ",
        "неделя моды",
        "подиум",
        "лук",
    ],
    "Практика стилиста": [
        "стилист",
        "консультац",
        "разбор",
        "клиент",
        "кейс",
        "практик",
        "подбор",
    ],
    "Fashion Product": [
        "ассортимент",
        "продуктолог",
        "модельный ряд",
        "размерный ряд",
        "ткань",
        "фурнитур",
        "себестоимост",
        "маржинальн",
        "марж",
        "продукт",
        "коллекц",
    ],
    "Аналитика рынка": [
        "рынок",
        "анализ",
        "исследован",
        "спрос",
        "продаж",
        "прогноз",
        "статистик",
        "динамик",
    ],
    "Бизнес одежды": [
        "бизнес",
        "бренд",
        "производител",
        "компани",
        "коммерческ",
        "запуск",
        "производств",
        "предпринимател",
    ],
    "Услуги": [
        "услуг",
        "сервис",
        "сопровожден",
        "шопинг",
        "записаться",
        "стоимост",
        "прайс",
    ],
    "Вовлечение аудитории": [
        "вопрос",
        "опрос",
        "обсужден",
        "комментари",
        "лайк",
        "репост",
        "голосован",
        "как вы",
        "а вы",
    ],
}

SEGMENT_KEYWORDS: dict[str, list[str]] = {
    "B2C_STYLE": [
        "женщин",
        "девушк",
        "клиент",
        "гардероб",
        "стиль",
        "себя",
        "типаж",
        "фигура",
        "шопинг",
        "капсул",
        "образ",
    ],
    "B2B_FASHION": [
        "бренд",
        "производител",
        "ассортимент",
        "коллекц",
        "марж",
        "себестоимост",
        "продаж",
        "запуск",
        "продуктолог",
        "коммерческ",
        "бизнес",
    ],
    "GENERAL_FASHION": [
        "тренд",
        "мода",
        "неделя моды",
        "показ",
        "тенденц",
        "новост",
        "индустр",
        "подиум",
    ],
}

# Рубрика → сегмент по умолчанию (владелец может изменить через UI)
RUBRIC_DEFAULT_SEGMENT: dict[str, str] = {
    "Стиль и личность": "B2C_STYLE",
    "Гардероб": "B2C_STYLE",
    "Модные тенденции": "GENERAL_FASHION",
    "Практика стилиста": "B2C_STYLE",
    "Fashion Product": "B2B_FASHION",
    "Аналитика рынка": "B2B_FASHION",
    "Бизнес одежды": "B2B_FASHION",
    "Услуги": "B2C_STYLE",
    "Вовлечение аудитории": "GENERAL_FASHION",
}

SEGMENT_DESCRIPTIONS: dict[str, str] = {
    "B2C_STYLE": "Частные клиенты: индивидуальный стиль, гардероб, архетипы.",
    "B2B_FASHION": "Fashion-бизнес: бренды, производители, ассортиментная стратегия.",
    "GENERAL_FASHION": "Общая аудитория: модные тенденции, сезонные тренды.",
}

# Порог уверенности
CONFIDENCE_BASE = 0.5
CONFIDENCE_PER_KEYWORD = 0.1
CONFIDENCE_MAX = 0.9


def _find_keywords(text: str, keywords: list[str]) -> list[str]:
    """Находит ключевые слова в тексте (регистронезависимо, по основам слов)."""
    lowered = text.lower()
    return [kw for kw in keywords if kw in lowered]


def _classify_text(
    text: str, categories: dict[str, list[str]]
) -> tuple[str | None, float, list[str]]:
    """Возвращает (категория, confidence, найденные ключевые слова)."""
    best_category: str | None = None
    best_count = 0
    best_keywords: list[str] = []

    for category, keywords in categories.items():
        found = _find_keywords(text, keywords)
        if len(found) > best_count:
            best_category = category
            best_count = len(found)
            best_keywords = found

    if best_category is None:
        return None, 0.0, []

    confidence = min(CONFIDENCE_MAX, CONFIDENCE_BASE + CONFIDENCE_PER_KEYWORD * best_count)
    return best_category, confidence, best_keywords


def _slugify(name: str) -> str:
    """Простой slug из названия рубрики."""
    return "_".join(name.lower().split())


@dataclass
class AnalysisReport:
    """Отчёт анализа канала (только фактические данные)."""

    channel_telegram_id: int
    channel_title: str
    total_messages: int
    messages_with_text: int
    messages_without_text: int
    messages_classified: int
    unclassified: int
    classified_percent: float
    rubric_distribution: dict[str, int]
    segment_distribution: dict[str, int]
    classification_method: str
    warnings: list[str] = field(default_factory=list)
    analyzed_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class LLMClassificationOutcome:
    """Результат LLM-классификации: отчёт + ошибки пакетов."""

    report: AnalysisReport
    errors: list[str]
    batches: int
    messages_sent: int
    classification_method: str = "llm"


# =====================================================================
# Сервис анализа
# =====================================================================


class ChannelAnalysisService:
    """Сервис тематического профилирования канала."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- Справочники ---------------------------------------------------

    async def ensure_base_segments(self) -> list[AudienceSegment]:
        """Создаёт базовые 3 сегмента аудитории, если их ещё нет."""
        existing = list((await self.session.execute(select(AudienceSegment))).scalars().all())
        existing_codes = {s.code for s in existing}

        created: list[AudienceSegment] = []
        names = {
            "B2C_STYLE": "B2C: индивидуальный стиль",
            "B2B_FASHION": "B2B: fashion-бизнес и продуктология",
            "GENERAL_FASHION": "Общая аудитория: модные тенденции",
        }
        for code, name in names.items():
            if code in existing_codes:
                continue
            segment = AudienceSegment(
                code=code,
                name=name,
                description=SEGMENT_DESCRIPTIONS[code],
            )
            self.session.add(segment)
            created.append(segment)

        if created:
            await self.session.flush()
        return existing + created

    async def ensure_base_rubrics(self) -> list[Rubric]:
        """Создаёт базовые 9 рубрик, если их ещё нет.

        Сегменты должны быть созданы заранее (ensure_base_segments).
        """
        existing = list((await self.session.execute(select(Rubric))).scalars().all())
        existing_names = {r.name for r in existing}

        seg_rows = (
            await self.session.execute(select(AudienceSegment.code, AudienceSegment.id))
        ).all()
        seg_by_code: dict[str, uuid.UUID] = dict(seg_rows)

        created: list[Rubric] = []
        total = len(RUBRIC_KEYWORDS)
        for idx, (name, keywords) in enumerate(RUBRIC_KEYWORDS.items()):
            if name in existing_names:
                continue
            segment_code = RUBRIC_DEFAULT_SEGMENT.get(name)
            rubric = Rubric(
                name=name,
                slug=_slugify(name),
                description=(f"Рубрика «{name}». Ключевые слова: " + ", ".join(keywords[:5]) + "…"),
                priority=total - idx,
                target_segment_id=seg_by_code.get(segment_code) if segment_code else None,
                content_share_percent=None,  # настраивается владельцем через UI
            )
            self.session.add(rubric)
            created.append(rubric)

        if created:
            await self.session.flush()
        return existing + created

    # --- Классификация -------------------------------------------------

    async def classify_messages(
        self, channel_id: uuid.UUID, limit: int | None = None
    ) -> AnalysisReport:
        """Классифицирует сообщения канала и сохраняет метки в message_themes.

        Повторный вызов переклассифицирует (метки заменяются).
        """
        stmt = select(ImportedMessage).where(ImportedMessage.channel_id == channel_id)
        if limit is not None:
            stmt = stmt.limit(limit)
        messages = list((await self.session.execute(stmt)).scalars().all())

        if messages:
            await self.session.execute(
                delete(MessageTheme).where(
                    MessageTheme.imported_message_id.in_([m.id for m in messages])
                )
            )

        rubric_ids = dict((await self.session.execute(select(Rubric.name, Rubric.id))).all())
        segment_ids = dict(
            (await self.session.execute(select(AudienceSegment.code, AudienceSegment.id))).all()
        )

        without_text = 0
        classified = 0
        rubric_dist: Counter[str] = Counter()
        segment_dist: Counter[str] = Counter()

        for msg in messages:
            text = (msg.text or "").strip()
            source_ref = f"telegram_message_id={msg.telegram_message_id}"

            if not text:
                without_text += 1
                continue

            rubric_name, rubric_conf, rubric_kw = _classify_text(text, RUBRIC_KEYWORDS)
            segment_code, seg_conf, seg_kw = _classify_text(text, SEGMENT_KEYWORDS)

            # Метка создаётся, только если найден хотя бы один ориентир.
            # Сообщения без совпадений остаются непроверенными (unclassified),
            # а не получают фиктивную метку.
            if not rubric_name and not segment_code:
                continue

            theme = MessageTheme(
                channel_id=channel_id,
                imported_message_id=msg.id,
                rubric_id=rubric_ids.get(rubric_name) if rubric_name else None,
                segment_id=segment_ids.get(segment_code) if segment_code else None,
                confidence=max(rubric_conf, seg_conf),
                source_ref=source_ref,
                keywords_matched={"rubric": rubric_kw, "segment": seg_kw},
                classification_method="keyword_heuristic",
            )
            self.session.add(theme)

            classified += 1
            if rubric_name:
                rubric_dist[rubric_name] += 1
            if segment_code:
                segment_dist[segment_code] += 1

        await self.session.flush()
        return await self.summarize(channel_id)

    async def classify_messages_llm(
        self,
        channel_id: uuid.UUID,
        runner: AITaskRunner,
        *,
        limit: int | None = None,
        batch_size: int = 20,
        timeout_seconds: int = 120,
    ) -> LLMClassificationOutcome:
        """Классификация сообщений через AI-исполнитель (Hermes/LLM).

        Модель получает список сообщений и допустимые рубрики/сегменты,
        возвращает JSON вида ``{"items": [{"id", "rubric", "segment",
        "confidence"}]}``. Некорректные/неизвестные значения отбрасываются,
        ошибки пакетов собираются в ``errors`` (без раскрытия секретов).
        """
        stmt = (
            select(ImportedMessage)
            .where(
                ImportedMessage.channel_id == channel_id,
                func.trim(ImportedMessage.text) != "",
            )
            .order_by(ImportedMessage.date)
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        messages = list((await self.session.execute(stmt)).scalars().all())

        # Нет ни Hermes, ни LLM — честный отказ, а не пустой отчёт
        if getattr(runner, "is_available", True) is False:
            raise AIUnavailable(
                "Классификация через AI невозможна: нет ни Hermes, ни LLM-провайдера"
            )

        if messages:
            await self.session.execute(
                delete(MessageTheme).where(
                    MessageTheme.imported_message_id.in_([m.id for m in messages])
                )
            )

        rubric_ids = dict((await self.session.execute(select(Rubric.name, Rubric.id))).all())
        segment_ids = dict(
            (await self.session.execute(select(AudienceSegment.code, AudienceSegment.id))).all()
        )
        context = {
            "rubrics": list(rubric_ids),
            "segments": list(segment_ids),
            "channel_id": str(channel_id),
        }

        errors: list[str] = []
        batches = 0
        sent = 0
        created = 0
        by_id = {m.telegram_message_id: m for m in messages}

        for start in range(0, len(messages), batch_size):
            batch = messages[start : start + batch_size]
            batches += 1
            sent += len(batch)
            payload = {
                "messages": [
                    {
                        "id": m.telegram_message_id,
                        "text": (m.text or "")[:800],
                    }
                    for m in batch
                ]
            }

            try:
                result = await runner.run(
                    "classification",
                    payload,
                    context,
                    json_output=True,
                    timeout_seconds=timeout_seconds,
                )
            except AdapterError as exc:
                errors.append(f"пакет {batches}: {exc}")
                continue

            items = (result.data or {}).get("items")
            if not isinstance(items, list):
                errors.append(f"пакет {batches}: ответ без списка items")
                continue

            valid_ids = {m.telegram_message_id for m in batch}
            for item in items:
                if not isinstance(item, dict):
                    continue
                try:
                    tg_id = int(item.get("id"))
                except (TypeError, ValueError):
                    continue
                if tg_id not in valid_ids:
                    continue
                msg = by_id[tg_id]

                rubric_name = item.get("rubric")
                segment_code = item.get("segment")
                rubric_id = rubric_ids.get(rubric_name) if isinstance(rubric_name, str) else None
                segment_id = (
                    segment_ids.get(segment_code) if isinstance(segment_code, str) else None
                )
                if rubric_id is None and segment_id is None:
                    continue

                try:
                    confidence = float(item.get("confidence", 0.0))
                except (TypeError, ValueError):
                    confidence = 0.0
                confidence = min(max(confidence, 0.0), 1.0)

                self.session.add(
                    MessageTheme(
                        channel_id=channel_id,
                        imported_message_id=msg.id,
                        rubric_id=rubric_id,
                        segment_id=segment_id,
                        confidence=confidence,
                        source_ref=f"telegram_message_id={msg.telegram_message_id}",
                        keywords_matched=None,
                        classification_method="llm",
                    )
                )
                created += 1

        await self.session.flush()

        # Ни одной метки при непустом входе → честный отказ, а не «200 с нулями»
        if messages and created == 0:
            detail = errors[0] if errors else "модель не вернула корректных меток"
            raise AIUnavailable(f"Классификация не выполнена: {detail}")

        report = await self.summarize(channel_id)
        report.classification_method = "llm"
        report.warnings = [
            "Классификация выполнена AI-моделью (classification_method=llm). "
            "Требуется выборочная проверка владельцем."
        ]
        if errors:
            report.warnings.append(
                f"Не удалось обработать пакетов: {len(errors)}. "
                "Часть сообщений осталась непроверенной."
            )
        return LLMClassificationOutcome(
            report=report,
            errors=errors,
            batches=batches,
            messages_sent=sent,
        )

    async def summarize(self, channel_id: uuid.UUID) -> AnalysisReport:
        """Строит отчёт по уже сохранённым меткам (без изменений данных)."""
        channel = await self.session.scalar(select(Channel).where(Channel.id == channel_id))
        if channel is None:
            raise ValueError("Канал не найден")

        total = int(
            (
                await self.session.execute(
                    select(func.count())
                    .select_from(ImportedMessage)
                    .where(ImportedMessage.channel_id == channel_id)
                )
            ).scalar_one()
        )
        with_text = int(
            (
                await self.session.execute(
                    select(func.count())
                    .select_from(ImportedMessage)
                    .where(
                        ImportedMessage.channel_id == channel_id,
                        func.trim(ImportedMessage.text) != "",
                    )
                )
            ).scalar_one()
        )

        rubric_rows = (
            await self.session.execute(
                select(Rubric.name, func.count())
                .select_from(MessageTheme)
                .join(Rubric, Rubric.id == MessageTheme.rubric_id)
                .where(MessageTheme.channel_id == channel_id)
                .group_by(Rubric.name)
            )
        ).all()
        segment_rows = (
            await self.session.execute(
                select(AudienceSegment.code, func.count())
                .select_from(MessageTheme)
                .join(AudienceSegment, AudienceSegment.id == MessageTheme.segment_id)
                .where(MessageTheme.channel_id == channel_id)
                .group_by(AudienceSegment.code)
            )
        ).all()

        rubric_dist = {name: int(cnt) for name, cnt in rubric_rows}
        segment_dist = {code: int(cnt) for code, cnt in segment_rows}
        classified = int(
            (
                await self.session.execute(
                    select(func.count())
                    .select_from(MessageTheme)
                    .where(MessageTheme.channel_id == channel_id)
                )
            ).scalar_one()
        )
        percent = round(classified / with_text * 100, 2) if with_text else 0.0

        return AnalysisReport(
            channel_telegram_id=channel.telegram_id,
            channel_title=channel.title,
            total_messages=total,
            messages_with_text=with_text,
            messages_without_text=total - with_text,
            messages_classified=classified,
            unclassified=max(with_text - classified, 0),
            classified_percent=percent,
            rubric_distribution=rubric_dist,
            segment_distribution=segment_dist,
            classification_method="keyword_heuristic",
            warnings=[
                "Классификация выполнена эвристикой по ключевым словам "
                "(classification_method=keyword_heuristic). Это не точная "
                "статистика — результаты требуют проверки владельцем."
            ],
        )

    # --- Brand Voice Profile -------------------------------------------

    async def build_brand_voice_profile(self, channel_id: uuid.UUID) -> BrandVoiceProfile:
        """Строит профиль авторского стиля на основе реальных публикаций."""
        # Удаляем прежние профили канала вместе с примерами
        old_profile_ids = (
            (
                await self.session.execute(
                    select(BrandVoiceProfile.id).where(BrandVoiceProfile.channel_id == channel_id)
                )
            )
            .scalars()
            .all()
        )
        if old_profile_ids:
            await self.session.execute(
                delete(BrandVoiceExample).where(BrandVoiceExample.profile_id.in_(old_profile_ids))
            )
            await self.session.execute(
                delete(BrandVoiceProfile).where(BrandVoiceProfile.id.in_(old_profile_ids))
            )

        rubric_names = dict((await self.session.execute(select(Rubric.id, Rubric.name))).all())

        rows = (
            await self.session.execute(
                select(MessageTheme, ImportedMessage)
                .join(ImportedMessage, ImportedMessage.id == MessageTheme.imported_message_id)
                .where(
                    MessageTheme.channel_id == channel_id,
                    MessageTheme.rubric_id.is_not(None),
                )
                .order_by(MessageTheme.confidence.desc())
                .limit(50)
            )
        ).all()

        by_rubric: defaultdict[str, list[tuple[str, float, int]]] = defaultdict(list)
        for theme, msg in rows:
            rubric_name = rubric_names.get(theme.rubric_id) or "без рубрики"
            text = (msg.text or "").strip()
            if not text:
                continue
            quote = text[:200] + ("…" if len(text) > 200 else "")
            by_rubric[rubric_name].append((quote, float(theme.confidence), msg.telegram_message_id))

        profile = BrandVoiceProfile(
            channel_id=channel_id,
            version=1,
            overall_character=self._build_overall_character(by_rubric, len(rows)),
            b2c_characteristics=self._build_segment_character("B2C_STYLE", by_rubric),
            b2b_characteristics=self._build_segment_character("B2B_FASHION", by_rubric),
            selling_characteristics=self._build_selling_character(by_rubric),
            expert_characteristics=self._build_expert_character(by_rubric),
            undesirable_constructs=self._build_undesirable(),
            length_recommendation=(
                "Оптимальная длина — от нескольких предложений до короткой "
                "статьи, в зависимости от рубрики."
            ),
            structure_recommendation="Заголовок → суть → аргумент/пример → CTA.",
            emoji_usage="Эмодзи умеренно, подчёркивают смысл, не заменяют текст.",
            cta_frequency="Один чёткий CTA на публикацию.",
            is_active=True,
        )
        self.session.add(profile)
        await self.session.flush()

        for rubric_name, examples in by_rubric.items():
            for quote, conf, tg_id in examples[:3]:
                self.session.add(
                    BrandVoiceExample(
                        profile_id=profile.id,
                        telegram_message_id=tg_id,
                        quote=quote,
                        why_good=(
                            f"Пример рубрики «{rubric_name}» "
                            f"(уверенность классификации {conf:.0%})."
                        ),
                    )
                )

        await self.session.flush()
        return profile

    # --- Вспомогательные строители характеристик ----------------------

    def _build_overall_character(
        self, by_rubric: dict[str, list[tuple[str, float, int]]], total: int
    ) -> str:
        top = sorted(by_rubric.items(), key=lambda kv: -len(kv[1]))[:3]
        names = ", ".join(name for name, _ in top) if top else "общие темы"
        return (
            "Авторский голос канала строится на экспертной подаче моды, "
            "персонального стиля и fashion-продуктологии. "
            f"Доминирующие темы: {names}. "
            f"Проанализировано {total} сообщений с высокой уверенностью."
        )

    def _build_segment_character(
        self, segment_code: str, by_rubric: dict[str, list[tuple[str, float, int]]]
    ) -> str | None:
        relevant = {
            "B2C_STYLE": ["Стиль и личность", "Гардероб", "Услуги", "Вовлечение аудитории"],
            "B2B_FASHION": ["Fashion Product", "Аналитика рынка", "Бизнес одежды"],
            "GENERAL_FASHION": ["Модные тенденции", "Аналитика рынка"],
        }[segment_code]
        present = [r for r in relevant if by_rubric.get(r)]
        if not present:
            return None
        return (
            f"Сегмент {segment_code} представлен рубриками: "
            + ", ".join(present)
            + ". Тон соответствует целевой аудитории сегмента."
        )

    def _build_selling_character(
        self, by_rubric: dict[str, list[tuple[str, float, int]]]
    ) -> str | None:
        if by_rubric.get("Услуги"):
            return "Продающие публикации ориентированы на услуги стилиста и шопинг-сопровождение."
        return None

    def _build_expert_character(
        self, by_rubric: dict[str, list[tuple[str, float, int]]]
    ) -> str | None:
        if by_rubric.get("Практика стилиста"):
            return "Экспертные публикации опираются на реальные кейсы работы стилиста."
        return None

    def _build_undesirable(self) -> list[str]:
        return [
            "Генераческие вступления без связи с историей канала",
            "Выдуманные кейсы и статистика без ссылки на источник",
            "Смешивание B2C и B2B без редакционной причины",
        ]


# =====================================================================
# Точка входа: полный анализ канала
# =====================================================================


async def analyze_channel(
    session: AsyncSession, channel_id: uuid.UUID
) -> tuple[AnalysisReport, BrandVoiceProfile]:
    """Полный анализ канала: справочники → классификация → Brand Voice Profile."""
    service = ChannelAnalysisService(session)

    await service.ensure_base_segments()
    await service.ensure_base_rubrics()

    report = await service.classify_messages(channel_id)
    profile = await service.build_brand_voice_profile(channel_id)

    return report, profile
