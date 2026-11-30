import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, RefreshCw, Send, Upload } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import { apiRequest } from "@/lib/api";
import type { ProviderTestOut, PublishingStatus, TelegramStatus } from "@/types";

type Notice = { ok: boolean; text: string } | null;

const SOURCE_LABEL: Record<string, string> = {
  database: "из настроек",
  env: "из .env",
  none: "нет",
};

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

function errorText(error: unknown) {
  const message = error instanceof Error ? error.message : String(error);
  return message.includes("Unauthorized") || message.includes("авторизац")
    ? `${message}. Сохранение доступно только OWNER — войдите через /login.`
    : message;
}

interface TelegramUpdateBody {
  bot_token?: string;
  owner_user_id?: number;
  dashboard_url?: string;
  bot_username?: string;
}

export function TelegramBotCard() {
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<Notice>(null);
  const [form, setForm] = useState({
    bot_token: "",
    owner_user_id: "",
    dashboard_url: "",
    bot_username: "",
  });

  const status = useQuery({
    queryKey: ["telegram-status"],
    queryFn: () => apiRequest<TelegramStatus>("/telegram/status"),
    staleTime: 30_000,
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["telegram-status"] });
    queryClient.invalidateQueries({ queryKey: ["public-settings"] });
  };

  const save = useMutation({
    mutationFn: (body: TelegramUpdateBody) =>
      apiRequest<TelegramStatus>("/settings/telegram", { method: "PUT", body }),
    onSuccess: (data) => {
      setNotice({
        ok: data.configured,
        text: data.configured
          ? `Сохранено: бот ${data.bot_username ? "@" + data.bot_username : ""} ${
              data.bot_token_hint ?? ""
            }, владелец ${data.owner_user_id ?? "не задан"}`.trim()
          : "Сохранено, но токен не задан — бот не запустится. Вставьте токен из @BotFather.",
      });
      setForm({ bot_token: "", owner_user_id: "", dashboard_url: "", bot_username: "" });
      refresh();
    },
    onError: (error: Error) => setNotice({ ok: false, text: errorText(error) }),
  });

  const test = useMutation({
    mutationFn: () =>
      apiRequest<ProviderTestOut>("/settings/telegram/test", { method: "POST" }),
    onSuccess: (result) => {
      setNotice({ ok: result.ok, text: result.detail });
      refresh();
    },
    onError: (error: Error) => setNotice({ ok: false, text: errorText(error) }),
  });

  const submit = () => {
    const body: TelegramUpdateBody = {};
    if (form.bot_token.trim()) body.bot_token = form.bot_token.trim();
    if (form.owner_user_id.trim()) {
      const id = Number(form.owner_user_id.trim());
      if (!Number.isInteger(id) || id <= 0) {
        setNotice({ ok: false, text: "Telegram ID владельца — целое число, например 123456789" });
        return;
      }
      body.owner_user_id = id;
    }
    if (form.dashboard_url.trim()) body.dashboard_url = form.dashboard_url.trim();
    if (form.bot_username.trim()) body.bot_username = form.bot_username.trim();

    if (Object.keys(body).length === 0) {
      setNotice({ ok: false, text: "Заполните хотя бы одно поле: токен, ID владельца или dashboard URL" });
      return;
    }
    save.mutate(body);
  };

  const data = status.data;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Bot className="h-4 w-4" /> Telegram-бот согласования
        </CardTitle>
        <CardDescription>
          Токен из @BotFather; токен публикации канала здесь не используется.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        <NoticeLine notice={notice} />

        <div className="flex items-center justify-between">
          <span className="text-muted-foreground">Токен бота</span>
          <Flag
            ok={data?.configured ?? false}
            label={
              data?.configured
                ? `задан ${data.bot_token_hint ?? ""}`.trim()
                : "не задан"
            }
          />
        </div>
        <div className="flex items-center justify-between">
          <span className="text-muted-foreground">ID владельца</span>
          <Flag
            ok={data?.owner_configured ?? false}
            label={data?.owner_user_id ? String(data.owner_user_id) : "не задан"}
          />
        </div>
        <div className="flex items-center justify-between">
          <span className="text-muted-foreground">Бот</span>
          <span className="text-xs">
            {data?.bot_username ? `@${data.bot_username}` : "—"}
          </span>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-muted-foreground">Источник настроек</span>
          <span className="text-xs">{SOURCE_LABEL[data?.source ?? "none"] ?? data?.source}</span>
        </div>

        <div className="grid gap-2 sm:grid-cols-2">
          <div className="space-y-1 sm:col-span-2">
            <Label>Токен бота (123456789:AA…)</Label>
            <Input
              type="password"
              value={form.bot_token}
              placeholder="оставьте пустым, чтобы не менять"
              autoComplete="off"
              onChange={(event) => setForm({ ...form, bot_token: event.target.value })}
            />
          </div>
          <div className="space-y-1">
            <Label>Telegram ID владельца</Label>
            <Input
              value={form.owner_user_id}
              placeholder={data?.owner_user_id ? String(data.owner_user_id) : "123456789"}
              inputMode="numeric"
              onChange={(event) => setForm({ ...form, owner_user_id: event.target.value })}
            />
          </div>
          <div className="space-y-1">
            <Label>@username бота (необязательно)</Label>
            <Input
              value={form.bot_username}
              placeholder={data?.bot_username ?? "manu_editor_bot"}
              onChange={(event) => setForm({ ...form, bot_username: event.target.value })}
            />
          </div>
          <div className="space-y-1 sm:col-span-2">
            <Label>Dashboard URL для /start</Label>
            <Input
              value={form.dashboard_url}
              placeholder={data?.dashboard_url ?? "https://manu.example"}
              onChange={(event) => setForm({ ...form, dashboard_url: event.target.value })}
            />
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          <Button size="sm" disabled={save.isPending} onClick={submit}>
            <Send className="h-3 w-3" />
            {save.isPending ? "Сохраняю…" : "Сохранить"}
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={test.isPending}
            onClick={() => test.mutate()}
          >
            <RefreshCw className="h-3 w-3" />
            {test.isPending ? "Проверяю…" : "Проверить бота"}
          </Button>
        </div>

        <p className="rounded-lg bg-muted/40 p-3 text-xs text-muted-foreground">
          Сохранённый токен сразу использует backend. Отдельный процесс бота
          (<code>docker compose --profile bot up -d telegram_bot</code>) читает те же
          настройки и перезапускается вручную.
        </p>
      </CardContent>
    </Card>
  );
}

export function PublishingCard() {
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<Notice>(null);
  const [form, setForm] = useState({ token: "", channel: "" });

  const status = useQuery({
    queryKey: ["publishing-status"],
    queryFn: () => apiRequest<PublishingStatus>("/publishing/status"),
    staleTime: 30_000,
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["publishing-status"] });
    queryClient.invalidateQueries({ queryKey: ["public-settings"] });
  };

  const save = useMutation({
    mutationFn: () =>
      apiRequest<PublishingStatus>("/settings/publishing", {
        method: "PUT",
        body: {
          token: form.token.trim() || undefined,
          channel: form.channel.trim() || undefined,
        },
      }),
    onSuccess: (data) => {
      setNotice({
        ok: data.configured,
        text: data.configured
          ? `Сохранено: канал ${data.channel}, токен ${data.token_hint ?? "задан"}`
          : "Сохранено, но не хватает токена или канала — публикация вернёт 503.",
      });
      setForm({ token: "", channel: "" });
      refresh();
    },
    onError: (error: Error) => setNotice({ ok: false, text: errorText(error) }),
  });

  const test = useMutation({
    mutationFn: () =>
      apiRequest<ProviderTestOut>("/settings/publishing/test", { method: "POST" }),
    onSuccess: (result) => setNotice({ ok: result.ok, text: result.detail }),
    onError: (error: Error) => setNotice({ ok: false, text: errorText(error) }),
  });

  const submit = () => {
    if (!form.token.trim() && !form.channel.trim()) {
      setNotice({ ok: false, text: "Заполните токен и/или канал, затем сохраните" });
      return;
    }
    save.mutate();
  };

  const data = status.data;

  return (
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
        <NoticeLine notice={notice} />

        <div className="flex items-center justify-between">
          <span className="text-muted-foreground">Токен публикации</span>
          <Flag
            ok={data?.token_configured ?? false}
            label={
              data?.token_configured ? `задан ${data.token_hint ?? ""}`.trim() : "не задан"
            }
          />
        </div>
        <div className="flex items-center justify-between">
          <span className="text-muted-foreground">Канал</span>
          <Flag
            ok={data?.channel_configured ?? false}
            label={data?.channel ?? "не задан"}
          />
        </div>
        <div className="flex items-center justify-between">
          <span className="text-muted-foreground">Готово к публикации</span>
          <Flag ok={data?.configured ?? false} label={data?.configured ? "да" : "нет"} />
        </div>
        <div className="flex items-center justify-between">
          <span className="text-muted-foreground">Источник настроек</span>
          <span className="text-xs">{SOURCE_LABEL[data?.source ?? "none"] ?? data?.source}</span>
        </div>

        <div className="grid gap-2 sm:grid-cols-2">
          <div className="space-y-1">
            <Label>Токен публикации</Label>
            <Input
              type="password"
              value={form.token}
              placeholder="оставьте пустым, чтобы не менять"
              autoComplete="off"
              onChange={(event) => setForm({ ...form, token: event.target.value })}
            />
          </div>
          <div className="space-y-1">
            <Label>Канал (@username или -100…)</Label>
            <Input
              value={form.channel}
              placeholder={data?.channel ?? "@manustylist"}
              onChange={(event) => setForm({ ...form, channel: event.target.value })}
            />
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          <Button size="sm" disabled={save.isPending} onClick={submit}>
            <Send className="h-3 w-3" />
            {save.isPending ? "Сохраняю…" : "Сохранить"}
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={test.isPending}
            onClick={() => test.mutate()}
          >
            <RefreshCw className="h-3 w-3" />
            {test.isPending ? "Проверяю…" : "Проверить канал"}
          </Button>
        </div>

        <p className="rounded-lg bg-muted/40 p-3 text-xs text-muted-foreground">
          Проверка вызывает getMe и getChat: видно, что бот существует и имеет доступ
          к каналу. Публикация по-прежнему только после одобрения владельцем.
        </p>
      </CardContent>
    </Card>
  );
}
