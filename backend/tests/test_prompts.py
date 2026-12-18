"""Этап 8: канонические prompt-файлы ролей.

Единственный источник инструкций роли — `prompts/<role>/system.md`
(его загружает `PromptLoader`). Плоские копии `prompts/*.md` удалены.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agents.orchestrator import PromptLoader
from app.agents.roles import ROLES


def _prompts_dir() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "prompts"
        if (candidate / "post_writer" / "system.md").is_file():
            return candidate
    pytest.skip("каталог prompts недоступен в этом окружении")


@pytest.mark.parametrize("role", ROLES)
def test_every_role_has_canonical_prompt(role: str) -> None:
    path = _prompts_dir() / role / "system.md"
    assert path.is_file(), f"нет канонического промпта для роли {role}: {path}"
    assert path.read_text(encoding="utf-8").strip(), f"пустой промпт роли {role}"


def test_loader_returns_canonical_file_content() -> None:
    prompts = _prompts_dir()
    loader = PromptLoader(prompts)

    for role in ROLES:
        expected = (prompts / role / "system.md").read_text(encoding="utf-8").strip()
        assert loader.load(role) == expected


def test_all_roles_have_distinct_prompts() -> None:
    prompts = _prompts_dir()
    loader = PromptLoader(prompts)
    texts = {role: loader.load(role) for role in ROLES}

    assert len(set(texts.values())) == len(ROLES)


def test_no_flat_duplicate_prompt_files() -> None:
    prompts = _prompts_dir()
    flat = sorted(p.name for p in prompts.glob("*.md"))

    assert flat == [], f"плоские копии промптов должны быть удалены: {flat}"


def test_missing_prompt_has_clear_fallback(tmp_path: Path) -> None:
    """Неизвестная роль → инструкция оркестратора; без неё — понятный текст с ролью."""
    loader = PromptLoader(tmp_path)
    text = loader.load("post_writer")
    assert "post_writer" in text

    (tmp_path / "orchestrator").mkdir()
    (tmp_path / "orchestrator" / "system.md").write_text("ORCH", encoding="utf-8")
    assert loader.load("unknown_role") == "ORCH"
