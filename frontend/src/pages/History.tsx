import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronLeft,
  ChevronRight,
  Download,
  Image as ImageIcon,
  Search,
} from "lucide-react";
import { useState } from "react";

import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import { apiRequest } from "@/lib/api";
import { formatDate, formatNumber } from "@/lib/utils";
import type { Channel, MessagePage } from "@/types";

interface ImportResult {
  status: string;
  total_messages: number;
  imported_messages: number;
  skipped_duplicates: number;
  error_count: number;
}

const PAGE_SIZE = 20;

export function HistoryPage() {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [messageType, setMessageType] = useState("");
  const [channelId, setChannelId] = useState("");
  const [offset, setOffset] = useState(0);
  const [importOpen, setImportOpen] = useState(false);
  const [sourcePath, setSourcePath] = useState("");
  const [mediaRoot, setMediaRoot] = useState("");
  const [importError, setImportError] = useState<string | null>(null);
  const [importDone, setImportDone] = useState<ImportResult | null>(null);

  const channels = useQuery({
    queryKey: ["channels"],
    queryFn: () => apiRequest<Channel[]>("/channels"),
    staleTime: 30_000,
  });

  const messages = useQuery({
    queryKey: ["messages", { appliedSearch, messageType, channelId, offset }],
    queryFn: () =>
      apiRequest<MessagePage>("/messages", {
        params: {
          limit: PAGE_SIZE,
          offset,
          search: appliedSearch || undefined,
          message_type: messageType || undefined,
          channel_id: channelId || undefined,
        },
      }),
  });

  const importMutation = useMutation({
    mutationFn: () =>
      apiRequest<ImportResult>("/import", {
        method: "POST",
        params: {
          path: sourcePath || undefined,
          media_root: mediaRoot || undefined,
        },
      }),
    onSuccess: (data) => {
      setImportDone(data);
      setImportError(null);
      setOffset(0);
      queryClient.invalidateQueries({ queryKey: ["messages"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      queryClient.invalidateQueries({ queryKey: ["channels"] });
    },
    onError: (error) => {
      setImportDone(null);
      setImportError((error as Error).message);
    },
  });

  const total = messages.data?.meta.total ?? 0;
  const items = messages.data?.items ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        title="История канала"
        description="Просмотр импортированных сообщений с фильтрами и пагинацией."
        actions={
          <Button
            variant={importOpen ? "secondary" : "default"}
            size="sm"
            onClick={() => setImportOpen((value) => !value)}
          >
            <Download className="h-4 w-4" />
            {importOpen ? "Скрыть импорт" : "Импорт архива"}
          </Button>
        }
      />

      {importOpen ? (
        <Card>
          <CardHeader>
            <CardTitle>Импорт result.json</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid gap-3 md:grid-cols-2">
              <div className="space-y-1">
                <Label htmlFor="source-path">Путь к result.json (опционально)</Label>
                <Input
                  id="source-path"
                  placeholder="data/import/source/result.json"
                  value={sourcePath}
                  onChange={(event) => setSourcePath(event.target.value)}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="media-root">Каталог оригинального экспорта</Label>
                <Input
                  id="media-root"
                  placeholder="/path/to/ChatExport_... (для проверки наличия фото)"
                  value={mediaRoot}
                  onChange={(event) => setMediaRoot(event.target.value)}
                />
              </div>
            </div>
            <div className="flex items-center gap-3">
              <Button
                size="sm"
                onClick={() => importMutation.mutate()}
                disabled={importMutation.isPending}
              >
                {importMutation.isPending ? "Импорт…" : "Запустить импорт"}
              </Button>
              <span className="text-xs text-muted-foreground">
                Идемпотентно: повторный запуск не создаёт дубликатов.
              </span>
            </div>
            {importError ? (
              <p className="text-sm text-destructive">{importError}</p>
            ) : null}
            {importDone ? (
              <div className="rounded-lg border bg-muted/40 p-3 text-sm">
                <p className="font-medium">Статус: {importDone.status}</p>
                <p className="text-muted-foreground">
                  Всего: {formatNumber(importDone.total_messages)} · импортировано:{" "}
                  {formatNumber(importDone.imported_messages)} · пропущено:{" "}
                  {formatNumber(importDone.skipped_duplicates)} · ошибок:{" "}
                  {formatNumber(importDone.error_count)}
                </p>
              </div>
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardContent className="space-y-4 p-5">
          <form
            className="grid gap-3 md:grid-cols-[1fr_180px_200px_auto]"
            onSubmit={(event) => {
              event.preventDefault();
              setOffset(0);
              setAppliedSearch(search.trim());
            }}
          >
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                className="pl-9"
                placeholder="Поиск по тексту…"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            </div>
            <Select
              value={messageType}
              onChange={(event) => {
                setMessageType(event.target.value);
                setOffset(0);
              }}
            >
              <option value="">Все типы</option>
              <option value="message">message</option>
              <option value="service">service</option>
            </Select>
            <Select
              value={channelId}
              onChange={(event) => {
                setChannelId(event.target.value);
                setOffset(0);
              }}
            >
              <option value="">Все каналы</option>
              {(channels.data ?? []).map((channel) => (
                <option key={channel.id} value={channel.id}>
                  {channel.title}
                </option>
              ))}
            </Select>
            <Button type="submit" size="sm">
              Найти
            </Button>
          </form>

          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>Всего сообщений: {formatNumber(total)}</span>
            <span>
              Показано {items.length} из {formatNumber(total)}
            </span>
          </div>

          {messages.isLoading ? <LoadingState /> : null}
          {messages.isError ? (
            <ErrorState
              message={(messages.error as Error).message}
              onRetry={() => messages.refetch()}
            />
          ) : null}

          {!messages.isLoading && !messages.isError && items.length === 0 ? (
            <EmptyState
              title="Сообщений нет"
              description="Импортируйте архив или измените фильтры."
            />
          ) : null}

          <div className="space-y-2">
            {items.map((message) => (
              <details
                key={message.id}
                className="group rounded-lg border p-3 transition-colors hover:bg-muted/30"
              >
                <summary className="cursor-pointer list-none">
                  <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <span>{formatDate(message.date)}</span>
                    <Badge variant="secondary">{message.message_type}</Badge>
                    <Badge variant="outline">
                      tg #{message.telegram_message_id}
                    </Badge>
                    {message.has_media ? (
                      <Badge variant="warning">
                        <ImageIcon className="mr-1 h-3 w-3" />
                        медиа: {message.media_count}
                      </Badge>
                    ) : null}
                  </div>
                  <p className="mt-2 line-clamp-2 text-sm">
                    {message.text?.trim() || "— без текста —"}
                  </p>
                </summary>
                <p className="mt-3 whitespace-pre-wrap rounded-md bg-muted/40 p-3 text-sm">
                  {message.text?.trim() || "— без текста —"}
                </p>
              </details>
            ))}
          </div>

          <div className="flex items-center justify-between">
            <Button
              variant="outline"
              size="sm"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
            >
              <ChevronLeft className="h-4 w-4" /> Назад
            </Button>
            <span className="text-xs text-muted-foreground">
              Смещение {offset}
            </span>
            <Button
              variant="outline"
              size="sm"
              disabled={!messages.data?.meta.has_more}
              onClick={() => setOffset(offset + PAGE_SIZE)}
            >
              Вперёд <ChevronRight className="h-4 w-4" />
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
