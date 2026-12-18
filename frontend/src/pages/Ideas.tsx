import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Lightbulb, RefreshCw, Sparkles } from "lucide-react";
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
import { Input } from "@/components/ui/input";
import { apiRequest } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import type { Channel, ContentIdea } from "@/types";

function statusVariant(status: string) {
  if (["proposed"].includes(status)) return "secondary" as const;
  if (["approved", "in_progress", "used"].includes(status)) return "success" as const;
  if (["rejected", "archived"].includes(status)) return "danger" as const;
  return "outline" as const;
}

export function IdeasPage() {
  const queryClient = useQueryClient();
  const [channelId, setChannelId] = useState<string>("");
  const [count, setCount] = useState(5);
  const [notice, setNotice] = useState<string | null>(null);

  const channels = useQuery({
    queryKey: ["channels"],
    queryFn: () => apiRequest<Channel[]>("/channels"),
    staleTime: 30_000,
  });

  const channelList = channels.data ?? [];
  const selectedChannel = channelId || channelList[0]?.id || "";

  const ideas = useQuery({
    queryKey: ["ideas", selectedChannel],
    queryFn: () =>
      apiRequest<ContentIdea[]>("/analysis/ideas", {
        params: { channel_id: selectedChannel || undefined, limit: 100 },
      }),
    enabled: Boolean(selectedChannel),
  });

  const generate = useMutation({
    mutationFn: () =>
      apiRequest<ContentIdea[]>("/analysis/ideas/generate", {
        method: "POST",
        body: { channel_id: selectedChannel, count },
      }),
    onSuccess: (created) => {
      setNotice(`Сгенерировано идей: ${created.length}`);
      queryClient.invalidateQueries({ queryKey: ["ideas", selectedChannel] });
    },
    onError: (error: Error) => setNotice(`Ошибка генерации: ${error.message}`),
  });

  const ideaList = ideas.data ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Идеи контента"
        description="Генерация идей через AI-исполнителя (Hermes / LLM) и ручной список предложений."
        actions={
          <Button variant="outline" size="sm" onClick={() => ideas.refetch()} disabled={ideas.isFetching}>
            <RefreshCw className="h-4 w-4" /> Обновить
          </Button>
        }
      />

      {notice ? (
        <p className="rounded-lg border bg-muted/40 px-4 py-2 text-sm">{notice}</p>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Сгенерировать идеи</CardTitle>
          <CardDescription>Нужен настроенный AI-исполнитель (иначе 503).</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap items-end gap-3">
          <label className="space-y-1 text-sm">
            <span className="text-muted-foreground">Канал</span>
            <select
              className="h-9 min-w-[240px] rounded-md border border-input bg-background px-3 text-sm"
              value={selectedChannel}
              onChange={(event) => setChannelId(event.target.value)}
            >
              {channelList.map((channel) => (
                <option key={channel.id} value={channel.id}>
                  {channel.title || channel.username || channel.id}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-sm">
            <span className="text-muted-foreground">Сколько идей</span>
            <Input
              type="number"
              min={1}
              max={20}
              value={count}
              className="w-24"
              onChange={(event) => setCount(Number(event.target.value))}
            />
          </label>
          <Button
            onClick={() => generate.mutate()}
            disabled={!selectedChannel || generate.isPending}
          >
            <Sparkles className="h-4 w-4" /> Сгенерировать
          </Button>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Lightbulb className="h-4 w-4" /> Список идей
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          {!selectedChannel ? (
            <EmptyState title="Нет канала" description="Сначала добавьте канал." />
          ) : ideas.isLoading ? (
            <LoadingState />
          ) : ideas.isError ? (
            <ErrorState message={(ideas.error as Error).message} onRetry={() => ideas.refetch()} />
          ) : ideaList.length === 0 ? (
            <EmptyState
              title="Идей пока нет"
              description="Сгенерируйте идеи или добавьте их вручную."
            />
          ) : (
            ideaList.map((idea) => (
              <div key={idea.id} className="rounded-lg border p-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{idea.title}</span>
                  <Badge variant={statusVariant(idea.status)}>{idea.status}</Badge>
                  {idea.format ? <Badge variant="outline">{idea.format}</Badge> : null}
                  {idea.needs_research ? <Badge variant="warning">research</Badge> : null}
                  {idea.needs_image ? <Badge variant="warning">image</Badge> : null}
                  <span className="text-xs text-muted-foreground">
                    приоритет {idea.priority} · {formatDate(idea.created_at)}
                  </span>
                </div>
                <p className="mt-1 whitespace-pre-wrap text-muted-foreground">{idea.description}</p>
                {idea.goal ? (
                  <p className="mt-1 text-xs text-muted-foreground">Цель: {idea.goal}</p>
                ) : null}
              </div>
            ))
          )}
        </CardContent>
      </Card>
    </div>
  );
}
