"""Роли MANU AI и маршрутизация задач (§7).

Роли реализованы на уровне MANU Orchestrator: у каждой — отдельная
инструкция в prompts/<role>/system.md и ограниченный набор задач.
"""

from __future__ import annotations

# Роли из МАСТЕР-ПРОМПТ §7
ROLES: tuple[str, ...] = (
    "orchestrator",
    "channel_analyst",
    "brand_voice_analyst",
    "content_strategist",
    "fashion_research_analyst",
    "b2b_fashion_analyst",
    "b2c_style_assistant",
    "post_writer",
    "fact_checker",
    "visual_director",
    "quality_editor",
)

ROLE_TITLES: dict[str, str] = {
    "orchestrator": "MANU Orchestrator",
    "channel_analyst": "Channel Analyst",
    "brand_voice_analyst": "Brand Voice Analyst",
    "content_strategist": "Content Strategist",
    "fashion_research_analyst": "Fashion Research Analyst",
    "b2b_fashion_analyst": "B2B Fashion Analyst",
    "b2c_style_assistant": "B2C Style Assistant",
    "post_writer": "Post Writer",
    "fact_checker": "Fact Checker",
    "visual_director": "Visual Director",
    "quality_editor": "Quality Editor",
}

# Тип задачи → роль-исполнитель
TASK_ROLE: dict[str, str] = {
    "text_generation": "post_writer",
    "classification": "channel_analyst",
    "summarize": "channel_analyst",
    "idea_generation": "content_strategist",
    "research": "fashion_research_analyst",
    "b2b_analysis": "b2b_fashion_analyst",
    "b2c_advice": "b2c_style_assistant",
    "fact_check": "fact_checker",
    "visual_concept": "visual_director",
    "quality_review": "quality_editor",
    "brand_voice": "brand_voice_analyst",
    "orchestrate": "orchestrator",
}

# ADR-006: задачи, разрешённые без Hermes (напрямую через LLM API)
ALLOWED_WITHOUT_HERMES: frozenset[str] = frozenset(
    {"text_generation", "classification", "embedding", "summarize"}
)
