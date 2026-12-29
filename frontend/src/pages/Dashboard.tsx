import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  ArrowRight,
  BarChart3,
  Bot,
  Database,
  Image as ImageIcon,
  MessageSquareText,
  Sparkles,
} from "lucide-react";
import { Link } from "react-router-dom";

import {
  EmptyState,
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
import type {
  AnalysisReport,
  DashboardSummary,
  HermesHealth,
} from "@/types";

function StatusDot({ ok }: { ok: boolean }) {
  return (
    <span
      className={
        ok
          ? "inline-block h-2 w-2 rounded-full bg-emerald-500"
          : "inline-block h-2 w-2 rounded-full bg-amber-500"
      }
    />
  );
}

export function DashboardPage() {
  const summary = useQuery({
    queryKey: ["dashboard-summary"],
    queryFn: () => apiRequest<DashboardSummary>("/dashboard/summary"),
  });

  const hermes = useQuery({
    queryKey: ["hermes-health"],
    queryFn: () => apiRequest<HermesHealth>("/hermes/health"),
    retry: false,
    refetchInterval: 30_000,
  });

  const channelId = summary.data?.channel?.id;
  const report = useQuery({
    queryKey: ["analysis-report", channelId],
    queryFn: () =>
      apiRequest<AnalysisReport>("/analysis/report", {
        params: { channel_id: channelId },
      }),
    enabled: Boolean(channelId),
    retry: false,
  });

  if (summary.isLoading) return <LoadingState />;
  if (summary.isError) {
    return (
      <ErrorState
        message={(summary.error as Error).message}
        onRetry={() => summary.refetch()}
      />
    );
  }

  const data = summary.data;
  if (!data) return null;

  const rubricEntries = Object.entries(report.data?.rubric_distribution ?? {}).sort(
    (a, b) => b[1] - a[1],
  );
  const maxRubric = rubricEntries[0]?.[1] ?? 1;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Dashboard"
        description={data.channel
          ? `Статистика основного канала ${data.channel.username ? "@" + data.channel.username : data.channel.title}`
          : "Основной канал не найден"}
        actions={
          <>
            <Button asChild variant="outline" size="sm">
              <Link to="/history">
                <MessageSquareText className="h-4 w-4" />
                История
              </Link>
            </Button>
            <Button asChild size="sm">
              <Link to="/assistant">
                <Sparkles className="h-4 w-4" />
                AI Assistant
              </Link>
            </Button>
          </>
        }
      />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Сообщений в архиве"
          value={formatNumber(data.messages.total)}
          hint={`С текстом: ${formatNumber(data.messages.with_text)}`}
          icon={<MessageSquareText className="h-5 w-5" />}
        />
        <StatCard
          label="Классифицировано"
          value={formatNumber(data.analysis.classified)}
          hint={`Рубрик: ${data.analysis.rubrics} · сегментов: ${data.analysis.segments}`}
          icon={<BarChart3 className="h-5 w-5" />}
        />
        <StatCard
          label="Медиа"
          value={formatNumber(data.media.total)}
          hint={`Скопировано в хранилище: ${formatNumber(data.media.copied)}`}
          icon={<ImageIcon className="h-5 w-5" />}
        />
        <StatCard
          label="Идеи"
          value={formatNumber(data.ideas.total)}
          hint={Object.entries(data.ideas.by_status)
            .map(([status, count]) => `${status}: ${count}`)
            .join(" · ") || "Пока нет идей"}
          icon={<Bot className="h-5 w-5" />}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Канал и импорт</CardTitle>
            <CardDescription>
              Последняя загрузка архива основного канала.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {data.channel ? (
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <span className="font-medium">{data.channel.title}</span>
                <Badge variant="secondary">
                  ID {data.channel.telegram_id}
                </Badge>
                {data.channel.username ? (
                  <Badge variant="outline">@{data.channel.username}</Badge>
                ) : null}
              </div>
            ) : (
              <EmptyState
                title="Основной канал не найден"
                description="Проверьте ID основного канала и импортируйте его архив в разделе «История канала»."
                action={
                  <Button asChild size="sm">
                    <Link to="/history">Перейти к импорту</Link>
                  </Button>
                }
              />
            )}

            <div className="grid gap-3 text-sm sm:grid-cols-3">
              <div className="rounded-lg border p-3">
                <p className="text-xs text-muted-foreground">Запусков импорта</p>
                <p className="text-lg font-semibold">
                  {formatNumber(data.import_stats.batches)}
                </p>
              </div>
              <div className="rounded-lg border p-3">
                <p className="text-xs text-muted-foreground">Последний статус</p>
                <p className="text-lg font-semibold">
                  {data.import_stats.last_status ?? "—"}
                </p>
              </div>
              <div className="rounded-lg border p-3">
                <p className="text-xs text-muted-foreground">Завершён</p>
                <p className="text-sm font-medium">
                  {formatDate(data.import_stats.last_finished_at)}
                </p>
              </div>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Состояние систем</CardTitle>
            <CardDescription>Без секретов и скрытых проверок.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-muted-foreground">
                <Database className="h-4 w-4" /> База данных
              </span>
              <span className="flex items-center gap-2">
                <StatusDot ok={data.status.database === "ok"} />
                {data.status.database}
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-muted-foreground">
                <Activity className="h-4 w-4" /> Hermes
              </span>
              <span className="flex items-center gap-2">
                <StatusDot ok={Boolean(hermes.data?.ok)} />
                {hermes.isLoading
                  ? "проверка…"
                  : hermes.data?.ok
                    ? "доступен"
                    : hermes.data?.status ?? "недоступен"}
              </span>
            </div>
            <div className="space-y-1">
              <div className="flex items-center justify-between gap-2">
                <span className="text-muted-foreground">Текстовая LLM</span>
                <Badge variant={data.status.llm_configured ? "success" : "warning"}>
                  {data.status.llm_configured ? "настроена" : "не настроена"}
                </Badge>
              </div>
              {data.status.llm_model ? (
                <p className="break-all text-xs text-muted-foreground">
                  {data.status.llm_model}
                  {data.status.llm_source === "database" ? " · из базы" : " · из .env"}
                </p>
              ) : null}
              {data.status.llm_configured ? (
                <p className="text-xs text-muted-foreground">
                  Соединение здесь не проверяется.{" "}
                  <Link to="/models" className="underline underline-offset-2">Модели</Link>
                </p>
              ) : null}
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Аутентификация</span>
              <Badge variant={data.status.auth_required ? "success" : "outline"}>
                {data.status.auth_required ? "включена" : "dev-режим"}
              </Badge>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Brand Voice</span>
              <Badge variant={data.analysis.brand_voice ? "success" : "warning"}>
                {data.analysis.brand_voice ? "построен" : "нет"}
              </Badge>
            </div>
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader className="flex-row items-center justify-between">
            <div>
              <CardTitle>Распределение по рубрикам</CardTitle>
              <CardDescription>
                {report.data
                  ? `${report.data.classification_method} · покрытие ${report.data.classified_percent}%`
                  : "По сообщениям основного канала"}
              </CardDescription>
            </div>
            <Button asChild variant="ghost" size="sm">
              <Link to="/analysis">
                Подробнее <ArrowRight className="h-4 w-4" />
              </Link>
            </Button>
          </CardHeader>
          <CardContent>
            {report.isError ? (
              <ErrorState message={report.error.message} onRetry={() => report.refetch()} />
            ) : report.isLoading ? <LoadingState /> : !channelId ? (
              <EmptyState title="Рубрики появятся после импорта основного канала" />
            ) : rubricEntries.length === 0 ? (
              <EmptyState
                title="Нет классифицированных сообщений"
                description="Запустите эвристическую или LLM-классификацию в разделе «Анализ канала»."
              />
            ) : (
              <div className="space-y-3">
                {rubricEntries.map(([name, count]) => (
                  <div key={name} className="space-y-1">
                    <div className="flex items-center justify-between text-sm">
                      <span>{name}</span>
                      <span className="text-muted-foreground">{count}</span>
                    </div>
                    <div className="h-2 overflow-hidden rounded-full bg-muted">
                      <div
                        className="h-full rounded-full bg-primary"
                        style={{ width: `${Math.max(4, (count / maxRubric) * 100)}%` }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Быстрые действия</CardTitle>
            <CardDescription>Только реализованные функции.</CardDescription>
          </CardHeader>
          <CardContent className="grid gap-2">
            <Button asChild variant="outline" className="justify-between">
              <Link to="/analysis">
                Анализ и Brand Voice <ArrowRight className="h-4 w-4" />
              </Link>
            </Button>
            <Button asChild variant="outline" className="justify-between">
              <Link to="/assistant">
                Спросить AI <ArrowRight className="h-4 w-4" />
              </Link>
            </Button>
            <Button asChild variant="outline" className="justify-between">
              <Link to="/media">
                Медиатека <ArrowRight className="h-4 w-4" />
              </Link>
            </Button>
            <Button asChild variant="outline" className="justify-between">
              <Link to="/audit">
                Журнал действий <ArrowRight className="h-4 w-4" />
              </Link>
            </Button>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
