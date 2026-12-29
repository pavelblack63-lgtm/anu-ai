"""Форматы предложений MANU и параметры запуска розыгрыша."""

import re
import uuid
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator


class Variant(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    audience: Literal["Клиенты", "Бренды"]
    title: str = Field(min_length=3, max_length=80)
    intro: str = Field(min_length=10, max_length=420)
    prize: str = Field(min_length=3, max_length=180)

    @field_validator("title", "intro", "prize")
    @classmethod
    def check_copy(cls, value: str) -> str:
        if re.search(r"https?://|t\.me/|www\.|@|₽|\bруб\w*|\d+\s*%", value, re.I):
            raise ValueError("Уберите ссылки, цены, проценты и контакты из описания")
        return value


class Proposals(BaseModel):
    variants: list[Variant] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def check_diversity(self) -> "Proposals":
        if len({v.audience for v in self.variants}) < 2:
            raise ValueError("Нужны предложения для клиентов и брендов")
        for field in ("title", "prize", "intro"):
            if len({getattr(v, field).casefold() for v in self.variants}) < 3:
                raise ValueError("Три предложения должны различаться")
        return self


class GenerateRequest(BaseModel):
    channel_id: uuid.UUID
    source: Literal["ai", "templates"] = "ai"


class LaunchRequest(Variant):
    closes_at: AwareDatetime
    contact: str = Field(pattern=r"^@[A-Za-z][A-Za-z0-9_]{4,31}$")
