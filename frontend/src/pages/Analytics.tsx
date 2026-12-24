import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Clock,
  RefreshCw,
  Send,
} from "lucide-react";
import { useState } from "react";

import {
  ErrorState,
  LoadingState,
  PageHeader,
  StatCard,
} from "@/components/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { apiRequest } from "@/lib/api";
import { formatDate, formatNumber } from "@/lib/utils";
import { useAuthStore } from "@/stores/auth";
import type { AnalyticsOverview, HealthDetailed, JobBrief, PublishJob } from "@/types";

const COMPONENT_LABELS: Record<string, string> = {
  database: "База данных",
  hermes: "Hermes",
  telegram_bot: "Telegram-бот",
  publisher: "Публикатор",
  llm: "LLM",
  media: "Медиа-хранилище",
};

function statusVariant(status: string) {
  if (["ok", "configured", "published"].includes(status)) return "success" as const;
  if (["failed", "unavailable", "degraded"].includes(status)) return "danger" as const;
  if (["needs_review", "attention", "missing_root"].includes(status))
    return "warning" as const;
  return "secondary" as const;
}

function duration(seconds: number | null): string {
  if (seconds === null) return "—";
  if (seconds < 60) return `${Math.round(seconds)} с`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} мин`;
  return `${(seconds / 3600).toFixed(1)} ч`;
}

export function AnalyticsPage() {
  const [probeHermes, setProbeHermes] = useState(false);
  const isOwner = Boolean(useAuthStore((state) => state.user?.roles.includes("OWNER")));
  const queryClient = useQueryClient();

  const resolveJob = useMutation({
    mutationFn: ({
      id, outcome, messageId,
    }: { id: string; outcome: "published" | "failed"; messageId?: number }) =>
      apiRequest<PublishJob>(`/publishing/jobs/${id}/resolve`, {
        method: "POST",
        body: { outcome, telegram_message_id: messageId },
      }),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ["analytics-overview"] }),
        queryClient.invalidateQueries({ queryKey: ["health-detailed"] }),
        queryClient.invalidateQueries({ queryKey: ["posts"] }),
      ]),
  });

  function confirmPublished(job: JobBrief) {
    const value = window.prompt(
      `Проверьте адресат ${job.telegram_target ?? "(неизвестен)"} и найдите точно эту публикацию в Telegram. Только после проверки введите ID сообщения:`,
    );
    if (value === null) return;
    if (!/^\d+$/.test(value.trim()) || !Number.isSafeInteger(Number(value)) || Number(value) <= 0) {
      window.alert("Укажите положительный числовой ID сообщения Telegram.");
      return;
    }
    resolveJob.mutate({ id: job.id, outcome: "published", messageId: Number(value) });
  }

  function confirmFailed(job: JobBrief) {
    if (
      window.confirm(
        `Вы проверили адресат ${job.telegram_target ?? "(неизвестен)"} и уверены, что публикация не доставлена? Сверка разрешит повторную ручную публикацию, но ничего не отправит сама.`,
      )
    ) {
      resolveJob.mutate({ id: job.id, outcome: "failed" });
    }
  }

  const overview = useQuery({
    queryKey: ["analytics-overview"],
    queryFn: () => apiRequest<AnalyticsOverview>("/analytics/overview"),
  });

  const health = useQuery({
    queryKey: ["health-detailed", probeHermes],
    queryFn: () =>
      apiRequest<HealthDetailed>("/health/detailed", {
        params: { probe_hermes: probeHermes },
      }),
  });

  if (overview.isLoading) return <LoadingState />;
  if (overview.isError) {
    return (
      <ErrorState
        message={(overview.error as Error).message}
        onRetry={() => overview.refetch()}
      />
    );
  }
  const data = overview.data;
  if (!data) return null;

  const jobsByStatus = Object.entries(data.publishing.by_status).sort(
    (a, b) => b[1] - a[1],
  );
  const maxDaily = Math.max(
    1,
    ...data.publishing.daily.map(
      (day) => day.published + day.failed + day.needs_review,
    ),
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title="Аналитика"
        description="Внутренние метрики MANU: публикации, согласования, медиа и состояние систем. Охваты Telegram недоступны."
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              overview.refetch();
              health.refetch();
            }}
          >
            <RefreshCw className="h-4 w-4" /> Обновить
          </Button>
        }
      />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Опубликовано"
          value={formatNumber(data.publishing.by_status.published ?? 0)}
          hint={`Всего задач: ${formatNumber(data.publishing.jobs)}`}
          icon={<Send className="h-5 w-5" />}
        />
        <StatCard
          label="Успешность"
          value={
            data.publishing.success_rate_percent === null
              ? "—"
              : `${data.publishing.success_rate_percent}%`
          }
          hint="published / (published + failed)"
          icon={<CheckCircle2 className="h-5 w-5" />}
        />
        <StatCard
          label="Требуют сверки"
          value={formatNumber(data.publishing.needs_review)}
          hint="Неопределённый результат Telegram"
          icon={<AlertTriangle className="h-5 w-5" />}
        />
        <StatCard
          label="Активные approval"
          value={formatNumber(data.approvals.active)}
          hint={`Аннулировано: ${formatNumber(data.approvals.invalidated)}`}
          icon={<BarChart3 className="h-5 w-5" />}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Публикации за 7 дней</CardTitle>
            <CardDescription>
              Последняя публикация: {formatDate(data.publishing.last_published_at)} · среднее
              время от approval до публикации:{" "}
              {duration(data.publishing.avg_approval_to_publish_seconds)}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="flex items-end gap-2">
              {data.publishing.daily.map((day) => {
                const total = day.published + day.failed + day.needs_review;
                return (
                  <div key={day.date} className="flex flex-1 flex-col items-center gap-1">
                    <div className="flex h-32 w-full flex-col justify-end gap-0.5">
                      <div
                        className="w-full rounded-t bg-red-500/70"
                        style={{ height: `${(day.failed / maxDaily) * 100}%` }}
                        title={`failed: ${day.failed}`}
                      />
                      <div
                        className="w-full bg-amber-500/70"
                        style={{ height: `${(day.needs_review / maxDaily) * 100}%` }}
                        title={`needs_review: ${day.needs_review}`}
                      />
                      <div
                        className="w-full bg-emerald-500/70"
                        style={{ height: `${(day.published / maxDaily) * 100}%` }}
                        title={`published: ${day.published}`}
                      />
                    </div>
                    <span className="text-[10px] text-muted-foreground">
                      {day.date.slice(5)}
                    </span>
                    <span className="text-[10px] font-medium">{total}</span>
                  </div>
                );
              })}
            </div>
            <div className="mt-3 flex gap-3 text-xs text-muted-foreground">
              <span>🟢 published</span>
              <span>🟠 needs_review</span>
              <span>🔴 failed</span>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Задачи публикации</CardTitle>
            <CardDescription>Только внутренние статусы MANU.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {jobsByStatus.length === 0 ? (
              <p className="text-sm text-muted-foreground">Задач ещё нет.</p>
            ) : (
              jobsByStatus.map(([status, count]) => (
                <div key={status} className="flex items-center justify-between text-sm">
                  <Badge variant={statusVariant(status)}>{status}</Badge>
                  <span>{count}</span>
                </div>
              ))
            )}
            {data.publishing.needs_review_jobs.length > 0 ? (
              <div className="mt-3 space-y-1 rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 text-xs">
                <p className="font-medium text-amber-800 dark:text-amber-400">
                  Требуют ручной сверки
                </p>
                <p className="text-muted-foreground">
                  Перед решением проверьте именно указанный Telegram-канал. Пока результат
                  неизвестен, повторная отправка запрещена.
                </p>
                {data.publishing.needs_review_jobs.map((job) => (
                  <div key={job.id} className="space-y-1 border-t border-amber-500/20 pt-2">
                    <p className="font-medium">{job.post_title || "Без заголовка"}</p>
                    <p className="break-all text-muted-foreground">Задача: {job.id}</p>
                    <p className="text-muted-foreground">
                      Адресат: {job.telegram_target ?? "неизвестен (старые данные)"} ·{" "}
                      {formatDate(job.started_at ?? job.created_at)}
                    </p>
                    <p className="text-muted-foreground">{job.error ?? "Результат неизвестен"}</p>
                    {isOwner ? (
                      <div className="flex flex-wrap gap-1">
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={resolveJob.isPending}
                          onClick={() => confirmPublished(job)}
                        >
                          Подтвердить доставку
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={resolveJob.isPending}
                          onClick={() => confirmFailed(job)}
                        >
                          Подтвердить недоставку
                        </Button>
                      </div>
                    ) : null}
                  </div>
                ))}
                {resolveJob.isError ? (
                  <p className="text-destructive">{(resolveJob.error as Error).message}</p>
                ) : null}
              </div>
            ) : null}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="flex-row items-center justify-between">
          <div>
            <CardTitle>Состояние систем</CardTitle>
            <CardDescription>
              Расширенный health: БД, Hermes, бот, публикатор, LLM, диск.
            </CardDescription>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={() => setProbeHermes(true)}
            disabled={health.isFetching}
          >
            <Activity className="h-4 w-4" />
            {probeHermes ? "Опросить Hermes" : "Проверить Hermes"}
          </Button>
        </CardHeader>
        <CardContent className="space-y-3">
          {health.isLoading ? <LoadingState /> : null}
          {health.data ? (
            <>
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <Badge variant={statusVariant(health.data.status)}>
                  {health.data.status}
                </Badge>
                {health.data.attention ? (
                  <Badge variant="warning">есть задачи на сверку</Badge>
                ) : null}
                <span className="text-xs text-muted-foreground">
                  v{health.data.version} · {formatDate(health.data.generated_at)}
                </span>
              </div>
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {Object.entries(health.data.components).map(([name, component]) => {
                  const status = String(component.status ?? "unknown");
                  return (
                    <div key={name} className="rounded-lg border p-3 text-sm">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-muted-foreground">
                          {COMPONENT_LABELS[name] ?? name}
                        </span>
                        <Badge variant={statusVariant(status)}>{status}</Badge>
                      </div>
                      {typeof component.latency_ms === "number" ? (
                        <p className="mt-1 text-xs text-muted-foreground">
                          {component.latency_ms} мс
                        </p>
                      ) : null}
                      {typeof component.free_gb === "number" &&
                      typeof component.total_gb === "number" ? (
                        <p className="mt-1 text-xs text-muted-foreground">
                          свободно {component.free_gb} ГБ из {component.total_gb} ГБ
                        </p>
                      ) : null}
                      {typeof component.detail === "string" && component.detail ? (
                        <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">
                          {component.detail}
                        </p>
                      ) : null}
                    </div>
                  );
                })}
              </div>
              <div className="flex flex-wrap gap-4 text-xs text-muted-foreground">
                <span className="flex items-center gap-1">
                  <Clock className="h-3.5 w-3.5" /> sending:{" "}
                  {health.data.jobs.sending ?? 0}
                </span>
                <span className="flex items-center gap-1">
                  <AlertTriangle className="h-3.5 w-3.5" /> needs_review:{" "}
                  {health.data.jobs.needs_review ?? 0}
                </span>
                <span className="flex items-center gap-1">
                  <AlertTriangle className="h-3.5 w-3.5" /> Карточки на сверке:{" "}
                  {health.data.jobs.outbox_needs_review ?? 0}
                </span>
                <span className="flex items-center gap-1">
                  Ошибки карточек: {health.data.jobs.outbox_failed ?? 0}
                </span>
              </div>
            </>
          ) : null}
          {health.isError ? (
            <ErrorState
              message={(health.error as Error).message}
              onRetry={() => health.refetch()}
            />
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Ограничения данных</CardTitle>
        </CardHeader>
        <CardContent className="space-y-1 text-sm text-muted-foreground">
          {data.limitations.map((limitation) => (
            <p key={limitation}>• {limitation}</p>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}
