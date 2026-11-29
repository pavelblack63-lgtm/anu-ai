"""База знаний MANU AI: чанки, эмбеддинги, поиск по смыслу (§8).

Хранилище — собственное (PostgreSQL + pgvector), не память Hermes.
Каждый чанк связан с документом, у документа есть источник и метаданные.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterResponseError, AdapterUnavailable
from app.adapters.llm.base import LLMAdapter
from app.domain.models import KnowledgeChunk, KnowledgeDocument

# Размерность вектора в схеме (knowledge_chunks.embedding VECTOR(1536))
EMBEDDING_DIM = 1536
EMBED_BATCH_SIZE = 32


def chunk_text(text: str, *, size: int = 800, overlap: int = 100) -> list[str]:
    """Режет текст на перекрывающиеся чанки по словам.

    Пустой текст → пустой список. Размер и перекрытие — в символах.
    """
    clean = (text or "").strip()
    if not clean:
        return []
    if len(clean) <= size:
        return [clean]

    chunks: list[str] = []
    start = 0
    while start < len(clean):
        end = min(start + size, len(clean))
        piece = clean[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(clean):
            break
        start = max(end - overlap, start + 1)
    return chunks


@dataclass
class KnowledgeSearchHit:
    """Результат поиска по базе знаний."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    content: str
    distance: float


class KnowledgeService:
    """Ингест документов и семантический поиск."""

    def __init__(
        self,
        session: AsyncSession,
        llm: LLMAdapter | None,
    ) -> None:
        self.session = session
        self.llm = llm

    async def add_document(
        self,
        *,
        title: str,
        source_type: str,
        content: str,
        source_ref: str | None = None,
        doc_metadata: dict | None = None,
        chunk_size: int = 800,
        chunk_overlap: int = 100,
    ) -> tuple[KnowledgeDocument, int, bool]:
        """Сохраняет документ и его чанки.

        Возвращает (документ, число чанков, эмбеддинги_записаны).
        Без настроенного LLM документ сохраняется без эмбеддингов —
        поиск по нему будет недоступен до переиндексации.
        """
        pieces = chunk_text(content, size=chunk_size, overlap=chunk_overlap)
        if not pieces:
            raise ValueError("Пустой документ: нет текста для индексации")

        document = KnowledgeDocument(
            title=title[:255],
            source_type=source_type,
            source_ref=source_ref,
            content=content,
            doc_metadata=doc_metadata,
        )
        self.session.add(document)
        await self.session.flush()

        vectors: list[list[float]] | None = None
        if self.llm is not None:
            vectors = []
            for start in range(0, len(pieces), EMBED_BATCH_SIZE):
                batch = pieces[start : start + EMBED_BATCH_SIZE]
                batch_vectors = await self.llm.embed(batch)
                for vector in batch_vectors:
                    if len(vector) != EMBEDDING_DIM:
                        raise AdapterResponseError(
                            f"Модель эмбеддингов вернула размерность {len(vector)}, "
                            f"а схема ожидает {EMBEDDING_DIM}"
                        )
                vectors.extend(batch_vectors)

        for index, piece in enumerate(pieces):
            self.session.add(
                KnowledgeChunk(
                    document_id=document.id,
                    chunk_index=index,
                    content=piece,
                    embedding=vectors[index] if vectors else None,
                    doc_metadata={"source_ref": source_ref},
                )
            )

        await self.session.flush()
        return document, len(pieces), vectors is not None

    async def search(self, query: str, *, limit: int = 5) -> list[KnowledgeSearchHit]:
        """Поиск ближайших чанков по косинусному расстоянию."""
        if self.llm is None:
            raise AdapterUnavailable("Поиск по знаниям требует настроенного LLM (эмбеддинги)")
        clean = (query or "").strip()
        if not clean:
            return []

        vectors = await self.llm.embed([clean])
        if not vectors or len(vectors[0]) != EMBEDDING_DIM:
            raise AdapterResponseError("Модель эмбеддингов вернула вектор неверной размерности")
        query_vector = vectors[0]

        rows = (
            await self.session.execute(
                select(
                    KnowledgeChunk.id,
                    KnowledgeChunk.document_id,
                    KnowledgeDocument.title,
                    KnowledgeChunk.content,
                    KnowledgeChunk.embedding.cosine_distance(query_vector).label("distance"),
                )
                .join(
                    KnowledgeDocument,
                    KnowledgeDocument.id == KnowledgeChunk.document_id,
                )
                .where(KnowledgeChunk.embedding.is_not(None))
                .order_by("distance")
                .limit(limit)
            )
        ).all()

        return [
            KnowledgeSearchHit(
                chunk_id=chunk_id,
                document_id=document_id,
                document_title=title,
                content=content,
                distance=float(distance),
            )
            for chunk_id, document_id, title, content, distance in rows
        ]

    async def list_documents(self, *, limit: int = 50, offset: int = 0) -> list[KnowledgeDocument]:
        rows = await self.session.execute(
            select(KnowledgeDocument)
            .order_by(KnowledgeDocument.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(rows.scalars().all())
