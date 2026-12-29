import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BrainCircuit, Layers, RefreshCw, Sparkles } from "lucide-react";
import { useState } from "react";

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
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { usePrimaryChannel } from "@/hooks/usePrimaryChannel";
import { apiRequest } from "@/lib/api";
import { formatDate, formatNumber } from "@/lib/utils";
import type {
  AnalysisReport,
  BrandVoiceProfile,
  Rubric,
  Segment,
} from "@/types";

export function AnalysisPage() {
  const queryClient = useQueryClient();
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string } | null>(
    null,
  );

  const primary = usePrimaryChannel();
  const channelId = primary.data?.id;

  const report = useQuery({
    queryKey: ["analysis-report", channelId],
    queryFn: () =>
      apiRequest<AnalysisReport>("/analysis/report", {
        params: { channel_id: channelId },
      }),
    enabled: Boolean(channelId),
  });

  const rubrics = useQuery({
    queryKey: ["rubrics"],
    queryFn: () => apiRequest<Rubric[]>("/analysis/rubrics"),
  });

  const segments = useQuery({
    queryKey: ["segments"],
    queryFn: () => apiRequest<Segment[]>("/analysis/segments"),
  });

  const brandVoice = useQuery({
    queryKey: ["brand-voice", channelId],
    queryFn: () =>
      apiRequest<BrandVoiceProfile | null>("/analysis/brand-voice", {
        params: { channel_id: channelId },
      }),
    enabled: Boolean(channelId),
  });

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ["analysis-report"] });
    queryClient.invalidateQueries({ queryKey: ["rubrics"] });
    queryClient.invalidateQueries({ queryKey: ["segments"] });
    queryClient.invalidateQueries({ queryKey: ["brand-voice"] });
    queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
  };

  const onError = (error: unknown) => {
    setMessage({ kind: "error", text: (error as Error).message });
  };

  const bootstrap = useMutation({
    mutationFn: () => apiRequest("/analysis/bootstrap", { method: "POST" }),
    onSuccess: () => {
      setMessage({ kind: "ok", text: "Базовые рубрики и сегменты созданы." });
      refreshAll();
    },
    onError,
  });

  const classify = useMutation({
    mutationFn: () =>
      apiRequest<AnalysisReport>("/analysis/classify", {
        method: "POST",
        params: { channel_id: channelId },
      }),
    onSuccess: (data) => {
      setMessage({
        kind: "ok",
        text: `Классификация завершена: ${data.messages_classified} из ${data.messages_with_text} (${data.classified_percent}%).`,
      });
      refreshAll();
    },
    onError,
  });

  const classifyLlm = useMutation({
    mutationFn: () =>
      apiRequest("/analysis/classify-llm", {
        method: "POST",
        params: { channel_id: channelId, batch_size: 20 },
      }),
    onSuccess: () => {
      setMessage({ kind: "ok", text: "LLM-классификация выполнена." });
      refreshAll();
    },
    onError,
  });

  const buildVoice = useMutation({
    mutationFn: () =>
      apiRequest<BrandVoiceProfile>("/analysis/brand-voice", {
        method: "POST",
        params: { channel_id: channelId },
      }),
    onSuccess: () => {
      setMessage({ kind: "ok", text: "Brand Voice Profile построен." });
      refreshAll();
    },
    onError,
  });

  const data = report.data;
  const rubricEntries = Object.entries(data?.rubric_distribution ?? {}).sort(
    (a, b) => b[1] - a[1],
  );
  const totalRubric = rubricEntries.reduce((sum, [, count]) => sum + count, 0);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Анализ канала"
        description="Рубрикатор, сегменты, тематическое профилирование и Brand Voice. Эвристика честно помечена как эвристика."
        actions={
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={() => bootstrap.mutate()}
              disabled={bootstrap.isPending}
            >
              <Layers className="h-4 w-4" />
              Справочники
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => classify.mutate()}
              disabled={!channelId || classify.isPending}
            >
              <RefreshCw className="h-4 w-4" />
              Эвристика
            </Button>
            <Button
              size="sm"
              onClick={() => buildVoice.mutate()}
              disabled={!channelId || buildVoice.isPending}
            >
              <Sparkles className="h-4 w-4" />
              Brand Voice
            </Button>
          </>
        }
      />

      {message ? (
        <div
          className={
            message.kind === "ok"
              ? "rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm text-emerald-700 dark:text-emerald-400"
              : "rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive"
          }
        >
          {message.text}
        </div>
      ) : null}

      {primary.isError ? (
        <ErrorState message={primary.error.message} onRetry={() => primary.refetch()} />
      ) : primary.isLoading ? <LoadingState /> : !channelId ? (
        <EmptyState
          title="Основной канал не найден"
          description="Проверьте ID основного канала и импортируйте его архив в разделе «История канала»."
        />
      ) : report.isLoading ? (
        <LoadingState />
      ) : report.isError ? (
        <ErrorState
          message={(report.error as Error).message}
          onRetry={() => report.refetch()}
        />
      ) : data ? (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="Сообщений всего"
              value={formatNumber(data.total_messages)}
              hint={`С текстом: ${formatNumber(data.messages_with_text)}`}
              icon={<BrainCircuit className="h-5 w-5" />}
            />
            <StatCard
              label="Классифицировано"
              value={formatNumber(data.messages_classified)}
              hint={`${data.classified_percent}% от текстовых`}
            />
            <StatCard
              label="Без метки"
              value={formatNumber(data.unclassified)}
              hint={`Метод: ${data.classification_method}`}
            />
            <StatCard
              label="Brand Voice"
              value={brandVoice.data ? "есть" : "нет"}
              hint={brandVoice.data ? formatDate(brandVoice.data.updated_at) : "Постройте профиль"}
            />
          </div>

          {data.warnings.length > 0 ? (
            <div className="space-y-2">
              {data.warnings.map((warning) => (
                <p
                  key={warning}
                  className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-800 dark:text-amber-400"
                >
                  {warning}
                </p>
              ))}
            </div>
          ) : null}

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>Распределение по рубрикам</CardTitle>
                <CardDescription>
                  Сумма может быть меньше классифицированных: часть меток имеет только сегмент.
                </CardDescription>
              </CardHeader>
              <CardContent>
                {rubricEntries.length === 0 ? (
                  <p className="text-sm text-muted-foreground">
                    Нет данных — запустите классификацию.
                  </p>
                ) : (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Рубрика</TableHead>
                        <TableHead className="text-right">Меток</TableHead>
                        <TableHead className="text-right">Доля</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {rubricEntries.map(([name, count]) => (
                        <TableRow key={name}>
                          <TableCell>{name}</TableCell>
                          <TableCell className="text-right">{count}</TableCell>
                          <TableCell className="text-right text-muted-foreground">
                            {totalRubric ? Math.round((count / totalRubric) * 100) : 0}%
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Сегменты аудитории</CardTitle>
                <CardDescription>Три базовых сегмента (§5.2).</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {(segments.data ?? []).map((segment) => (
                  <div
                    key={segment.id}
                    className="flex items-center justify-between rounded-lg border p-3"
                  >
                    <div>
                      <p className="text-sm font-medium">{segment.name}</p>
                      <p className="text-xs text-muted-foreground">{segment.code}</p>
                    </div>
                    <Badge variant="secondary">
                      {data.segment_distribution[segment.code] ?? 0} меток
                    </Badge>
                  </div>
                ))}
                {(segments.data ?? []).length === 0 ? (
                  <p className="text-sm text-muted-foreground">
                    Справочники ещё не созданы.
                  </p>
                ) : null}
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <CardTitle>Рубрикатор</CardTitle>
              <CardDescription>
                Управляется владельцем: приоритет, доля и сезонность не зашиты в код.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Название</TableHead>
                    <TableHead>Slug</TableHead>
                    <TableHead className="text-right">Приоритет</TableHead>
                    <TableHead className="text-right">Доля, %</TableHead>
                    <TableHead>Активна</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(rubrics.data ?? []).map((rubric) => (
                    <TableRow key={rubric.id}>
                      <TableCell className="font-medium">{rubric.name}</TableCell>
                      <TableCell className="text-muted-foreground">
                        {rubric.slug}
                      </TableCell>
                      <TableCell className="text-right">{rubric.priority}</TableCell>
                      <TableCell className="text-right">
                        {rubric.content_share_percent ?? "—"}
                      </TableCell>
                      <TableCell>
                        <Badge variant={rubric.is_active ? "success" : "outline"}>
                          {rubric.is_active ? "да" : "нет"}
                        </Badge>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="flex-row items-center justify-between">
              <div>
                <CardTitle>Brand Voice Profile</CardTitle>
                <CardDescription>
                  Построен на реальных публикациях; примеры ссылаются на ID сообщений.
                </CardDescription>
              </div>
              <Button
                variant="outline"
                size="sm"
                onClick={() => classifyLlm.mutate()}
                disabled={!channelId || classifyLlm.isPending}
              >
                LLM-классификация
              </Button>
            </CardHeader>
            <CardContent className="space-y-4">
              {brandVoice.isLoading ? <LoadingState /> : null}
              {!brandVoice.data ? (
                <EmptyState
                  title="Профиль ещё не построен"
                  description="Нажмите «Brand Voice», чтобы построить его по реальным публикациям."
                />
              ) : (
                <div className="space-y-4 text-sm">
                  <p className="whitespace-pre-wrap">{brandVoice.data.overall_character}</p>
                  <div className="grid gap-3 md:grid-cols-2">
                    {[
                      ["B2C", brandVoice.data.b2c_characteristics],
                      ["B2B", brandVoice.data.b2b_characteristics],
                      ["Продающие", brandVoice.data.selling_characteristics],
                      ["Экспертные", brandVoice.data.expert_characteristics],
                    ]
                      .filter(([, value]) => Boolean(value))
                      .map(([label, value]) => (
                        <div key={String(label)} className="rounded-lg border p-3">
                          <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                            {label}
                          </p>
                          <p className="mt-1">{value}</p>
                        </div>
                      ))}
                  </div>
                  <div className="grid gap-3 md:grid-cols-3">
                    <div className="rounded-lg border p-3">
                      <p className="text-xs text-muted-foreground">Длина</p>
                      <p className="mt-1">{brandVoice.data.length_recommendation}</p>
                    </div>
                    <div className="rounded-lg border p-3">
                      <p className="text-xs text-muted-foreground">Структура</p>
                      <p className="mt-1">{brandVoice.data.structure_recommendation}</p>
                    </div>
                    <div className="rounded-lg border p-3">
                      <p className="text-xs text-muted-foreground">CTA</p>
                      <p className="mt-1">{brandVoice.data.cta_frequency}</p>
                    </div>
                  </div>
                  {brandVoice.data.examples.length > 0 ? (
                    <div className="space-y-2">
                      <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                        Реальные примеры
                      </p>
                      {brandVoice.data.examples.map((example) => (
                        <blockquote
                          key={example.id}
                          className="border-l-2 border-primary/40 pl-3 text-sm"
                        >
                          <p>{example.quote}</p>
                          <footer className="mt-1 text-xs text-muted-foreground">
                            tg #{example.telegram_message_id}
                          </footer>
                        </blockquote>
                      ))}
                    </div>
                  ) : null}
                </div>
              )}
            </CardContent>
          </Card>
        </>
      ) : null}
    </div>
  );
}
