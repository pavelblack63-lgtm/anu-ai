import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Moon,
  RefreshCw,
  Server,
  Sun,
} from "lucide-react";

import { AiProvidersCard } from "@/components/AiProvidersCard";
import { PublishingCard, TelegramBotCard } from "@/components/TelegramSettings";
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
import { useAuthStore } from "@/stores/auth";
import { useThemeStore } from "@/stores/theme";
import type {
  Channel,
  HermesHealth,
  PublicSettings,
} from "@/types";

function Flag({ ok, label }: { ok: boolean; label: string }) {
  return <Badge variant={ok ? "success" : "warning"}>{label}</Badge>;
}

export function SettingsPage() {
  const theme = useThemeStore((state) => state.theme);
  const toggleTheme = useThemeStore((state) => state.toggle);
  const user = useAuthStore((state) => state.user);
  const isOwner = Boolean(user?.roles.includes("OWNER"));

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
        description="AI-провайдеры настраиваются здесь. Секреты хранятся зашифрованными и наружу не отдаются."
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

        <AiProvidersCard />

        {isOwner ? (
          <>
            <TelegramBotCard />

            <PublishingCard />
          </>
        ) : (
          <Card>
            <CardHeader>
              <CardTitle>Telegram-бот и публикация</CardTitle>
              <CardDescription>
                Диагностика и настройки доступны только владельцу (OWNER).
              </CardDescription>
            </CardHeader>
          </Card>
        )}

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
