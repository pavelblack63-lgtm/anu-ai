import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bell,
  CalendarClock,
  CheckCircle2,
  FileText,
  GitCompare,
  Pencil,
  Send,
  ShieldCheck,
  Sparkles,
  Undo2,
  Upload,
  XCircle,
} from "lucide-react";
import { useState } from "react";

import { PostEditor } from "@/components/PostEditor";
import {
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
} from "@/components/shared";
import { TelegramPreview } from "@/components/TelegramPreview";
import { FactCheckPanel, factCheckAllowsApproval, factCheckLabel } from "@/components/FactCheckPanel";
import { VersionDiff } from "@/components/VersionDiff";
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
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { apiRequest } from "@/lib/api";
import { formatDate, shortId } from "@/lib/utils";
import type { EditorChange } from "@/lib/tiptap";
import { useAuthStore } from "@/stores/auth";
import type {
  Channel,
  Post,
  PublishCheck,
  PublishJob,
  PublishingStatus,
  Rubric,
  Segment,
} from "@/types";

function reworkLabel(status: string): string {
  return ({
    queued: "AI: в очереди",
    running: "AI: дорабатывается",
    succeeded: "AI: завершено",
    failed: "AI: ошибка, можно повторить",
    stale: "AI: запрос устарел",
    disabled: "AI: автодоработка отключена",
    rate_limited: "AI: лимит исчерпан",
  } as Record<string, string>)[status] ?? status;
}

function statusVariant(status: string) {
  if (status === "APPROVED" || status === "SCHEDULED") return "success" as const;
  if (status === "REJECTED" || status === "CANCELLED" || status === "FAILED")
    return "danger" as const;
  if (status === "IN_REVIEW" || status === "REVISION") return "warning" as const;
  return "secondary" as const;
}

export function PostsPage() {
  const queryClient = useQueryClient();
  const user = useAuthStore((state) => state.user);
  const isOwner = Boolean(user?.roles.includes("OWNER"));
  const canEdit = Boolean(
    user?.roles.some((role) => role === "OWNER" || role === "EDITOR"),
  );

  const [title, setTitle] = useState("");
  const [editing, setEditing] = useState<{
    id: string;
    title: string;
    content: string;
  } | null>(null);
  const [draft, setDraft] = useState<EditorChange | null>(null);
  const [editorKey, setEditorKey] = useState(0);
  const [scheduledAt, setScheduledAt] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [versionsFor, setVersionsFor] = useState<string | null>(null);
  const [factCheckingFor, setFactCheckingFor] = useState<string | null>(null);
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string } | null>(
    null,
  );
  const [checks, setChecks] = useState<Record<string, PublishCheck>>({});

  const channels = useQuery({
    queryKey: ["channels"],
    queryFn: () => apiRequest<Channel[]>("/channels"),
    staleTime: 30_000,
  });
  const channelId = channels.data?.[0]?.id;

  const publishingTarget = useQuery({
    queryKey: ["publishing-status"],
    queryFn: () => apiRequest<PublishingStatus>("/publishing/status"),
    enabled: isOwner,
  });

  const rubrics = useQuery({
    queryKey: ["rubrics"],
    queryFn: () => apiRequest<Rubric[]>("/analysis/rubrics"),
  });
  const segments = useQuery({
    queryKey: ["segments"],
    queryFn: () => apiRequest<Segment[]>("/analysis/segments"),
  });

  const posts = useQuery({
    queryKey: ["posts", statusFilter],
    queryFn: () =>
      apiRequest<Post[]>("/posts", {
        params: { status: statusFilter || undefined, limit: 100 },
      }),
    refetchInterval: (query) =>
      query.state.data?.some((post) => ["queued", "running"].includes(post.rework_job?.status ?? ""))
        ? 5000
        : false,
  });

  const checkingPost = posts.data?.find((post) => post.id === factCheckingFor);

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["posts"] });
    queryClient.invalidateQueries({ queryKey: ["calendar"] });
    queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
  };

  const onError = (error: unknown) =>
    setMessage({ kind: "error", text: (error as Error).message });
  const onOk = (text: string) => {
    setMessage({ kind: "ok", text });
    refresh();
  };

  const create = useMutation({
    mutationFn: () =>
      apiRequest<Post>("/posts", {
        method: "POST",
        body: {
          channel_id: channelId,
          title,
          content: draft?.text ?? "",
          telegram_entities: draft?.entities ?? null,
          editor_doc: draft?.doc ?? null,
          scheduled_at: scheduledAt ? new Date(scheduledAt).toISOString() : null,
        },
      }),
    onSuccess: () => {
      setTitle("");
      setDraft(null);
      setEditorKey((value) => value + 1);
      setScheduledAt("");
      onOk("Черновик создан.");
    },
    onError,
  });

  const submit = useMutation({
    mutationFn: (id: string) =>
      apiRequest<Post>(`/posts/${id}/submit`, { method: "POST" }),
    onSuccess: () => onOk("Публикация отправлена на согласование."),
    onError,
  });

  const approve = useMutation({
    mutationFn: (post: Post) => {
      const versionId = post.current_version?.id;
      const target = publishingTarget.data?.channel;
      if (!versionId || !target) {
        throw new Error("Не удалось определить версию или адресат Telegram.");
      }
      return apiRequest<Post>(`/posts/${post.id}/approve`, {
        method: "POST",
        body: { expected_version_id: versionId, expected_telegram_target: target },
      });
    },
    onSuccess: () => onOk("Публикация одобрена владельцем."),
    onError: (error) => {
      onError(error);
      queryClient.invalidateQueries({ queryKey: ["publishing-status"] });
      refresh();
    },
  });

  const reject = useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string }) =>
      apiRequest<Post>(`/posts/${id}/reject`, {
        method: "POST",
        body: { reason },
      }),
    onSuccess: () => onOk("Публикация отклонена."),
    onError,
  });

  const cancel = useMutation({
    mutationFn: (id: string) =>
      apiRequest<Post>(`/posts/${id}/cancel`, { method: "POST" }),
    onSuccess: () => onOk("Публикация отменена."),
    onError,
  });

  const requestRevision = useMutation({
    mutationFn: ({ id, comment }: { id: string; comment: string }) =>
      apiRequest<Post>(`/posts/${id}/revision`, {
        method: "POST",
        body: { comment },
      }),
    onSuccess: (post) => onOk(
      post.rework_job ? reworkLabel(post.rework_job.status) : "Публикация возвращена на доработку."
    ),
    onError,
  });

  const rework = useMutation({
    mutationFn: (id: string) =>
      apiRequest<Post>(`/posts/${id}/rework`, { method: "POST" }),
    onSuccess: (post) => onOk(
      post.rework_job ? reworkLabel(post.rework_job.status) : "Запрос на доработку сохранён."
    ),
    onError: (error) => { onError(error); refresh(); },
  });

  const saveEdit = useMutation({
    mutationFn: (payload: { id: string; title: string; content: string }) =>
      apiRequest<Post>(`/posts/${payload.id}`, {
        method: "PUT",
        body: { title: payload.title, content: payload.content },
      }),
    onSuccess: (post) => {
      setEditing(null);
      onOk(
        post.status === "REVISION"
          ? "Новая версия сохранена. Публикация остаётся на доработке — отправьте её на согласование."
          : "Новая версия сохранена.",
      );
    },
    onError,
  });

  const handleRevision = (id: string) => {
    const comment = window.prompt("Что исправить? Комментарий для доработки:");
    if (comment === null) return;
    requestRevision.mutate({ id, comment });
  };

  const startEdit = (post: Post) => {
    setEditing({
      id: post.id,
      title: post.current_version?.title ?? post.title,
      content: post.current_version?.content ?? "",
    });
  };

  const check = useMutation({
    mutationFn: (id: string) =>
      apiRequest<PublishCheck>(`/posts/${id}/publish-check`),
    onSuccess: (result) =>
      setChecks((current) => ({ ...current, [result.post_id]: result })),
    onError,
  });

  const notify = useMutation({
    mutationFn: (id: string) =>
      apiRequest(`/telegram/notify/${id}`, { method: "POST" }),
    onSuccess: () => onOk("Публикация отправлена владельцу в Telegram."),
    onError,
  });

  const publish = useMutation({
    mutationFn: (id: string) =>
      apiRequest<PublishJob>(`/publishing/posts/${id}`, { method: "POST" }),
    onSuccess: (job) => {
      refresh();
      if (job.status === "published") {
        onOk(
          `Опубликовано в Telegram (message_id=${job.telegram_message_id ?? "—"}).`,
        );
      } else if (job.status === "needs_review") {
        setMessage({
          kind: "error",
          text: `Результат отправки неизвестен (job ${shortId(job.id)}). Требуется ручная сверка — повтор запрещён.`,
        });
      } else {
        onOk(`Задача публикации: ${job.status}.`);
      }
    },
    onError,
  });

  const handleReject = (id: string) => {
    const reason = window.prompt("Причина отклонения (необязательно):") ?? "";
    reject.mutate({ id, reason });
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Публикации"
        description="Черновики, версии и согласование. Публикация разрешена только после одобрения OWNER."
        actions={
          <Badge variant="outline">
            Версии неизменяемы · content_hash
          </Badge>
        }
      />

      {message ? (
        <p
          className={
            message.kind === "ok"
              ? "rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm text-emerald-700 dark:text-emerald-400"
              : "rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive"
          }
        >
          {message.text}
        </p>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Новый черновик</CardTitle>
          <CardDescription>
            Редактирование после согласования создаст новую версию и сбросит approval.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="grid gap-3 md:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="post-title">Заголовок</Label>
              <Input
                id="post-title"
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                placeholder="Например: Капсула на осень"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="post-schedule">Запланировать (опционально)</Label>
              <Input
                id="post-schedule"
                type="datetime-local"
                value={scheduledAt}
                onChange={(event) => setScheduledAt(event.target.value)}
              />
            </div>
          </div>
          <div className="space-y-1">
            <Label>Текст</Label>
            <div className="grid gap-3 lg:grid-cols-2">
              <PostEditor key={editorKey} onChange={setDraft} />
              <TelegramPreview html={draft?.html ?? ""} />
            </div>
            <p className="text-xs text-muted-foreground">
              Форматирование сохраняется в entities (UTF-16 offsets) и предпросмотре.
            </p>
          </div>
          <div className="flex items-center gap-3">
            <Button
              disabled={!channelId || !draft?.text.trim() || create.isPending}
              onClick={() => create.mutate()}
            >
              <FileText className="h-4 w-4" /> Создать черновик
            </Button>
            <p className="text-xs text-muted-foreground">
              Рубрики: {(rubrics.data ?? []).length} · сегменты:{" "}
              {(segments.data ?? []).length}
            </p>
          </div>
        </CardContent>
      </Card>

      {editing ? (
        <Card>
          <CardHeader>
            <CardTitle>Редактировать публикацию</CardTitle>
            <CardDescription>
              Сохранение создаст новую неизменяемую версию и сбросит согласование.
              Для публикации на доработке статус REVISION сохраняется до повторной
              отправки на согласование.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="space-y-1">
              <Label htmlFor="edit-title">Заголовок</Label>
              <Input
                id="edit-title"
                value={editing.title}
                onChange={(event) =>
                  setEditing({ ...editing, title: event.target.value })
                }
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="edit-content">Текст</Label>
              <textarea
                id="edit-content"
                rows={10}
                className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm shadow-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                value={editing.content}
                onChange={(event) =>
                  setEditing({ ...editing, content: event.target.value })
                }
              />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                disabled={saveEdit.isPending || !editing.content.trim()}
                onClick={() => saveEdit.mutate(editing)}
              >
                Сохранить новую версию
              </Button>
              <Button variant="ghost" onClick={() => setEditing(null)}>
                Отмена
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : null}

      {checkingPost?.current_version && (
        <FactCheckPanel
          key={checkingPost.current_version.id}
          post={checkingPost}
          version={checkingPost.current_version}
          onSaved={refresh}
          onClose={() => setFactCheckingFor(null)}
        />
      )}

      <Card>
        <CardContent className="space-y-4 p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Select
              className="max-w-xs"
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value)}
            >
              <option value="">Все статусы</option>
              {[
                "DRAFT",
                "IN_REVIEW",
                "REVISION",
                "APPROVED",
                "SCHEDULED",
                "REJECTED",
                "CANCELLED",
                "PUBLISHED",
              ].map((status) => (
                <option key={status} value={status}>
                  {status}
                </option>
              ))}
            </Select>
            <span className="text-xs text-muted-foreground">
              {isOwner ? "Роль OWNER: согласование доступно" : "Согласование доступно только OWNER"}
            </span>
          </div>

          {posts.isLoading ? <LoadingState /> : null}
          {posts.isError ? (
            <ErrorState
              message={(posts.error as Error).message}
              onRetry={() => posts.refetch()}
            />
          ) : null}
          {!posts.isLoading && (posts.data ?? []).length === 0 ? (
            <EmptyState
              title="Публикаций нет"
              description="Создайте первый черновик."
            />
          ) : null}

          {(posts.data ?? []).length > 0 ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Публикация</TableHead>
                  <TableHead>Статус</TableHead>
                  <TableHead>Версия</TableHead>
                  <TableHead>Время</TableHead>
                  <TableHead>Действия</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(posts.data ?? []).map((post) => {
                  const decision = checks[post.id];
                  return (
                    <TableRow key={post.id}>
                      <TableCell>
                        <p className="font-medium">{post.title || "Без заголовка"}</p>
                        <p className="font-mono text-xs text-muted-foreground">
                          {shortId(post.id)} · hash{" "}
                          {post.current_version?.content_hash.slice(0, 8) ?? "—"}
                        </p>
                      </TableCell>
                      <TableCell>
                        <Badge variant={statusVariant(post.status)}>
                          {post.status}
                        </Badge>
                        {post.approval?.status === "active" ? (
                          <p className="mt-1 text-xs text-muted-foreground">
                            Адресат: {post.approval.telegram_target ?? "не зафиксирован; согласуйте заново"}
                          </p>
                        ) : null}
                        {post.rework_job ? (
                          <p className="mt-1 max-w-[16rem] text-xs text-muted-foreground">
                            {reworkLabel(post.rework_job.status)}
                            {post.rework_job.error ? `: ${post.rework_job.error}` : ""}
                          </p>
                        ) : null}
                        {post.status === "REVISION" && post.revision_comment ? (
                          <p className="mt-1 max-w-[16rem] text-xs text-amber-700 dark:text-amber-400">
                            ↩️ {post.revision_comment}
                          </p>
                        ) : null}
                      </TableCell>
                      <TableCell className="text-sm">
                        v{post.current_version?.version_number ?? "—"}
                        <p className="mt-1 text-xs text-muted-foreground">
                          {factCheckLabel(post.current_version)}
                          {post.fact_check_required === false ? " (необязательно)" : ""}
                        </p>
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground">
                        {formatDate(post.scheduled_at)}
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-wrap gap-1">
                          {["DRAFT", "REJECTED", "REVISION"].includes(post.status) ? (
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => submit.mutate(post.id)}
                            >
                              <Send className="h-3.5 w-3.5" /> На согласование
                            </Button>
                          ) : null}
                          {canEdit &&
                          !["PUBLISHED", "PUBLISHING", "CANCELLED"].includes(
                            post.status,
                          ) ? (
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => startEdit(post)}
                            >
                              <Pencil className="h-3.5 w-3.5" /> Редактировать
                            </Button>
                          ) : null}
                          {canEdit && post.current_version &&
                          !["PUBLISHED", "PUBLISHING", "CANCELLED"].includes(post.status) ? (
                            <Button size="sm" variant="outline"
                              onClick={() => setFactCheckingFor(post.id)}>
                              Проверка фактов
                            </Button>
                          ) : null}
                          {post.status === "REVISION" && canEdit ? (
                            <Button
                              size="sm"
                              variant="secondary"
                              onClick={() => rework.mutate(post.id)}
                              disabled={rework.isPending || (
                                post.rework_job?.version_id === post.current_version?.id &&
                                ["queued", "running"].includes(post.rework_job?.status ?? "")
                              )}
                            >
                              <Sparkles className="h-3.5 w-3.5" /> Доработать с AI
                            </Button>
                          ) : null}
                          {post.status === "IN_REVIEW" && canEdit ? (
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => handleRevision(post.id)}
                            >
                              <Undo2 className="h-3.5 w-3.5" /> На доработку
                            </Button>
                          ) : null}
                          {["APPROVED", "SCHEDULED"].includes(post.status) &&
                          isOwner ? (
                            <Button
                              size="sm"
                              onClick={() => publish.mutate(post.id)}
                              disabled={publish.isPending || !factCheckAllowsApproval(post)}
                            >
                              <Upload className="h-3.5 w-3.5" /> Опубликовать
                            </Button>
                          ) : null}
                          {post.status === "IN_REVIEW" && isOwner ? (
                            <>
                              <Button
                                size="sm"
                                onClick={() => approve.mutate(post)}
                                disabled={approve.isPending || !publishingTarget.data?.channel || !post.current_version || !factCheckAllowsApproval(post)}
                              >
                                <CheckCircle2 className="h-3.5 w-3.5" /> Одобрить
                                {publishingTarget.data?.channel
                                  ? ` для ${publishingTarget.data.channel}`
                                  : " (канал не настроен)"}
                              </Button>
                              <Button
                                size="sm"
                                variant="outline"
                                onClick={() => handleReject(post.id)}
                              >
                                <XCircle className="h-3.5 w-3.5" /> Отклонить
                              </Button>
                              <Button
                                size="sm"
                                variant="secondary"
                                onClick={() => notify.mutate(post.id)}
                                disabled={notify.isPending}
                              >
                                <Bell className="h-3.5 w-3.5" /> В Telegram
                              </Button>
                            </>
                          ) : null}
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => check.mutate(post.id)}
                          >
                            <ShieldCheck className="h-3.5 w-3.5" /> Проверка
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() =>
                              setVersionsFor((current) =>
                                current === post.id ? null : post.id,
                              )
                            }
                          >
                            <GitCompare className="h-3.5 w-3.5" /> Версии
                          </Button>
                          {!["PUBLISHED", "CANCELLED"].includes(post.status) ? (
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => cancel.mutate(post.id)}
                            >
                              Отменить
                            </Button>
                          ) : null}
                        </div>
                        {decision ? (
                          <p
                            className={
                              decision.allowed
                                ? "mt-2 text-xs text-emerald-600 dark:text-emerald-400"
                                : "mt-2 text-xs text-amber-700 dark:text-amber-400"
                            }
                          >
                            {decision.allowed ? "✓ " : "✕ "}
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

      {versionsFor ? (
        <VersionDiff postId={versionsFor} onClose={() => setVersionsFor(null)} />
      ) : null}

      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <CalendarClock className="h-4 w-4" />
        Перенос времени после одобрения аннулирует согласование.
      </div>
    </div>
  );
}
