"""База знаний: документы, эмбеддинги, поиск (§8)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterError
from app.adapters.llm.base import LLMAdapter
from app.api.deps import get_embedding_adapter_current
from app.api.http_errors import adapter_error_to_http
from app.api.rate_limit import rate_limit_ai
from app.db.session import get_session
from app.schemas.ai import (
    KnowledgeIngestOut,
    KnowledgeSearchHitOut,
    KnowledgeSearchRequest,
)
from app.schemas.analysis import KnowledgeDocumentCreate, KnowledgeDocumentOut
from app.services.knowledge import KnowledgeService

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


@router.post(
    "/documents",
    response_model=KnowledgeIngestOut,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить документ в базу знаний",
    dependencies=[Depends(rate_limit_ai)],
)
async def ingest_document(
    data: KnowledgeDocumentCreate,
    session: AsyncSession = Depends(get_session),
    llm: LLMAdapter | None = Depends(get_embedding_adapter_current),
) -> KnowledgeIngestOut:
    """Сохраняет документ и чанки.

    Если LLM не настроен, документ сохраняется без эмбеддингов
    (`embedded=false`): поиск по нему будет недоступен до переиндексации.
    """
    service = KnowledgeService(session, llm)
    try:
        document, chunks, embedded = await service.add_document(
            title=data.title,
            source_type=data.source_type,
            content=data.content,
            source_ref=data.source_ref,
            doc_metadata=data.doc_metadata,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc

    await session.commit()
    return KnowledgeIngestOut(
        id=document.id,
        title=document.title,
        source_type=document.source_type,
        chunks=chunks,
        embedded=embedded,
    )


@router.get(
    "/documents",
    response_model=list[KnowledgeDocumentOut],
    summary="Список документов базы знаний",
)
async def list_documents(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list:
    service = KnowledgeService(session, None)
    return await service.list_documents(limit=limit, offset=offset)


@router.post(
    "/search",
    response_model=list[KnowledgeSearchHitOut],
    summary="Поиск по базе знаний",
    dependencies=[Depends(rate_limit_ai)],
)
async def search_knowledge(
    request: KnowledgeSearchRequest,
    session: AsyncSession = Depends(get_session),
    llm: LLMAdapter | None = Depends(get_embedding_adapter_current),
) -> list[KnowledgeSearchHitOut]:
    service = KnowledgeService(session, llm)
    try:
        hits = await service.search(request.query, limit=request.limit)
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc
    return [
        KnowledgeSearchHitOut(
            chunk_id=hit.chunk_id,
            document_id=hit.document_id,
            document_title=hit.document_title,
            content=hit.content,
            distance=hit.distance,
        )
        for hit in hits
    ]
