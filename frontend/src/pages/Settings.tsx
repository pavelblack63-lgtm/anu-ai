import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  KeyRound,
  Moon,
  RefreshCw,
  Send,
  Server,
  Sun,
  Upload,
} from "lucide-react";

import { ErrorState, LoadingState, PageHeader } from "@/components/shared";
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
import { formatDate } from "@/lib/utils";
import { useThemeStore } from "@/stores/theme";
import type {
  Channel,
  HermesHealth,
  PublicSettings,
  PublishingStatus,
  TelegramStatus,
} from "@/types";

function Flag({ ok, label }: { ok: boolean; label: string }) {
  return <Badge variant={ok ? "success" : "warning"}>{label}</Badge>;
}

export function SettingsPage() {
  const theme = useThemeStore((state) => state.theme);
  const toggleTheme = useThemeStore((state) => state.toggle);

  const settings = useQuery({
    queryKey: ["public-settings"],
    queryFn: () => apiRequest<PublicSettings>("/settings/public"),
  });

  const hermes = useQuery({
    queryKey: ["hermes-health"],
    queryFn: () => apiRequest<HermesHealth>("/hermes/health"),
    retry: false,
  });

  const channels = useQuery({
    queryKey: ["channels"],
    queryFn: () => apiRequest<Channel[]>("/channels"),
    staleTime: 30_000,
  });

  const telegram = useQuery({
    queryKey: ["telegram-status"],
    queryFn: () => apiRequest<TelegramStatus>("/telegram/status"),
    staleTime: 60_000,
  });

  const publishing = useQuery({
    queryKey: ["publishing-status"],
    queryFn: () => apiRequest<PublishingStatus>("/publishing/status"),
    staleTime: 60_000,
  });

  if (settings.isLoading) return <LoadingState />;
  if (settings.isError) {
    return (
      <ErrorState
        message={(settings.error as Error).message}
        onRetry={() => settings.refetch()}
      />
    );
  }

  const data = settings.data;
  if (!data) return null;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Настройки"
        description="Только безопасные флаги. Секреты задаются в .env и никогда не возвращаются API."
        actions={
          <Button variant="outline" size="sm" onClick={toggleTheme}>
            {theme === "dark" ? (
              <Sun className="h-4 w-4" />
            ) : (
              <Moon className="h-4 w-4" />
            )}
            Сменить тему
          </Button>
        }
      />

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Server className="h-4 w-4" /> Окружение
            </CardTitle>
            <CardDescription>Режим приложения и канал.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Environment</span>
              <Badge variant="secondary">{data.environment}</Badge>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Аутентификация</span>
              <Flag
                ok={data.auth_required}
                label={data.auth_required ? "включена" : "dev-режим"}
              />
            </div>
            <div className="border-t pt-3">
              {(channels.data ?? []).length === 0 ? (
                <p className="text-muted-foreground">Канал ещё не импортирован.</p>
              ) : (
                (channels.data ?? []).map((channel) => (
                  <div key={channel.id} className="space-y-1">
                    <p className="font-medium">{channel.title}</p>
                    <p className="text-xs text-muted-foreground">
                      Telegram ID {channel.telegram_id} · создан{" "}
                      {formatDate(channel.created_at)}
                    </p>
                  </div>
                ))
              )}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Activity className="h-4 w-4" /> Hermes
            </CardTitle>
            <CardDescription>Живая проверка документированного /health.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Включён в конфигурации</span>
              <Flag ok={data.hermes_enabled} label={data.hermes_enabled ? "да" : "нет"} />
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Состояние</span>
              <Badge variant={hermes.data?.ok ? "success" : "warning"}>
                {hermes.data?.ok ? "доступен" : hermes.data?.status ?? "неизвестно"}
              </Badge>
            </div>
            {hermes.data?.detail ? (
              <p className="rounded-md bg-muted/40 p-2 text-xs text-muted-foreground">
                {hermes.data.detail}
              </p>
            ) : null}
            <Button
              variant="outline"
              size="sm"
              onClick={() => hermes.refetch()}
              disabled={hermes.isFetching}
            >
              <RefreshCw className="h-4 w-4" />
              Проверить
            </Button>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <KeyRound className="h-4 w-4" /> AI-провайдеры
            </CardTitle>
            <CardDescription>
              Без ключей задачи честно возвращают 503.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">LLM (текст, эмбеддинги)</span>
              <Flag
                ok={data.llm_configured}
                label={data.llm_configured ? "настроен" : "не настроен"}
              />
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Поиск изображений</span>
              <Flag
                ok={data.image_search_configured}
                label={data.image_search_configured ? "настроен" : "не настроен"}
              />
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Генерация изображений</span>
              <Flag
                ok={data.image_generation_configured}
                label={data.image_generation_configured ? "настроен" : "не настроен"}
              />
            </div>
            <div className="rounded-lg bg-muted/40 p-3 text-xs text-muted-foreground">
              Настройка: <code>LLM_BASE_URL</code>, <code>LLM_API_KEY</code>,{" "}
              <code>LLM_MODEL_TEXT</code>, <code>LLM_MODEL_EMBEDDING</code> в{" "}
              <code>.env</code>. Секреты сюда не передаются.
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Send className="h-4 w-4" /> Telegram-бот согласования
            </CardTitle>
            <CardDescription>
              Отдельный бот; токен публикации канала здесь не используется.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Токен бота</span>
              <Flag
                ok={telegram.data?.configured ?? false}
                label={telegram.data?.configured ? "настроен" : "не настроен"}
              />
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">ID владельца</span>
              <Flag
                ok={telegram.data?.owner_configured ?? false}
                label={telegram.data?.owner_configured ? "задан" : "не задан"}
              />
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Секрет вебхука</span>
              <Flag
                ok={telegram.data?.webhook_secret_configured ?? false}
                label={
                  telegram.data?.webhook_secret_configured ? "задан" : "не задан"
                }
              />
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">URL вебхука</span>
              <Flag
                ok={telegram.data?.webhook_url_configured ?? false}
                label={
                  telegram.data?.webhook_url_configured ? "задан" : "не задан"
                }
              />
            </div>
            {telegram.data?.bot_username ? (
              <p className="text-xs text-muted-foreground">
                Бот: @{telegram.data.bot_username}
              </p>
            ) : null}
            <p className="rounded-lg bg-muted/40 p-3 text-xs text-muted-foreground">
              Без токена кнопки согласования возвращают 503. Callback принимается
              только от OWNER; кнопки одноразовые.
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Upload className="h-4 w-4" /> Публикация в Telegram
            </CardTitle>
            <CardDescription>
              Отдельный токен с правами канала; approval-бот его не использует.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Токен публикации</span>
              <Flag
                ok={publishing.data?.token_configured ?? false}
                label={
                  publishing.data?.token_configured ? "задан" : "не задан"
                }
              />
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Канал публикации</span>
              <Flag
                ok={publishing.data?.channel_configured ?? false}
                label={
                  publishing.data?.channel_configured ? "задан" : "не задан"
                }
              />
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Готово к публикации</span>
              <Flag
                ok={publishing.data?.configured ?? false}
                label={publishing.data?.configured ? "да" : "нет"}
              />
            </div>
            <p className="rounded-lg bg-muted/40 p-3 text-xs text-muted-foreground">
              Без токена публикация возвращает 503. Повторная отправка той же
              версии идемпотентна; неизвестный результат требует ручной сверки.
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Безопасность</CardTitle>
            <CardDescription>Ключевые принципы текущего этапа.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2 text-sm text-muted-foreground">
            <p>• Пароли — argon2id, токены — JWT с секретом из окружения.</p>
            <p>• OWNER — единственная роль с доступом к пользователям и журналу.</p>
            <p>• Публикации и approval — только после ручного одобрения (Этап 8–9).</p>
            <p>• Медиа с неясными правами использовать нельзя (fail-closed).</p>
            <p>• Секреты не хранятся в Git и не возвращаются API.</p>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
