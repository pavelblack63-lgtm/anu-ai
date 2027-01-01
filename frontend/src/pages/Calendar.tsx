import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, ChevronLeft, ChevronRight } from "lucide-react";
import { useMemo, useState } from "react";

import {
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
} from "@/components/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { apiRequest } from "@/lib/api";
import type { Post } from "@/types";

const WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
const moscow = "Europe/Moscow";
const moscowDay = new Intl.DateTimeFormat("sv-SE", { timeZone: moscow, dateStyle: "short" });
const moscowTime = new Intl.DateTimeFormat("ru-RU", {
  timeZone: moscow, hour: "2-digit", minute: "2-digit", second: "2-digit",
});

function todayInMoscow(): Date {
  const [year, month, day] = moscowDay.format(new Date()).split("-").map(Number);
  return new Date(year, month - 1, day);
}


function pad(value: number): string {
  return String(value).padStart(2, "0");
}

function isoDate(date: Date): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function startOfMonth(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), 1);
}

/** 42 дня сетки, начиная с понедельника. */
function buildGrid(month: Date): Date[] {
  const first = startOfMonth(month);
  const offset = (first.getDay() + 6) % 7;
  const start = new Date(first.getFullYear(), first.getMonth(), 1 - offset);
  return Array.from({ length: 42 }, (_, index) => {
    const day = new Date(start);
    day.setDate(start.getDate() + index);
    return day;
  });
}

function statusDot(status: string): string {
  if (status === "APPROVED" || status === "SCHEDULED") return "bg-emerald-500";
  if (status === "IN_REVIEW" || status === "REVISION") return "bg-amber-500";
  if (status === "REJECTED" || status === "CANCELLED") return "bg-destructive";
  return "bg-muted-foreground";
}

export function CalendarPage() {
  const queryClient = useQueryClient();
  const [month, setMonth] = useState(() => startOfMonth(todayInMoscow()));
  const [dragging, setDragging] = useState<string | null>(null);
  const [overDay, setOverDay] = useState<string | null>(null);
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string } | null>(
    null,
  );

  const grid = useMemo(() => buildGrid(month), [month]);
  const from = isoDate(grid[0]);
  const to = isoDate(grid[grid.length - 1]);

  const calendar = useQuery({
    queryKey: ["calendar", from, to],
    queryFn: () =>
      apiRequest<Post[]>("/calendar", {
        params: { date_from: from + "T00:00:00+03:00", date_to: to + "T23:59:59.999999+03:00" },
      }),
  });

  const byDay = useMemo(() => {
    const map = new Map<string, Post[]>();
    for (const post of calendar.data ?? []) {
      if (!post.scheduled_at) continue;
      const key = moscowDay.format(new Date(post.scheduled_at));
      const list = map.get(key) ?? [];
      list.push(post);
      map.set(key, list);
    }
    return map;
  }, [calendar.data]);

  const move = useMutation({
    mutationFn: ({ post, day }: { post: Post; day: string }) => {
      const time = post.scheduled_at ? moscowTime.format(new Date(post.scheduled_at)) : "12:00:00";
      const scheduled = `${day}T${time}+03:00`;
      return apiRequest<Post>(`/posts/${post.id}/schedule`, {
        method: "POST",
        body: { scheduled_at: scheduled },
      });
    },
    onSuccess: (post) => {
      setMessage({
        kind: "ok",
        text: `«${post.title || "Без заголовка"}» перенесена на ${post.scheduled_at ? new Date(post.scheduled_at).toLocaleString("ru-RU", {
          timeZone: moscow, dateStyle: "short", timeStyle: "short",
        }) : "—"} по Москве. Согласование сброшено (если было) — требуется повторное.`,
      });
      queryClient.invalidateQueries({ queryKey: ["calendar"] });
      queryClient.invalidateQueries({ queryKey: ["posts"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
    },
    onError: (error) => setMessage({ kind: "error", text: (error as Error).message }),
  });

  const shiftMonth = (delta: number) => {
    setMonth(new Date(month.getFullYear(), month.getMonth() + delta, 1));
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Календарь"
        description="Время московское. Перетащите публикацию на другой день. Перенос времени аннулирует согласование."
        actions={
          <div className="flex items-center gap-1">
            <Button variant="outline" size="icon" onClick={() => shiftMonth(-1)} aria-label="Предыдущий месяц">
              <ChevronLeft className="h-4 w-4" />
            </Button>
            <Button variant="outline" size="sm" onClick={() => setMonth(startOfMonth(todayInMoscow()))}>
              Сегодня
            </Button>
            <Button variant="outline" size="icon" onClick={() => shiftMonth(1)} aria-label="Следующий месяц">
              <ChevronRight className="h-4 w-4" />
            </Button>
          </div>
        }
      />

      <div className="flex items-center gap-2">
        <CalendarDays className="h-4 w-4 text-muted-foreground" />
        <p className="text-sm font-medium">
          {month.toLocaleDateString("ru-RU", { month: "long", year: "numeric" })}
        </p>
        <Badge variant="outline">{calendar.data?.length ?? 0} публикаций</Badge>
      </div>

      {message ? (
        <p
          className={
            message.kind === "ok"
              ? "rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm text-emerald-700 dark:text-emerald-400"
              : "rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive"
          }
        >
          {message.text}
        </p>
      ) : null}

      {calendar.isLoading ? <LoadingState /> : null}
      {calendar.isError ? (
        <ErrorState
          message={(calendar.error as Error).message}
          onRetry={() => calendar.refetch()}
        />
      ) : null}

      <Card>
        <CardContent className="p-2 sm:p-4">
          <div className="grid grid-cols-7 gap-1 text-center text-xs font-medium text-muted-foreground">
            {WEEKDAYS.map((day) => (
              <div key={day} className="py-1">
                {day}
              </div>
            ))}
          </div>
          <div className="grid grid-cols-7 gap-1">
            {grid.map((day) => {
              const key = isoDate(day);
              const posts = byDay.get(key) ?? [];
              const inMonth = day.getMonth() === month.getMonth();
              const isToday = key === isoDate(todayInMoscow());
              return (
                <div
                  key={key}
                  onDragOver={(event) => {
                    event.preventDefault();
                    setOverDay(key);
                  }}
                  onDragLeave={() => setOverDay((current) => (current === key ? null : current))}
                  onDrop={(event) => {
                    event.preventDefault();
                    setOverDay(null);
                    const id = event.dataTransfer.getData("text/plain") || dragging;
                    setDragging(null);
                    if (!id) return;
                    const post = (calendar.data ?? []).find((item) => item.id === id);
                    if (post) move.mutate({ post, day: key });
                  }}
                  className={`min-h-28 rounded-lg border p-1.5 transition-colors ${
                    inMonth ? "bg-card" : "bg-muted/20"
                  } ${overDay === key ? "border-primary bg-primary/5" : ""} ${
                    isToday ? "ring-1 ring-primary/40" : ""
                  }`}
                >
                  <div
                    className={`mb-1 text-right text-xs ${
                      inMonth ? "text-foreground" : "text-muted-foreground/60"
                    }`}
                  >
                    {day.getDate()}
                  </div>
                  <div className="space-y-1">
                    {posts.map((post) => (
                      <div
                        key={post.id}
                        draggable
                        onDragStart={(event) => {
                          setDragging(post.id);
                          event.dataTransfer.setData("text/plain", post.id);
                          event.dataTransfer.effectAllowed = "move";
                        }}
                        onDragEnd={() => setDragging(null)}
                        className="cursor-grab rounded-md border bg-background p-1.5 text-left shadow-sm active:cursor-grabbing"
                        title={`${post.title} · ${post.status}`}
                      >
                        <div className="flex items-center gap-1">
                          <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${statusDot(post.status)}`} />
                          <span className="truncate text-[11px] font-medium">
                            {post.title || "Без заголовка"}
                          </span>
                        </div>
                        <div className="mt-0.5 flex items-center justify-between text-[10px] text-muted-foreground">
                          <span>{post.scheduled_at && moscowTime.format(new Date(post.scheduled_at)).slice(0, 5)}</span>
                          <span>{post.status}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
        </CardContent>
      </Card>

      {(calendar.data ?? []).length === 0 && !calendar.isLoading ? (
        <EmptyState
          title="В этом месяце публикаций нет"
          description="Создайте черновик с датой в разделе «Публикации»."
        />
      ) : null}
    </div>
  );
}
