import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, RefreshCw, Search } from "lucide-react";
import { useState } from "react";

import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input, Textarea } from "@/components/ui/input";
import { apiRequest } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import type { KnowledgeDocument, KnowledgeHit } from "@/types";

const SOURCE_TYPES = ["document", "article", "study", "report", "note", "faq", "other"] as const;

export function KnowledgePage() {
  const queryClient = useQueryClient();
  const [form, setForm] = useState({
    title: "",
    source_type: "document",
    source_ref: "",
    content: "",
  });
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<KnowledgeHit[] | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const documents = useQuery({
    queryKey: ["knowledge-documents"],
    queryFn: () => apiRequest<KnowledgeDocument[]>("/knowledge/documents", { params: { limit: 100 } }),
  });

  const ingest = useMutation({
    mutationFn: () =>
      apiRequest<{ id: string; title: string; chunks: number; embedded: boolean }>(
        "/knowledge/documents",
        {
          method: "POST",
          body: {
            title: form.title.trim(),
            source_type: form.source_type,
            source_ref: form.source_ref.trim() || undefined,
            content: form.content.trim(),
          },
        },
      ),
    onSuccess: (result) => {
      setNotice(
        `Документ добавлен: чанков ${result.chunks}, эмбеддинги ${result.embedded ? "есть" : "нет"}`,
      );
      setForm({ title: "", source_type: "document", source_ref: "", content: "" });
      queryClient.invalidateQueries({ queryKey: ["knowledge-documents"] });
    },
    onError: (error: Error) => setNotice(`Ошибка: ${error.message}`),
  });

  const search = useMutation({
    mutationFn: () =>
      apiRequest<KnowledgeHit[]>("/knowledge/search", {
        method: "POST",
        body: { query: query.trim(), limit: 5 },
      }),
    onSuccess: (result) => setHits(result),
    onError: (error: Error) => {
      setHits(null);
      setNotice(`Ошибка поиска: ${error.message}`);
    },
  });

  const documentList = documents.data ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        title="База знаний"
        description="Документы для RAG: без LLM документ сохраняется без эмбеддингов (поиск по нему недоступен)."
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => documents.refetch()}
            disabled={documents.isFetching}
          >
            <RefreshCw className="h-4 w-4" /> Обновить
          </Button>
        }
      />

      {notice ? (
        <p className="rounded-lg border bg-muted/40 px-4 py-2 text-sm">{notice}</p>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Добавить документ</CardTitle>
          <CardDescription>Текст разбивается на чанки и индексируется (если LLM настроен).</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-2">
          <Input
            placeholder="Название"
            value={form.title}
            onChange={(event) => setForm({ ...form, title: event.target.value })}
          />
          <label className="space-y-1 text-sm">
            <span className="text-muted-foreground">Тип источника</span>
            <select
              className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
              value={form.source_type}
              onChange={(event) => setForm({ ...form, source_type: event.target.value })}
            >
              {SOURCE_TYPES.map((type) => (
                <option key={type} value={type}>
                  {type}
                </option>
              ))}
            </select>
          </label>
          <Input
            className="md:col-span-2"
            placeholder="Ссылка/источник (необязательно)"
            value={form.source_ref}
            onChange={(event) => setForm({ ...form, source_ref: event.target.value })}
          />
          <Textarea
            className="md:col-span-2 min-h-[140px]"
            placeholder="Текст документа"
            value={form.content}
            onChange={(event) => setForm({ ...form, content: event.target.value })}
          />
          <div className="md:col-span-2">
            <Button
              onClick={() => ingest.mutate()}
              disabled={ingest.isPending || !form.title.trim() || form.content.trim().length < 10}
            >
              <Plus className="h-4 w-4" /> Добавить документ
            </Button>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Поиск по базе знаний</CardTitle>
          <CardDescription>Семантический поиск (нужен LLM для эмбеддингов).</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap gap-2">
            <Input
              className="max-w-md"
              placeholder="Вопрос или фраза"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            <Button
              variant="secondary"
              onClick={() => search.mutate()}
              disabled={search.isPending || query.trim().length < 2}
            >
              <Search className="h-4 w-4" /> Найти
            </Button>
          </div>
          {search.isPending ? <LoadingState label="Поиск…" /> : null}
          {hits && hits.length === 0 ? (
            <EmptyState title="Ничего не найдено" description="Попробуйте другую формулировку." />
          ) : null}
          {hits?.map((hit) => (
            <div key={hit.chunk_id} className="rounded-lg border p-3 text-sm">
              <div className="flex items-center gap-2">
                <Badge variant="secondary">{hit.document_title}</Badge>
                <span className="text-xs text-muted-foreground">
                  дистанция {hit.distance.toFixed(3)}
                </span>
              </div>
              <p className="mt-1 whitespace-pre-wrap">{hit.content}</p>
            </div>
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Документы</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          {documents.isLoading ? (
            <LoadingState />
          ) : documents.isError ? (
            <ErrorState
              message={(documents.error as Error).message}
              onRetry={() => documents.refetch()}
            />
          ) : documentList.length === 0 ? (
            <EmptyState
              title="Документов пока нет"
              description="Добавьте первый документ, чтобы наполнять базу знаний."
            />
          ) : (
            documentList.map((doc) => (
              <div key={doc.id} className="rounded-lg border p-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{doc.title}</span>
                  <Badge variant="secondary">{doc.source_type}</Badge>
                  <span className="text-xs text-muted-foreground">{formatDate(doc.created_at)}</span>
                </div>
                <p className="mt-1 line-clamp-2 text-muted-foreground">{doc.content}</p>
                {doc.source_ref ? (
                  <p className="mt-1 text-xs text-muted-foreground">{doc.source_ref}</p>
                ) : null}
              </div>
            ))
          )}
        </CardContent>
      </Card>
    </div>
  );
}
