import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, RefreshCw, Trash2 } from "lucide-react";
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
import type {
  Channel,
  ContentPlanItem,
  ContentPlanProportions,
  Rubric,
  Segment,
} from "@/types";

const STATUSES = ["planned", "in_progress", "done", "cancelled"] as const;

const STATUS_LABEL: Record<string, string> = {
  planned: "запланировано",
  in_progress: "в работе",
  done: "готово",
  cancelled: "отменено",
};

function statusVariant(status: string) {
  if (status === "done") return "success" as const;
  if (status === "in_progress") return "warning" as const;
  if (status === "cancelled") return "danger" as const;
  return "secondary" as const;
}

function toLocalInput(date: Date): string {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`;
}

export function ContentPlanPage() {
  const queryClient = useQueryClient();
  const [channelId, setChannelId] = useState("");
  const [form, setForm] = useState({
    planned_date: toLocalInput(new Date(Date.now() + 24 * 3600 * 1000)),
    title: "",
    description: "",
    rubric_id: "",
    segment_id: "",
  });
  const [notice, setNotice] = useState<string | null>(null);

  const channels = useQuery({
    queryKey: ["channels"],
    queryFn: () => apiRequest<Channel[]>("/channels"),
    staleTime: 30_000,
  });
  const rubrics = useQuery({
    queryKey: ["rubrics"],
    queryFn: () => apiRequest<Rubric[]>("/analysis/rubrics"),
  });
  const segments = useQuery({
    queryKey: ["segments"],
    queryFn: () => apiRequest<Segment[]>("/analysis/segments"),
  });

  const channelList = channels.data ?? [];
  const selectedChannel = channelId || channelList[0]?.id || "";

  const plan = useQuery({
    queryKey: ["content-plan", selectedChannel],
    queryFn: () =>
      apiRequest<ContentPlanItem[]>("/content-plan", {
        params: { channel_id: selectedChannel, limit: 200 },
      }),
    enabled: Boolean(selectedChannel),
  });

  const proportions = useQuery({
    queryKey: ["content-plan-proportions", selectedChannel],
    queryFn: () =>
      apiRequest<ContentPlanProportions>("/content-plan/proportions", {
        params: { channel_id: selectedChannel, days: 30 },
      }),
    enabled: Boolean(selectedChannel),
  });

  const createItem = useMutation({
    mutationFn: () =>
      apiRequest<ContentPlanItem>("/content-plan", {
        method: "POST",
        body: {
          channel_id: selectedChannel,
          planned_date: new Date(form.planned_date).toISOString(),
          title: form.title.trim(),
          description: form.description.trim() || null,
          rubric_id: form.rubric_id || null,
          segment_id: form.segment_id || null,
        },
      }),
    onSuccess: () => {
      setNotice("Пункт плана добавлен");
      setForm({ ...form, title: "", description: "" });
      queryClient.invalidateQueries({ queryKey: ["content-plan", selectedChannel] });
      queryClient.invalidateQueries({
        queryKey: ["content-plan-proportions", selectedChannel],
      });
    },
    onError: (error: Error) => setNotice(`Ошибка: ${error.message}`),
  });

  const updateStatus = useMutation({
    mutationFn: ({ itemId, status }: { itemId: string; status: string }) =>
      apiRequest<ContentPlanItem>(`/content-plan/${itemId}`, {
        method: "PATCH",
        body: { status },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["content-plan", selectedChannel] });
      queryClient.invalidateQueries({
        queryKey: ["content-plan-proportions", selectedChannel],
      });
    },
    onError: (error: Error) => setNotice(`Ошибка: ${error.message}`),
  });

  const deleteItem = useMutation({
    mutationFn: (itemId: string) =>
      apiRequest<void>(`/content-plan/${itemId}`, { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["content-plan", selectedChannel] });
      queryClient.invalidateQueries({
        queryKey: ["content-plan-proportions", selectedChannel],
      });
    },
    onError: (error: Error) => setNotice(`Ошибка: ${error.message}`),
  });

  const rubricList = rubrics.data ?? [];
  const segmentList = segments.data ?? [];
  const items = plan.data ?? [];
  const share = proportions.data;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Контент-план"
        description="План публикаций и пропорции рубрик: цель (доля рубрики), план (пункты плана) и факт (опубликованные посты за 30 дней)."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <select
              className="h-9 rounded-md border border-input bg-background px-3 text-sm"
              value={selectedChannel}
              onChange={(event) => setChannelId(event.target.value)}
            >
              {channelList.map((channel) => (
                <option key={channel.id} value={channel.id}>
                  {channel.title || channel.username || channel.id}
                </option>
              ))}
            </select>
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                plan.refetch();
                proportions.refetch();
              }}
            >
              <RefreshCw className="h-4 w-4" /> Обновить
            </Button>
          </div>
        }
      />

      {notice ? (
        <p className="rounded-lg border bg-muted/40 px-4 py-2 text-sm">{notice}</p>
      ) : null}

      {share ? (
        <Card>
          <CardHeader>
            <CardTitle>Пропорции рубрик</CardTitle>
            <CardDescription>
              План: {share.planned_total} пунктов впереди · Факт: {share.published_total} публикаций
              за {share.days} дней
            </CardDescription>
          </CardHeader>
          <CardContent className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b text-left text-xs uppercase text-muted-foreground">
                  <th className="py-2">Рубрика</th>
                  <th className="py-2">Цель, %</th>
                  <th className="py-2">План</th>
                  <th className="py-2">План, %</th>
                  <th className="py-2">Факт</th>
                  <th className="py-2">Факт, %</th>
                </tr>
              </thead>
              <tbody>
                {share.rows.map((row) => (
                  <tr
                    key={row.rubric_id ?? "none"}
                    className="border-b last:border-0"
                  >
                    <td className="py-2 font-medium">{row.name ?? "—"}</td>
                    <td className="py-2">{row.target_percent ?? "—"}</td>
                    <td className="py-2">{row.planned}</td>
                    <td className="py-2">{row.planned_percent}</td>
                    <td className="py-2">{row.published}</td>
                    <td className="py-2">{row.published_percent}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Новый пункт плана</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-2">
          <label className="space-y-1 text-sm">
            <span className="text-muted-foreground">Дата и время</span>
            <Input
              type="datetime-local"
              value={form.planned_date}
              onChange={(event) => setForm({ ...form, planned_date: event.target.value })}
            />
          </label>
          <Input
            placeholder="Заголовок"
            value={form.title}
            onChange={(event) => setForm({ ...form, title: event.target.value })}
          />
          <Textarea
            className="md:col-span-2"
            placeholder="Описание (необязательно)"
            value={form.description}
            onChange={(event) => setForm({ ...form, description: event.target.value })}
          />
          <label className="space-y-1 text-sm">
            <span className="text-muted-foreground">Рубрика</span>
            <select
              className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
              value={form.rubric_id}
              onChange={(event) => setForm({ ...form, rubric_id: event.target.value })}
            >
              <option value="">— без рубрики —</option>
              {rubricList.map((rubric) => (
                <option key={rubric.id} value={rubric.id}>
                  {rubric.name}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-sm">
            <span className="text-muted-foreground">Сегмент</span>
            <select
              className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
              value={form.segment_id}
              onChange={(event) => setForm({ ...form, segment_id: event.target.value })}
            >
              <option value="">— без сегмента —</option>
              {segmentList.map((segment) => (
                <option key={segment.id} value={segment.id}>
                  {segment.code} — {segment.name}
                </option>
              ))}
            </select>
          </label>
          <div className="md:col-span-2">
            <Button
              onClick={() => createItem.mutate()}
              disabled={createItem.isPending || !selectedChannel || form.title.trim().length < 2}
            >
              <Plus className="h-4 w-4" /> Добавить в план
            </Button>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>План</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          {!selectedChannel ? (
            <EmptyState title="Нет канала" description="Сначала добавьте канал." />
          ) : plan.isLoading ? (
            <LoadingState />
          ) : plan.isError ? (
            <ErrorState message={(plan.error as Error).message} onRetry={() => plan.refetch()} />
          ) : items.length === 0 ? (
            <EmptyState
              title="План пуст"
              description="Добавьте первый пункт — и следите за пропорциями рубрик."
            />
          ) : (
            items.map((item) => (
              <div key={item.id} className="rounded-lg border p-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{item.title}</span>
                  <Badge variant={statusVariant(item.status)}>
                    {STATUS_LABEL[item.status] ?? item.status}
                  </Badge>
                  <span className="text-xs text-muted-foreground">
                    {formatDate(item.planned_date)}
                  </span>
                  <div className="ml-auto flex items-center gap-2">
                    <select
                      className="h-8 rounded-md border border-input bg-background px-2 text-xs"
                      value={item.status}
                      onChange={(event) =>
                        updateStatus.mutate({ itemId: item.id, status: event.target.value })
                      }
                    >
                      {STATUSES.map((status) => (
                        <option key={status} value={status}>
                          {STATUS_LABEL[status]}
                        </option>
                      ))}
                    </select>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => deleteItem.mutate(item.id)}
                      disabled={deleteItem.isPending}
                    >
                      <Trash2 className="h-3 w-3" />
                    </Button>
                  </div>
                </div>
                {item.description ? (
                  <p className="mt-1 text-muted-foreground">{item.description}</p>
                ) : null}
              </div>
            ))
          )}
        </CardContent>
      </Card>
    </div>
  );
}
