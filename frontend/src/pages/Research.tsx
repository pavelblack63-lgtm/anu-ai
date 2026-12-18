import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCheck, ExternalLink, Plus, RefreshCw } from "lucide-react";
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
import { useAuthStore } from "@/stores/auth";
import type { ResearchClaim, ResearchSource } from "@/types";

const SOURCE_TYPES = [
  "study",
  "report",
  "statistics",
  "article",
  "news",
  "interview",
  "book",
  "other",
] as const;
const CLAIM_TYPES = ["FACT", "INTERPRETATION", "FORECAST", "OPINION"] as const;

const EMPTY_SOURCE = {
  title: "",
  url: "",
  summary: "",
  source_type: "article",
  trust_level: 3,
  author: "",
  topics: "",
};

function trustVariant(trust: number) {
  if (trust >= 4) return "success" as const;
  if (trust === 3) return "secondary" as const;
  return "warning" as const;
}

export function ResearchPage() {
  const queryClient = useQueryClient();
  const isOwner = Boolean(useAuthStore((state) => state.user?.roles.includes("OWNER")));
  const [q, setQ] = useState("");
  const [form, setForm] = useState({ ...EMPTY_SOURCE });
  const [claimText, setClaimText] = useState("");
  const [claimType, setClaimType] = useState<string>("FACT");
  const [claimSource, setClaimSource] = useState<string>("");
  const [notice, setNotice] = useState<string | null>(null);

  const sources = useQuery({
    queryKey: ["research-sources", q],
    queryFn: () =>
      apiRequest<ResearchSource[]>("/research/sources", {
        params: { q: q || undefined, limit: 100 },
      }),
  });

  const claims = useQuery({
    queryKey: ["research-claims"],
    queryFn: () => apiRequest<ResearchClaim[]>("/research/claims", { params: { limit: 100 } }),
  });

  const createSource = useMutation({
    mutationFn: () =>
      apiRequest<ResearchSource>("/research/sources", {
        method: "POST",
        body: {
          title: form.title.trim(),
          url: form.url.trim(),
          summary: form.summary.trim(),
          source_type: form.source_type,
          trust_level: Number(form.trust_level),
          author: form.author.trim() || undefined,
          topics: form.topics.trim()
            ? form.topics
                .split(",")
                .map((item) => item.trim())
                .filter(Boolean)
            : undefined,
        },
      }),
    onSuccess: () => {
      setNotice("Источник добавлен");
      setForm({ ...EMPTY_SOURCE });
      queryClient.invalidateQueries({ queryKey: ["research-sources"] });
    },
    onError: (error: Error) => setNotice(`Ошибка: ${error.message}`),
  });

  const addClaim = useMutation({
    mutationFn: (sourceId: string) =>
      apiRequest<ResearchClaim>(`/research/sources/${sourceId}/claims`, {
        method: "POST",
        body: { text: claimText.trim(), claim_type: claimType },
      }),
    onSuccess: () => {
      setNotice("Утверждение добавлено");
      setClaimText("");
      queryClient.invalidateQueries({ queryKey: ["research-claims"] });
    },
    onError: (error: Error) => setNotice(`Ошибка: ${error.message}`),
  });

  const verifyClaim = useMutation({
    mutationFn: (claimId: string) =>
      apiRequest<ResearchClaim>(`/research/claims/${claimId}/verify`, { method: "POST" }),
    onSuccess: () => {
      setNotice("Утверждение подтверждено");
      queryClient.invalidateQueries({ queryKey: ["research-claims"] });
    },
    onError: (error: Error) => setNotice(`Ошибка: ${error.message}`),
  });

  const sourceList = sources.data ?? [];
  const claimList = claims.data ?? [];
  const selectedSourceId = claimSource || sourceList[0]?.id || "";

  return (
    <div className="space-y-6">
      <PageHeader
        title="Research Engine"
        description="Источники с уровнями доверия и утверждения FACT / INTERPRETATION / FORECAST / OPINION. Без источника утверждение не создаётся."
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => sources.refetch()}
            disabled={sources.isFetching}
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
          <CardTitle>Новый источник</CardTitle>
          <CardDescription>
            Доверие 1–5: FACT требует ≥ 3, числовые утверждения о спросе/продажах —
            statistics/report/study с доверием ≥ 4.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-2">
          <Input
            placeholder="Название"
            value={form.title}
            onChange={(event) => setForm({ ...form, title: event.target.value })}
          />
          <Input
            placeholder="URL (https://…)"
            value={form.url}
            onChange={(event) => setForm({ ...form, url: event.target.value })}
          />
          <Textarea
            className="md:col-span-2"
            placeholder="Краткое содержание (≥ 10 символов)"
            value={form.summary}
            onChange={(event) => setForm({ ...form, summary: event.target.value })}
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
          <label className="space-y-1 text-sm">
            <span className="text-muted-foreground">Доверие (1–5)</span>
            <Input
              type="number"
              min={1}
              max={5}
              value={form.trust_level}
              onChange={(event) => setForm({ ...form, trust_level: Number(event.target.value) })}
            />
          </label>
          <Input
            placeholder="Автор (необязательно)"
            value={form.author}
            onChange={(event) => setForm({ ...form, author: event.target.value })}
          />
          <Input
            placeholder="Темы через запятую"
            value={form.topics}
            onChange={(event) => setForm({ ...form, topics: event.target.value })}
          />
          <div className="md:col-span-2">
            <Button
              onClick={() => createSource.mutate()}
              disabled={
                createSource.isPending ||
                !form.title.trim() ||
                !form.url.trim() ||
                form.summary.trim().length < 10
              }
            >
              <Plus className="h-4 w-4" /> Добавить источник
            </Button>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Источники</CardTitle>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              className="max-w-xs"
              placeholder="Поиск по заголовку/описанию"
              value={q}
              onChange={(event) => setQ(event.target.value)}
            />
          </div>
        </CardHeader>
        <CardContent className="space-y-2">
          {sources.isLoading ? (
            <LoadingState />
          ) : sources.isError ? (
            <ErrorState
              message={(sources.error as Error).message}
              onRetry={() => sources.refetch()}
            />
          ) : sourceList.length === 0 ? (
            <EmptyState
              title="Источников пока нет"
              description="Добавьте первый источник — утверждения создаются только из источников."
            />
          ) : (
            sourceList.map((source) => (
              <div key={source.id} className="rounded-lg border p-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <a
                    href={source.url}
                    target="_blank"
                    rel="noreferrer"
                    className="font-medium hover:underline"
                  >
                    {source.title} <ExternalLink className="inline h-3 w-3" />
                  </a>
                  <Badge variant="secondary">{source.source_type}</Badge>
                  <Badge variant={trustVariant(source.trust_level)}>
                    доверие {source.trust_level}/5
                  </Badge>
                  <span className="text-xs text-muted-foreground">
                    {formatDate(source.created_at)}
                  </span>
                </div>
                <p className="mt-1 text-muted-foreground">{source.summary}</p>
                {source.topics?.length ? (
                  <p className="mt-1 text-xs text-muted-foreground">
                    Темы: {source.topics.join(", ")}
                  </p>
                ) : null}
              </div>
            ))
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Утверждения</CardTitle>
          <CardDescription>
            Добавляйте утверждения к источнику; подтверждение — только OWNER.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="grid gap-2 md:grid-cols-[1fr_180px_170px_auto]">
            <Input
              placeholder="Текст утверждения (≥ 5 символов)"
              value={claimText}
              onChange={(event) => setClaimText(event.target.value)}
            />
            <select
              className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
              value={claimType}
              onChange={(event) => setClaimType(event.target.value)}
            >
              {CLAIM_TYPES.map((type) => (
                <option key={type} value={type}>
                  {type}
                </option>
              ))}
            </select>
            <select
              className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
              value={selectedSourceId}
              onChange={(event) => setClaimSource(event.target.value)}
            >
              {sourceList.map((source) => (
                <option key={source.id} value={source.id}>
                  {source.title.slice(0, 32)}
                </option>
              ))}
            </select>
            <Button
              onClick={() => addClaim.mutate(selectedSourceId)}
              disabled={!selectedSourceId || claimText.trim().length < 5 || addClaim.isPending}
            >
              Добавить
            </Button>
          </div>

          {claims.isLoading ? (
            <LoadingState />
          ) : claims.isError ? (
            <ErrorState
              message={(claims.error as Error).message}
              onRetry={() => claims.refetch()}
            />
          ) : claimList.length === 0 ? (
            <EmptyState title="Утверждений пока нет" />
          ) : (
            claimList.map((claim) => (
              <div key={claim.id} className="rounded-lg border p-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge
                    variant={
                      claim.claim_type === "FACT"
                        ? "success"
                        : claim.claim_type === "OPINION"
                          ? "secondary"
                          : "warning"
                    }
                  >
                    {claim.claim_type}
                  </Badge>
                  {claim.verified ? (
                    <Badge variant="success">подтверждено</Badge>
                  ) : (
                    <Badge variant="outline">не подтверждено</Badge>
                  )}
                  <span className="text-xs text-muted-foreground">
                    {claim.source?.title}
                  </span>
                  {isOwner && !claim.verified ? (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => verifyClaim.mutate(claim.id)}
                      disabled={verifyClaim.isPending}
                    >
                      <CheckCheck className="h-3 w-3" /> Подтвердить
                    </Button>
                  ) : null}
                </div>
                <p className="mt-1">{claim.text}</p>
              </div>
            ))
          )}
        </CardContent>
      </Card>
    </div>
  );
}
