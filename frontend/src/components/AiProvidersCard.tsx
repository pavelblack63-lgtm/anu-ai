import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, Plus, RefreshCw, Trash2, Wand2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import { apiRequest } from "@/lib/api";
import type {
  ImageGenerationStatus,
  ImageSearchStatus,
  ModelConfigOut,
  ModelTestResult,
  ProviderTestOut,
  ProvidersStatus,
} from "@/types";

const PROVIDERS = [
  { value: "openai", label: "OpenAI" },
  { value: "anthropic", label: "Anthropic" },
  { value: "gemini", label: "Google Gemini" },
  { value: "openrouter", label: "OpenRouter" },
  { value: "custom", label: "Свой endpoint (OpenAI-совместимый)" },
  { value: "hermes", label: "Hermes" },
];

const PURPOSES = [
  { value: "text", label: "Текст публикаций" },
  { value: "primary", label: "Основная модель" },
  { value: "research", label: "Исследование" },
  { value: "classification", label: "Классификация" },
  { value: "embeddings", label: "Эмбеддинги (RAG)" },
  { value: "vision", label: "Изображения (vision)" },
  { value: "fact_check", label: "Проверка фактов" },
];

const SOURCE_LABEL: Record<string, string> = {
  database: "из настроек",
  env: "из .env",
  none: "нет",
};

type Notice = { ok: boolean; text: string } | null;

function Flag({ ok, label }: { ok: boolean; label: string }) {
  return <Badge variant={ok ? "success" : "warning"}>{label}</Badge>;
}

function NoticeLine({ notice }: { notice: Notice }) {
  if (!notice) return null;
  return (
    <p
      className={
        notice.ok
          ? "rounded-md bg-emerald-500/10 p-2 text-xs text-emerald-700 dark:text-emerald-400"
          : "rounded-md bg-destructive/10 p-2 text-xs text-destructive dark:text-red-400"
      }
    >
      {notice.text}
    </p>
  );
}

export function AiProvidersCard() {
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<Notice>(null);

  const providers = useQuery({
    queryKey: ["providers-status"],
    queryFn: () => apiRequest<ProvidersStatus>("/settings/providers"),
  });
  const models = useQuery({
    queryKey: ["model-configs"],
    queryFn: () => apiRequest<ModelConfigOut[]>("/models"),
  });

  const [llm, setLlm] = useState({
    provider: "openai",
    model: "",
    base_url: "",
    api_key: "",
    purpose: "text",
    priority: "1",
    input_cost: "",
    output_cost: "",
  });
  const [search, setSearch] = useState({ provider: "pexels", api_key: "" });
  const [generation, setGeneration] = useState({
    base_url: "https://anymodel.org/v1",
    model: "",
    api_key: "",
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["providers-status"] });
    queryClient.invalidateQueries({ queryKey: ["model-configs"] });
    queryClient.invalidateQueries({ queryKey: ["public-settings"] });
  };

  const errorText = (error: unknown) => {
    const message = error instanceof Error ? error.message : String(error);
    return message.includes("Unauthorized") || message.includes("авторизац")
      ? `${message}. Сохранение доступно только OWNER — войдите через /login.`
      : message;
  };

  const createModel = useMutation({
    mutationFn: () =>
      apiRequest<ModelConfigOut>("/models", {
        method: "POST",
        body: {
          name: `${llm.provider}:${llm.model}`.slice(0, 128),
          provider: llm.provider,
          model: llm.model.trim(),
          purpose: llm.purpose,
          base_url: llm.base_url.trim() || undefined,
          api_key: llm.api_key.trim() || undefined,
          priority: Number(llm.priority) || 1,
          input_cost_per_1k: llm.input_cost ? Number(llm.input_cost) : undefined,
          output_cost_per_1k: llm.output_cost ? Number(llm.output_cost) : undefined,
        },
      }),
    onSuccess: (config) => {
      setNotice({
        ok: true,
        text: `Конфиг сохранён: ${config.provider} / ${config.model} (${config.purpose})`,
      });
      setLlm({ ...llm, model: "", base_url: "", api_key: "" });
      refresh();
    },
    onError: (error: Error) => setNotice({ ok: false, text: errorText(error) }),
  });

  const deleteModel = useMutation({
    mutationFn: (id: string) => apiRequest<void>(`/models/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setNotice({ ok: true, text: "Конфиг удалён" });
      refresh();
    },
    onError: (error: Error) => setNotice({ ok: false, text: errorText(error) }),
  });

  const testModel = useMutation({
    mutationFn: (id: string) =>
      apiRequest<ModelTestResult>(`/models/${id}/test`, { method: "POST" }),
    onSuccess: (result) =>
      setNotice({
        ok: result.ok,
        text: `${result.ok ? "Соединение есть" : "Ошибка соединения"}: ${result.detail}`,
      }),
    onError: (error: Error) => setNotice({ ok: false, text: errorText(error) }),
  });

  const saveSearch = useMutation({
    mutationFn: () =>
      apiRequest<ImageSearchStatus>("/settings/providers/image-search", {
        method: "PUT",
        body: { provider: search.provider, api_key: search.api_key.trim() || undefined },
      }),
    onSuccess: (status) => {
      setNotice({
        ok: status.configured,
        text: status.configured
          ? `Провайдер сохранён: ${status.provider_label ?? status.provider}, ключ ${
              status.api_key_hint ?? "задан"
            }`
          : "Провайдер сохранён, но API-ключ не задан — поиск вернёт 503. Вставьте ключ и сохраните ещё раз.",
      });
      setSearch({ ...search, api_key: "" });
      refresh();
    },
    onError: (error: Error) => setNotice({ ok: false, text: errorText(error) }),
  });

  const testSearch = useMutation({
    mutationFn: () =>
      apiRequest<ProviderTestOut>("/settings/providers/image-search/test", {
        method: "POST",
      }),
    onSuccess: (result) => setNotice({ ok: result.ok, text: result.detail }),
    onError: (error: Error) => setNotice({ ok: false, text: errorText(error) }),
  });

  const saveGeneration = useMutation({
    mutationFn: () =>
      apiRequest<ImageGenerationStatus>("/settings/providers/image-generation", {
        method: "PUT",
        body: {
          base_url: generation.base_url.trim(),
          model: generation.model.trim(),
          api_key: generation.api_key.trim() || undefined,
        },
      }),
    onSuccess: (status) => {
      setNotice({
        ok: status.configured,
        text: status.configured
          ? `Генерация настроена: ${status.model}, ключ ${status.api_key_hint ?? "задан"}`
          : "Сохранено, но не хватает ключа — генерация вернёт 503. Вставьте ключ и сохраните ещё раз.",
      });
      setGeneration({ ...generation, api_key: "" });
      refresh();
    },
    onError: (error: Error) => setNotice({ ok: false, text: errorText(error) }),
  });

  // Кнопки всегда активны: не хватает данных — объясняем по клику,
  // а не показываем серую кнопку без причины.
  const submitModel = () => {
    if (!llm.model.trim()) {
      setNotice({ ok: false, text: "Укажите модель провайдера, например gpt-4o-mini" });
      return;
    }
    if (llm.provider === "custom" && !llm.base_url.trim()) {
      setNotice({ ok: false, text: "Для своего endpoint обязателен base_url" });
      return;
    }
    createModel.mutate();
  };

  const submitGeneration = () => {
    if (!generation.base_url.trim().startsWith("http")) {
      setNotice({ ok: false, text: "base_url должен начинаться с http:// или https://" });
      return;
    }
    if (!generation.model.trim()) {
      setNotice({ ok: false, text: "Укажите модель генерации изображений" });
      return;
    }
    saveGeneration.mutate();
  };

  const data = providers.data;
  const searchProviders = data?.available_image_search_providers ?? { pexels: "Pexels" };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <KeyRound className="h-4 w-4" /> AI-провайдеры
        </CardTitle>
        <CardDescription>
          Ключи сохраняются зашифрованными и наружу не возвращаются. Порядок: настройки
          из UI → <code>.env</code> → 503.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5 text-sm">
        <NoticeLine notice={notice} />

        {/* LLM */}
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <span className="font-medium">LLM (текст, эмбеддинги)</span>
            <Flag
              ok={data?.llm.configured ?? false}
              label={data?.llm.configured ? "настроен" : "не настроен"}
            />
          </div>
          {data ? (
            <p className="text-xs text-muted-foreground">
              {Object.entries(data.llm.purposes)
                .map(([purpose, source]) => `${purpose}: ${SOURCE_LABEL[source] ?? source}`)
                .join(" · ")}
            </p>
          ) : null}

          {(models.data ?? []).length > 0 ? (
            <div className="space-y-2">
              {(models.data ?? []).map((config) => (
                <div
                  key={config.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-md border p-2"
                >
                  <div className="min-w-0">
                    <p className="truncate font-medium">
                      {config.model}{" "}
                      <span className="text-xs text-muted-foreground">({config.provider})</span>
                    </p>
                    <p className="text-xs text-muted-foreground">
                      {config.purpose} · приоритет {config.priority} · ключ{" "}
                      {config.has_api_key ? config.api_key_hint ?? "задан" : "не задан"}
                    </p>
                  </div>
                  <div className="flex gap-1">
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={testModel.isPending}
                      onClick={() => testModel.mutate(config.id)}
                    >
                      <RefreshCw className="h-3 w-3" />
                      {testModel.isPending ? "Проверяю…" : "Проверить"}
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={deleteModel.isPending}
                      onClick={() => deleteModel.mutate(config.id)}
                    >
                      <Trash2 className="h-3 w-3" />
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs text-muted-foreground">
              Конфигов пока нет — добавьте первый ниже.
            </p>
          )}

          <div className="grid gap-2 sm:grid-cols-2">
            <div className="space-y-1">
              <Label>Провайдер</Label>
              <Select
                value={llm.provider}
                onChange={(event) => setLlm({ ...llm, provider: event.target.value })}
              >
                {PROVIDERS.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </Select>
            </div>
            <div className="space-y-1">
              <Label>Назначение</Label>
              <Select
                value={llm.purpose}
                onChange={(event) => setLlm({ ...llm, purpose: event.target.value })}
              >
                {PURPOSES.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </Select>
            </div>
            <div className="space-y-1">
              <Label>Модель</Label>
              <Input
                value={llm.model}
                placeholder="gpt-4o-mini"
                onChange={(event) => setLlm({ ...llm, model: event.target.value })}
              />
            </div>
            <div className="space-y-1">
              <Label>API-ключ</Label>
              <Input
                type="password"
                value={llm.api_key}
                placeholder="sk-…"
                autoComplete="off"
                onChange={(event) => setLlm({ ...llm, api_key: event.target.value })}
              />
            </div>
            <div className="space-y-1">
              <Label>base_url (для custom/hermes)</Label>
              <Input
                value={llm.base_url}
                placeholder="https://api.example.com/v1"
                onChange={(event) => setLlm({ ...llm, base_url: event.target.value })}
              />
            </div>
            <div className="space-y-1">
              <Label>Приоритет (1 — высший)</Label>
              <Input
                type="number"
                min={1}
                max={10}
                value={llm.priority}
                onChange={(event) => setLlm({ ...llm, priority: event.target.value })}
              />
            </div>
            <div className="space-y-1">
              <Label>Цена входа, $ / 1k токенов</Label>
              <Input
                type="number"
                step="0.0001"
                value={llm.input_cost}
                placeholder="0.15"
                onChange={(event) => setLlm({ ...llm, input_cost: event.target.value })}
              />
            </div>
            <div className="space-y-1">
              <Label>Цена выхода, $ / 1k токенов</Label>
              <Input
                type="number"
                step="0.0001"
                value={llm.output_cost}
                placeholder="0.6"
                onChange={(event) => setLlm({ ...llm, output_cost: event.target.value })}
              />
            </div>
          </div>
          <Button size="sm" disabled={createModel.isPending} onClick={submitModel}>
            <Plus className="h-4 w-4" />
            {createModel.isPending ? "Сохраняю…" : "Сохранить модель"}
          </Button>
        </div>

        {/* Поиск изображений */}
        <div className="space-y-3 border-t pt-4">
          <div className="flex items-center justify-between">
            <span className="font-medium">Поиск изображений</span>
            <Flag
              ok={data?.image_search.configured ?? false}
              label={data?.image_search.configured ? "настроен" : "не настроен"}
            />
          </div>
          <p className="text-xs text-muted-foreground">
            {data?.image_search.configured
              ? `${data.image_search.provider_label ?? data.image_search.provider} · ключ ${
                  data.image_search.api_key_hint ?? "задан"
                } · ${SOURCE_LABEL[data.image_search.source] ?? data.image_search.source}`
              : "Без ключа поиск возвращает 503. Ключ Pexels бесплатный: pexels.com/api."}
          </p>
          <div className="grid gap-2 sm:grid-cols-2">
            <div className="space-y-1">
              <Label>Провайдер</Label>
              <Select
                value={search.provider}
                onChange={(event) => setSearch({ ...search, provider: event.target.value })}
              >
                {Object.entries(searchProviders).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </Select>
            </div>
            <div className="space-y-1">
              <Label>API-ключ</Label>
              <Input
                type="password"
                value={search.api_key}
                placeholder="ключ Pexels"
                autoComplete="off"
                onChange={(event) => setSearch({ ...search, api_key: event.target.value })}
              />
            </div>
          </div>
          <div className="flex gap-2">
            <Button size="sm" disabled={saveSearch.isPending} onClick={() => saveSearch.mutate()}>
              {saveSearch.isPending ? "Сохраняю…" : "Сохранить"}
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={testSearch.isPending}
              onClick={() => testSearch.mutate()}
            >
              <RefreshCw className="h-3 w-3" />
              {testSearch.isPending ? "Проверяю…" : "Проверить ключ"}
            </Button>
          </div>
        </div>

        {/* Генерация изображений */}
        <div className="space-y-3 border-t pt-4">
          <div className="flex items-center justify-between">
            <span className="font-medium">Генерация изображений</span>
            <Flag
              ok={data?.image_generation.configured ?? false}
              label={data?.image_generation.configured ? "настроен" : "не настроен"}
            />
          </div>
          <p className="text-xs text-muted-foreground">
            {data?.image_generation.configured
              ? `${data.image_generation.model} · ключ ${
                  data.image_generation.api_key_hint ?? "задан"
                } · ${SOURCE_LABEL[data.image_generation.source] ?? data.image_generation.source}`
              : "OpenAI-совместимый endpoint с /v1/images/generations (например AnyModel)."}
          </p>
          <div className="grid gap-2 sm:grid-cols-3">
            <div className="space-y-1 sm:col-span-2">
              <Label>base_url</Label>
              <Input
                value={generation.base_url}
                placeholder="https://anymodel.org/v1"
                onChange={(event) =>
                  setGeneration({ ...generation, base_url: event.target.value })
                }
              />
            </div>
            <div className="space-y-1">
              <Label>Модель</Label>
              <Input
                value={generation.model}
                placeholder="flux-schnell"
                onChange={(event) => setGeneration({ ...generation, model: event.target.value })}
              />
            </div>
            <div className="space-y-1 sm:col-span-3">
              <Label>API-ключ</Label>
              <Input
                type="password"
                value={generation.api_key}
                placeholder="ключ генерации"
                autoComplete="off"
                onChange={(event) =>
                  setGeneration({ ...generation, api_key: event.target.value })
                }
              />
            </div>
          </div>
          <Button size="sm" disabled={saveGeneration.isPending} onClick={submitGeneration}>
            <Wand2 className="h-4 w-4" />
            {saveGeneration.isPending ? "Сохраняю…" : "Сохранить генерацию"}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
