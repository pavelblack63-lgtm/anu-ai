import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Download,
  Image as ImageIcon,
  Search,
  ShieldAlert,
  Wand2,
  XCircle,
} from "lucide-react";
import { useState } from "react";

import {
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
} from "@/components/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { apiRequest } from "@/lib/api";
import { shortId } from "@/lib/utils";
import type {
  Channel,
  MediaItem,
  MediaSearchResult,
  MediaUsageDecision,
  PublicSettings,
} from "@/types";

function rightsVariant(status: string | null) {
  if (status === "owned" || status === "clear") return "success" as const;
  if (status === "blocked") return "danger" as const;
  return "warning" as const;
}

export function MediaPage() {
  const queryClient = useQueryClient();
  const [kind, setKind] = useState("");
  const [rights, setRights] = useState("");
  const [exportRoot, setExportRoot] = useState("");
  const [usage, setUsage] = useState<Record<string, MediaUsageDecision>>({});
  const [actionError, setActionError] = useState<string | null>(null);

  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<MediaSearchResult[] | null>(
    null,
  );
  const [searchError, setSearchError] = useState<string | null>(null);
  const [generationPrompt, setGenerationPrompt] = useState("");
  const [generationError, setGenerationError] = useState<string | null>(null);

  const settings = useQuery({
    queryKey: ["public-settings"],
    queryFn: () => apiRequest<PublicSettings>("/settings/public"),
    staleTime: 60_000,
  });

  const channels = useQuery({
    queryKey: ["channels"],
    queryFn: () => apiRequest<Channel[]>("/channels"),
    staleTime: 30_000,
  });
  const channelId = channels.data?.[0]?.id;

  const media = useQuery({
    queryKey: ["media", { kind, rights }],
    queryFn: () =>
      apiRequest<MediaItem[]>("/media", {
        params: { kind: kind || undefined, rights_status: rights || undefined, limit: 100 },
      }),
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["media"] });
    queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
  };

  const ingest = useMutation({
    mutationFn: (id: string) =>
      apiRequest<MediaItem>(`/media/${id}/ingest`, {
        method: "POST",
        params: { export_root: exportRoot || undefined },
      }),
    onSuccess: () => {
      setActionError(null);
      refresh();
    },
    onError: (error) => setActionError((error as Error).message),
  });

  const updateRights = useMutation({
    mutationFn: ({ id, status, license }: { id: string; status: string; license?: string }) =>
      apiRequest<MediaItem>(`/media/${id}/rights`, {
        method: "PATCH",
        body: { rights_status: status, license_name: license },
      }),
    onSuccess: () => {
      setActionError(null);
      refresh();
    },
    onError: (error) => setActionError((error as Error).message),
  });

  const checkUsage = useMutation({
    mutationFn: (id: string) =>
      apiRequest<MediaUsageDecision>(`/media/${id}/usage-check`, { method: "POST" }),
    onSuccess: (decision, id) => {
      setUsage((current) => ({ ...current, [id]: decision }));
    },
    onError: (error) => setActionError((error as Error).message),
  });

  const search = useMutation({
    mutationFn: () =>
      apiRequest<MediaSearchResult[]>("/media/search", {
        method: "POST",
        body: { query: searchQuery, limit: 10 },
      }),
    onSuccess: (results) => {
      setSearchResults(results);
      setSearchError(null);
    },
    onError: (error) => {
      setSearchResults(null);
      setSearchError((error as Error).message);
    },
  });

  const generate = useMutation({
    mutationFn: () =>
      apiRequest<MediaItem>("/media/generate", {
        method: "POST",
        body: { channel_id: channelId, prompt: generationPrompt, width: 1024, height: 1024 },
      }),
    onSuccess: () => {
      setGenerationPrompt("");
      setGenerationError(null);
      refresh();
    },
    onError: (error) => setGenerationError((error as Error).message),
  });

  const handleRights = (asset: MediaItem, status: string) => {
    let license: string | undefined;
    if (status === "clear") {
      const entered = window.prompt(
        "Укажите лицензию (название или URL), подтверждающую право использования:",
      );
      if (!entered || !entered.trim()) return;
      license = entered.trim();
    }
    updateRights.mutate({ id: asset.id, status, license });
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Медиатека"
        description="Хранилище и права. Публикация разрешена только при подтверждённых правах; при сомнении — запрет."
        actions={
          <Badge variant="outline">
            Файлы: {media.data?.length ?? 0}
          </Badge>
        }
      />

      {actionError ? (
        <p className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
          {actionError}
        </p>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Ингест из Telegram-экспорта</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="grid gap-3 md:grid-cols-[1fr_auto]">
            <div className="space-y-1">
              <Label htmlFor="export-root">Каталог оригинального экспорта</Label>
              <Input
                id="export-root"
                placeholder="/path/to/ChatExport_... (photos/ внутри)"
                value={exportRoot}
                onChange={(event) => setExportRoot(event.target.value)}
              />
            </div>
            <div className="flex items-end">
              <p className="text-xs text-muted-foreground">
                Копируется только выбранный файл, не весь архив.
              </p>
            </div>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardContent className="space-y-4 p-5">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Select value={kind} onChange={(event) => setKind(event.target.value)}>
              <option value="">Все типы</option>
              <option value="photo">photo</option>
              <option value="video_file">video_file</option>
              <option value="voice_message">voice_message</option>
              <option value="animation">animation</option>
              <option value="document">document</option>
              <option value="generated_image">generated_image</option>
            </Select>
            <Select value={rights} onChange={(event) => setRights(event.target.value)}>
              <option value="">Все права</option>
              <option value="owned">owned</option>
              <option value="clear">clear</option>
              <option value="unclear">unclear</option>
              <option value="blocked">blocked</option>
            </Select>
            <div className="text-xs text-muted-foreground sm:col-span-2 sm:self-center">
              «unclear» и пусто — публикация запрещена (fail-closed).
            </div>
          </div>

          {media.isLoading ? <LoadingState /> : null}
          {media.isError ? (
            <ErrorState
              message={(media.error as Error).message}
              onRetry={() => media.refetch()}
            />
          ) : null}
          {!media.isLoading && (media.data ?? []).length === 0 ? (
            <EmptyState
              title="Медиатека пуста"
              description="Импортируйте архив и выполните ингест выбранного файла."
            />
          ) : null}

          {(media.data ?? []).length > 0 ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>ID</TableHead>
                  <TableHead>Тип / источник</TableHead>
                  <TableHead>Права</TableHead>
                  <TableHead>Файл</TableHead>
                  <TableHead>Действия</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(media.data ?? []).map((asset) => {
                  const decision = usage[asset.id];
                  return (
                    <TableRow key={asset.id}>
                      <TableCell className="font-mono text-xs">
                        {shortId(asset.id)}
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-col gap-1">
                          <Badge variant="secondary">{asset.kind}</Badge>
                          <span className="text-xs text-muted-foreground">
                            {asset.source_type}
                          </span>
                        </div>
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-col gap-1">
                          <Badge variant={rightsVariant(asset.rights_status)}>
                            {asset.rights_status ?? "unset"}
                          </Badge>
                          <Select
                            className="h-8 text-xs"
                            value={asset.rights_status ?? ""}
                            onChange={(event) => handleRights(asset, event.target.value)}
                          >
                            <option value="" disabled>
                              —
                            </option>
                            <option value="owned">owned</option>
                            <option value="clear">clear</option>
                            <option value="unclear">unclear</option>
                            <option value="blocked">blocked</option>
                          </Select>
                        </div>
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground">
                        {asset.local_path ? (
                          <span className="break-all">{asset.local_path}</span>
                        ) : (
                          <Badge variant="warning">не скопирован</Badge>
                        )}
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-wrap gap-1">
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={ingest.isPending}
                            onClick={() => ingest.mutate(asset.id)}
                          >
                            <Download className="h-3.5 w-3.5" /> Ингест
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={checkUsage.isPending}
                            onClick={() => checkUsage.mutate(asset.id)}
                          >
                            <ShieldAlert className="h-3.5 w-3.5" /> Проверить
                          </Button>
                        </div>
                        {decision ? (
                          <p
                            className={
                              decision.allowed
                                ? "mt-2 flex items-center gap-1 text-xs text-emerald-600 dark:text-emerald-400"
                                : "mt-2 flex items-center gap-1 text-xs text-amber-700 dark:text-amber-400"
                            }
                          >
                            {decision.allowed ? (
                              <CheckCircle2 className="h-3.5 w-3.5" />
                            ) : (
                              <XCircle className="h-3.5 w-3.5" />
                            )}
                            {decision.reason}
                          </p>
                        ) : null}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          ) : null}
        </CardContent>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Поиск изображений</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {!settings.data?.image_search_configured ? (
              <p className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-800 dark:text-amber-400">
                Провайдер поиска не настроен — запрос вернёт 503. Это честный отказ, без демо-картинок.
              </p>
            ) : null}
            <div className="flex gap-2">
              <Input
                placeholder="Например: капсульный гардероб"
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
              />
              <Button
                size="sm"
                disabled={!searchQuery.trim() || search.isPending}
                onClick={() => search.mutate()}
                title={settings.data?.image_search_configured ? "Найти" : "Провайдер не настроен"}
              >
                <Search className="h-4 w-4" />
              </Button>
            </div>
            {searchError ? (
              <p className="text-sm text-destructive">{searchError}</p>
            ) : null}
            {searchResults ? (
              <div className="space-y-2">
                {searchResults.length === 0 ? (
                  <p className="text-sm text-muted-foreground">Ничего не найдено.</p>
                ) : (
                  searchResults.map((result) => (
                    <a
                      key={`${result.provider}:${result.provider_id}`}
                      href={result.source_url}
                      target="_blank"
                      rel="noreferrer"
                      className="block rounded-lg border p-3 text-sm hover:bg-muted/30"
                    >
                      <p className="font-medium">{result.description ?? result.source_url}</p>
                      <p className="text-xs text-muted-foreground">
                        {result.provider} · {result.author ?? "автор неизвестен"} ·{" "}
                        {result.license_name ?? "лицензия неизвестна"}
                      </p>
                    </a>
                  ))
                )}
              </div>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Генерация изображения</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {!settings.data?.image_generation_configured ? (
              <p className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-800 dark:text-amber-400">
                Провайдер генерации не настроен — запрос вернёт 503.
              </p>
            ) : null}
            <Input
              placeholder="Промпт для генерации"
              value={generationPrompt}
              onChange={(event) => setGenerationPrompt(event.target.value)}
            />
            <Button
              size="sm"
              disabled={!generationPrompt.trim() || generate.isPending || !channelId}
              onClick={() => generate.mutate()}
            >
              <Wand2 className="h-4 w-4" /> Сгенерировать
            </Button>
            {generationError ? (
              <p className="text-sm text-destructive">{generationError}</p>
            ) : null}
            <p className="text-xs text-muted-foreground">
              Сгенерированное получает статус «unclear»: использовать в публикации
              можно только после подтверждения прав.
            </p>
          </CardContent>
        </Card>
      </div>

      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <ImageIcon className="h-4 w-4" />
        Файлы хранятся контент-адресно (SHA-256) и дедуплицируются.
      </div>
    </div>
  );
}
