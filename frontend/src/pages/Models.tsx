import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PlugZap, Plus, RefreshCw, Trash2 } from "lucide-react";
import { useState } from "react";

import { EmptyState, ErrorState, LoadingState, PageHeader, StatCard } from "@/components/shared";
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
import { formatDate, formatNumber } from "@/lib/utils";
import { useAuthStore } from "@/stores/auth";
import type {
  ModelConfigOut,
  ModelPurposeInfo,
  ModelTestResult,
  ModelUsageSummary,
} from "@/types";

const PROVIDERS = ["openai", "anthropic", "gemini", "openrouter", "hermes", "custom"] as const;
const PURPOSES = [
  "primary",
  "text",
  "research",
  "classification",
  "embeddings",
  "vision",
  "fact_check",
] as const;

const EMPTY_FORM = {
  name: "",
  provider: "openai",
  model: "",
  purpose: "primary",
  base_url: "",
  api_key: "",
  priority: 1,
};

export function ModelsPage() {
  const queryClient = useQueryClient();
  const isOwner = Boolean(useAuthStore((state) => state.user?.roles.includes("OWNER")));
  const [form, setForm] = useState({ ...EMPTY_FORM });
  const [notice, setNotice] = useState<string | null>(null);

  const purposes = useQuery({
    queryKey: ["model-purposes"],
    queryFn: () => apiRequest<ModelPurposeInfo[]>("/models/purposes"),
  });

  const configs = useQuery({
    queryKey: ["model-configs"],
    queryFn: () => apiRequest<ModelConfigOut[]>("/models"),
  });

  const usage = useQuery({
    queryKey: ["model-usage"],
    queryFn: () => apiRequest<ModelUsageSummary>("/models/usage", { params: { days: 30 } }),
  });

  const createConfig = useMutation({
    mutationFn: () =>
      apiRequest<ModelConfigOut>("/models", {
        method: "POST",
        body: {
          name: form.name.trim(),
          provider: form.provider,
          model: form.model.trim(),
          purpose: form.purpose,
          base_url: form.base_url.trim() || null,
          api_key: form.api_key.trim() || null,
          priority: Number(form.priority) || 1,
        },
      }),
    onSuccess: () => {
      setNotice("Конфиг добавлен");
      setForm({ ...EMPTY_FORM });
      queryClient.invalidateQueries({ queryKey: ["model-configs"] });
      queryClient.invalidateQueries({ queryKey: ["model-purposes"] });
    },
    onError: (error: Error) => setNotice(`Ошибка: ${error.message}`),
  });

  const toggleConfig = useMutation({
    mutationFn: (config: ModelConfigOut) =>
      apiRequest<ModelConfigOut>(`/models/${config.id}`, {
        method: "PATCH",
        body: { enabled: !config.enabled },
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["model-configs"] }),
    onError: (error: Error) => setNotice(`Ошибка: ${error.message}`),
  });

  const testConfig = useMutation({
    mutationFn: (configId: string) =>
      apiRequest<ModelTestResult>(`/models/${configId}/test`, { method: "POST" }),
    onSuccess: (result) =>
      setNotice(
        result.ok
          ? `${result.provider}/${result.model}: соединение ok (${result.latency_ms} мс)`
          : `${result.provider}/${result.model}: ошибка — ${result.detail}`,
      ),
    onError: (error: Error) => setNotice(`Ошибка теста: ${error.message}`),
  });

  const deleteConfig = useMutation({
    mutationFn: (configId: string) =>
      apiRequest<void>(`/models/${configId}`, { method: "DELETE" }),
    onSuccess: () => {
      setNotice("Конфиг удалён");
      queryClient.invalidateQueries({ queryKey: ["model-configs"] });
    },
    onError: (error: Error) => setNotice(`Ошибка: ${error.message}`),
  });

  const configList = configs.data ?? [];
  const purposeList = purposes.data ?? [];
  const usageData = usage.data;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Модели"
        description="Назначения моделей, fallback-цепочка, проверка соединения и расход токенов. Ключи хранятся зашифрованными и наружу не возвращаются."
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              configs.refetch();
              purposes.refetch();
              usage.refetch();
            }}
          >
            <RefreshCw className="h-4 w-4" /> Обновить
          </Button>
        }
      />

      {notice ? (
        <p className="rounded-lg border bg-muted/40 px-4 py-2 text-sm">{notice}</p>
      ) : null}

      {usageData ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatCard label="Вызовов (30 дн.)" value={formatNumber(usageData.calls)} />
          <StatCard label="Ошибок" value={formatNumber(usageData.errors)} />
          <StatCard
            label="Токенов"
            value={formatNumber(usageData.prompt_tokens + usageData.completion_tokens)}
          />
          <StatCard
            label="Стоимость"
            value={`${usageData.total_cost.toFixed(4)} ${usageData.currency}`}
          />
        </div>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Назначения моделей</CardTitle>
          <CardDescription>Что реально используется для каждого назначения (БД → .env).</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2">
          {purposes.isLoading ? (
            <LoadingState />
          ) : purposes.isError ? (
            <ErrorState message={(purposes.error as Error).message} onRetry={() => purposes.refetch()} />
          ) : (
            purposeList.map((item) => (
              <div key={item.purpose} className="flex flex-wrap items-center gap-2 rounded-lg border p-3 text-sm">
                <Badge variant="secondary">{item.purpose}</Badge>
                <span className="text-muted-foreground">{item.description}</span>
                <span className="ml-auto font-medium">{item.model ?? "не задан"}</span>
                <Badge variant={item.source === "none" ? "warning" : "success"}>{item.source}</Badge>
              </div>
            ))
          )}
        </CardContent>
      </Card>

      {isOwner ? (
        <Card>
          <CardHeader>
            <CardTitle>Добавить конфиг модели</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-3 md:grid-cols-3">
            <Input placeholder="Название (напр. DeepSeek text)" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            <select className="h-9 rounded-md border border-input bg-background px-3 text-sm" value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value })}>
              {PROVIDERS.map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
            <Input placeholder="Модель (например deepseek-chat)" value={form.model} onChange={(e) => setForm({ ...form, model: e.target.value })} />
            <select className="h-9 rounded-md border border-input bg-background px-3 text-sm" value={form.purpose} onChange={(e) => setForm({ ...form, purpose: e.target.value })}>
              {PURPOSES.map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
            <Input placeholder="base_url (необязательно)" value={form.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} />
            <Input type="password" autoComplete="off" placeholder="API-ключ (необязательно)" value={form.api_key} onChange={(e) => setForm({ ...form, api_key: e.target.value })} />
            <Input type="number" min={1} max={10} placeholder="Приоритет" value={form.priority} onChange={(e) => setForm({ ...form, priority: Number(e.target.value) })} />
            <div className="md:col-span-2 flex items-center">
              <Button
                onClick={() => createConfig.mutate()}
                disabled={createConfig.isPending || !form.name.trim() || !form.model.trim()}
              >
                <Plus className="h-4 w-4" /> Добавить
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Конфиги моделей</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          {configs.isLoading ? (
            <LoadingState />
          ) : configs.isError ? (
            <ErrorState message={(configs.error as Error).message} onRetry={() => configs.refetch()} />
          ) : configList.length === 0 ? (
            <EmptyState title="Конфигов нет" description="Пока моделей в БД нет — используются значения из .env." />
          ) : (
            configList.map((config) => (
              <div key={config.id} className="rounded-lg border p-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{config.name}</span>
                  <Badge variant="secondary">{config.provider}</Badge>
                  <Badge variant="outline">{config.purpose}</Badge>
                  {config.enabled ? <Badge variant="success">вкл</Badge> : <Badge variant="warning">выкл</Badge>}
                  <span className="text-xs text-muted-foreground">
                    {config.model} · приоритет {config.priority} · ключ {config.has_api_key ? config.api_key_hint : "из .env"}
                  </span>
                  <div className="ml-auto flex flex-wrap gap-2">
                    <Button size="sm" variant="outline" onClick={() => testConfig.mutate(config.id)} disabled={testConfig.isPending}>
                      <PlugZap className="h-3 w-3" /> Проверить
                    </Button>
                    {isOwner ? (
                      <>
                        <Button size="sm" variant="outline" onClick={() => toggleConfig.mutate(config)} disabled={toggleConfig.isPending}>
                          {config.enabled ? "Выключить" : "Включить"}
                        </Button>
                        <Button size="sm" variant="ghost" onClick={() => deleteConfig.mutate(config.id)} disabled={deleteConfig.isPending}>
                          <Trash2 className="h-3 w-3" />
                        </Button>
                      </>
                    ) : null}
                  </div>
                </div>
                <p className="mt-1 text-xs text-muted-foreground">
                  {config.base_url ?? "base_url из .env"} · {formatDate(config.updated_at)}
                </p>
              </div>
            ))
          )}
        </CardContent>
      </Card>

      {usageData?.by_model?.length ? (
        <Card>
          <CardHeader>
            <CardTitle>Расход по моделям (30 дней)</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {usageData.by_model.map((row, index) => (
              <div key={`${row.model}-${index}`} className="flex flex-wrap items-center gap-2 rounded-lg border p-3 text-sm">
                <span className="font-medium">{row.model ?? "—"}</span>
                <Badge variant="secondary">{row.purpose ?? "—"}</Badge>
                <span className="ml-auto text-muted-foreground">
                  {formatNumber(row.calls)} вызовов · {formatNumber(row.total_tokens)} токенов ·{" "}
                  {row.total_cost.toFixed(4)}
                </span>
              </div>
            ))}
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
