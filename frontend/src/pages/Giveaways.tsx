import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Gift, RefreshCw, Send, Sparkles, Ticket, Trophy } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Textarea } from "@/components/ui/input";
import { usePrimaryChannel } from "@/hooks/usePrimaryChannel";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/stores/auth";

interface Variant {
  audience: string;
  title: string;
  intro: string;
  prize: string;
}

interface Batch {
  id: string;
  week_of: string;
  variants: Variant[];
  source: string;
  announcement_id: string | null;
  announcement_status: string | null;
  prize: string | null;
  closes_at: string | null;
  entries: number;
  can_draw: boolean;
  result_status: string | null;
  winner_ticket: string | null;
  claim_code: string | null;
}

interface Overview {
  week_of: string;
  weekly: boolean;
  interval_weeks?: number;
  review_photo_required?: boolean;
  bot_configured: boolean;
  items: Batch[];
}

const statuses: Record<string, string> = {
  DRAFT: "Черновик", IN_REVIEW: "На согласовании", APPROVED: "Одобрено",
  SCHEDULED: "Запланировано", PUBLISHING: "Отправляется", REJECTED: "Отклонено",
  REVISION: "На доработке", CANCELLED: "Отменено", PUBLISHED: "Опубликовано",
};

function sunday(week: string) {
  const end = new Date(week + "T00:00:00Z");
  end.setUTCDate(end.getUTCDate() + 6);
  if (end.getTime() + 17 * 3600000 <= Date.now()) end.setUTCDate(end.getUTCDate() + 7);
  return end.toISOString().slice(0, 10) + "T20:00";
}

function dateMSK(iso: string) {
  return new Date(iso).toLocaleString("ru-RU", {
    timeZone: "Europe/Moscow", dateStyle: "long", timeStyle: "short",
  });
}

function ChooseIdea({ batch, ready, photoRequired, refresh }: {
  batch: Batch; ready: boolean; photoRequired: boolean; refresh: () => void;
}) {
  const [selected, setSelected] = useState(0);
  const [draft, setDraft] = useState(batch.variants[0]);
  const [deadline, setDeadline] = useState(() => sunday(batch.week_of));
  const [contact, setContact] = useState("@katproductolog");
  const launch = useMutation({
    mutationFn: () => apiRequest("/giveaways/" + batch.id + "/launch", {
      method: "POST",
      body: { ...draft, closes_at: deadline + ":00+03:00", contact: contact.trim() },
    }),
    onSuccess: refresh,
  });

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-semibold">Выберите одну идею на неделю</h2>
        <Badge variant="outline">{batch.source === "templates" ? "Шаблоны MANU" : batch.source === "codex" ? "Подборка Codex" : "Идеи AI"}</Badge>
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        {batch.variants.map((v, index) => (
          <button
            key={index}
            type="button"
            aria-pressed={selected === index}
            className="flex flex-col gap-2 rounded-xl border p-4 text-left transition hover:border-primary aria-pressed:border-primary aria-pressed:bg-accent"
            onClick={() => {
              if (index !== selected) { setSelected(index); setDraft(v); launch.reset(); }
            }}
          >
            <span className="flex w-full items-center justify-between text-xs text-primary">
              {v.audience} {selected === index && <Check className="h-4 w-4" />}
            </span>
            <span className="font-semibold">{v.title}</span>
            <span className="text-sm text-muted-foreground">{v.prize}</span>
          </button>
        ))}
      </div>
      <Card>
        <CardHeader><CardTitle>Анонс розыгрыша</CardTitle></CardHeader>
        <CardContent>
          <form
            className="grid gap-5 text-sm lg:grid-cols-2"
            onSubmit={(e) => { e.preventDefault(); launch.mutate(); }}
          >
            <div className="space-y-4">
              <label className="block space-y-1">
                <span>Название в редакции</span>
                <Input required minLength={3} maxLength={80} value={draft.title}
                  onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
              </label>
              <label className="block space-y-1">
                <span>Текст для подписчиков</span>
                <Textarea required minLength={10} maxLength={420} rows={5} value={draft.intro}
                  onChange={(e) => setDraft({ ...draft, intro: e.target.value })} />
              </label>
              <label className="block space-y-1">
                <span>Что получит победитель</span>
                <Textarea required minLength={3} maxLength={180} value={draft.prize}
                  onChange={(e) => setDraft({ ...draft, prize: e.target.value })} />
              </label>
            </div>
            <div className="space-y-4">
              <label className="block space-y-1">
                <span>Закрыть приём заявок по Москве</span>
                <Input type="datetime-local" value={deadline} required
                  onChange={(e) => setDeadline(e.target.value)} />
              </label>
              <label className="block space-y-1">
                <span>Кому победитель отправит личный код</span>
                <Input value={contact} required pattern="@[a-zA-Z][a-zA-Z0-9_]{4,31}"
                  placeholder="@username" onChange={(e) => setContact(e.target.value)} />
              </label>
              <div className="space-y-2 rounded-lg bg-muted/50 p-4 text-muted-foreground">
                <p className="font-medium text-foreground">Условия добавятся к посту</p>
                <p>Подписчик нажимает «Участвовать» и запускает бота. Один аккаунт получает один билет.</p>
                <p>После закрытия вы запускаете случайный выбор. Бот ещё раз проверяет подписку.</p>
              </div>
              {launch.error && <p role="alert" className="text-destructive">{launch.error.message}</p>}
              <Button type="submit" disabled={!ready || launch.isPending}>
                <Send className="h-4 w-4" /> {launch.isPending ? "Проверяем бота…" : photoRequired ? "Сохранить черновик" : "На согласование"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
    </section>
  );
}

function Round({ item, photoRequired, refresh }: { item: Batch; photoRequired: boolean; refresh: () => void }) {
  const [confirm, setConfirm] = useState(false);
  const draw = useMutation({
    mutationFn: () => apiRequest("/giveaways/" + item.id + "/draw", { method: "POST" }),
    onSuccess: refresh,
  });
  const status = item.result_status || item.announcement_status || "";
  const results = Boolean(item.result_status);
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-3">
          <Badge variant={status === "PUBLISHED" ? "success" : "secondary"}>
            {results ? "Итоги" : "Анонс"} · {statuses[status] ?? status}
          </Badge>
          <span className="flex items-center gap-1 text-sm">
            <Ticket className="h-4 w-4" /> Заявок — {item.entries}
          </span>
        </div>
        <CardTitle>{item.prize}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {photoRequired && status === "DRAFT" && <p>Перед согласованием к черновику нужно добавить фото. Это можно поручить Codex.</p>}
        {item.closes_at && <p>Окончание приёма — {dateMSK(item.closes_at)} мск</p>}
        {results && (
          item.winner_ticket ? (
            <div className="space-y-2 rounded-lg bg-accent p-4">
              <p className="font-semibold">Победил билет № {item.winner_ticket}</p>
              <details>
                <summary className="cursor-pointer">Сверить личный код победителя</summary>
                <p className="break-all font-mono">{item.claim_code}</p>
                <p>Код увидит только победитель в боте после публикации итогов. Не публикуйте его.</p>
              </details>
            </div>
          ) : <p>Подходящих заявок нет. Приз не разыгран.</p>
        )}
        {item.result_status === "CANCELLED" && (
          <Button variant="outline" onClick={() => draw.mutate()} disabled={draw.isPending}>
            {photoRequired ? "Восстановить черновик итогов" : "Вернуть те же итоги на согласование"}
          </Button>
        )}
        {item.can_draw && (
          confirm ? (
            <div className="space-y-2">
              <p>{photoRequired ? "Бот зафиксирует результат один раз и создаст черновик итогов." : "Бот зафиксирует результат один раз и отправит итоги на согласование."}</p>
              <div className="flex flex-wrap gap-2">
                <Button onClick={() => draw.mutate()} disabled={draw.isPending}>
                  {draw.isPending ? "Проверяем подписку…" : "Подтвердить итоги"}
                </Button>
                <Button variant="outline" disabled={draw.isPending} onClick={() => setConfirm(false)}>
                  Отмена
                </Button>
              </div>
            </div>
          ) : (
            <Button onClick={() => setConfirm(true)}>
              <Trophy className="h-4 w-4" />
              {item.entries ? "Выбрать победителя" : "Завершить без победителя"}
            </Button>
          )
        )}
        {draw.error && <p role="alert" className="text-destructive">{draw.error.message}</p>}
        <Link className="inline-block text-primary underline-offset-4 hover:underline" to="/posts">
          Открыть публикации →
        </Link>
      </CardContent>
    </Card>
  );
}

function ChannelGiveaways({ channelId, ownerId }: { channelId: string; ownerId: string }) {
  const queryClient = useQueryClient();
  const queryKey = ["giveaways", ownerId, channelId];
  const overview = useQuery({
    queryKey,
    queryFn: () => apiRequest<Overview>("/giveaways", { params: { channel_id: channelId } }),
    refetchInterval: 30000,
    gcTime: 0,
  });
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey });
    queryClient.invalidateQueries({ queryKey: ["posts"] });
  };
  const generate = useMutation({
    mutationFn: (source: "ai" | "templates") => apiRequest("/giveaways/generate", {
      method: "POST", body: { channel_id: channelId, source },
    }),
    onSuccess: refresh,
  });

  if (overview.isError) return <ErrorState message={overview.error.message} onRetry={refresh} />;
  if (!overview.data) return <LoadingState />;
  const { items, weekly, week_of, bot_configured, interval_weeks = 3, review_photo_required: photoRequired = false } = overview.data;
  const current = items.find((item) => item.week_of === week_of);
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-muted-foreground">
        <span>{weekly ? interval_weeks === 1 ? "Подборка каждый понедельник в 10:00 МСК" : `Подборка каждые ${interval_weeks} нед. в понедельник в 10:00 МСК` : "Ручной подбор идей"}</span>
        <Button size="sm" variant="outline" onClick={refresh} disabled={overview.isFetching}>
          <RefreshCw className="h-4 w-4" /> Обновить
        </Button>
      </div>
      {!bot_configured && (
        <p className="rounded-lg border bg-muted/40 p-3 text-sm">
          Идеи уже можно подготовить. Для приёма заявок подключите отдельного бота
          розыгрышей и добавьте его в администраторы канала.
        </p>
      )}
      {!current ? (
        <EmptyState
          title="Три идеи для клиентов и брендов"
          description="На каждую неделю сохраняется одна подборка. Выберите источник идей и отредактируйте понравившийся вариант."
          action={
            <div className="space-y-3">
              <div className="flex flex-wrap justify-center gap-2">
                <Button disabled={generate.isPending} onClick={() => generate.mutate("ai")}>
                  <Sparkles className="h-4 w-4" /> {generate.isPending ? "Готовим идеи…" : "Предложить с AI"}
                </Button>
                <Button variant="outline" disabled={generate.isPending}
                  onClick={() => generate.mutate("templates")}>
                  <Gift className="h-4 w-4" /> Взять шаблоны MANU
                </Button>
              </div>
              {generate.error && <p role="alert" className="text-sm text-destructive">{generate.error.message}</p>}
            </div>
          }
        />
      ) : (!current.announcement_id || current.announcement_status === "CANCELLED") && (
        <ChooseIdea key={current.id} batch={current} ready={bot_configured} photoRequired={photoRequired} refresh={refresh} />
      )}
      {items.filter((item) => item.announcement_id && item.announcement_status !== "CANCELLED")
        .map((item) => <Round key={item.id} item={item} photoRequired={photoRequired} refresh={refresh} />)}
    </div>
  );
}

export function GiveawaysPage() {
  const user = useAuthStore((state) => state.user);
  const owner = user?.roles.includes("OWNER");
  const primary = usePrimaryChannel(owner === true);
  if (!user || !owner) return <EmptyState title="Войдите как владелец канала" />;
  const channel = primary.data;
  return (
    <div className="space-y-5">
      <PageHeader
        title="Розыгрыши"
        description="Выберите приз, согласуйте анонс и подведите итоги среди подписчиков."
        actions={channel && (
          <Badge variant="secondary">
            {channel.username ? `@${channel.username}` : channel.title}
          </Badge>
        )}
      />
      {primary.isError ? (
        <ErrorState message={primary.error.message} onRetry={() => primary.refetch()} />
      ) : primary.isLoading ? <LoadingState /> : channel ? (
        <ChannelGiveaways key={channel.id} channelId={channel.id} ownerId={user.id} />
      ) : (
        <EmptyState
          title="Основной канал не найден"
          description="Проверьте ID основного канала и импортируйте его архив в разделе «История канала»."
        />
      )}
    </div>
  );
}
