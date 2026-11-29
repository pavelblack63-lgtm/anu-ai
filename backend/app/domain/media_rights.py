"""Права на использование медиа (§6.7).

Жёсткое правило: если права неясны — использование в публикации запрещено.
Никакой AI-агент/сервис не может обойти проверку: решение принимается
только здесь и только по явно подтверждённому статусу.
"""

from __future__ import annotations

RIGHTS_OWNED = "owned"  # права принадлежат владельцу канала
RIGHTS_CLEAR = "clear"  # лицензия подтверждена и допускает использование
RIGHTS_UNCLEAR = "unclear"  # права не подтверждены — запрет
RIGHTS_BLOCKED = "blocked"  # использование запрещено

RIGHTS_STATUSES: frozenset[str] = frozenset(
    {RIGHTS_OWNED, RIGHTS_CLEAR, RIGHTS_UNCLEAR, RIGHTS_BLOCKED}
)

# Только эти статусы разрешают публикацию
USABLE_RIGHTS: frozenset[str] = frozenset({RIGHTS_OWNED, RIGHTS_CLEAR})


def can_use_in_publication(
    rights_status: str | None,
    *,
    has_file: bool,
) -> tuple[bool, str]:
    """Решает, можно ли использовать медиа в публикации.

    Возвращает (allowed, reason). Fail-closed: любое сомнение — запрет.
    """
    if not has_file:
        return False, "Файл медиа отсутствует в локальном хранилище"
    if rights_status is None:
        return False, "Статус прав не указан — использование запрещено"
    if rights_status not in RIGHTS_STATUSES:
        return False, f"Неизвестный статус прав: {rights_status!r}"
    if rights_status in USABLE_RIGHTS:
        return True, f"Права подтверждены (status={rights_status})"
    if rights_status == RIGHTS_BLOCKED:
        return False, "Использование медиа заблокировано"
    return False, "Права неясны — требуется подтверждение владельца"
