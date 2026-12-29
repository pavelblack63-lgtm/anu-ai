import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  BookOpen,
  Check,
  ChevronDown,
  History,
  Image,
  Layers,
  Lightbulb,
  MessagesSquare,
  Plus,
  ScrollText,
  Sparkles,
  type LucideIcon,
} from "lucide-react";
import { Link } from "react-router-dom";

import { ActivityChart, RubricChart } from "@/components/ChannelCharts";
import { ErrorState, LoadingState } from "@/components/shared";
import { apiRequest } from "@/lib/api";
import { formatDate, formatNumber } from "@/lib/utils";
import { useAuthStore } from "@/stores/auth";
import type { AnalysisReport, DashboardSummary, HermesHealth } from "@/types";

const importLabels: Record<string, string> = {
  completed: "Завершён",
  running: "Идёт импорт",
  failed: "Ошибка",
  pending: "В очереди",
};
const ideaLabels: Record<string, string> = {
  proposed: "предложено",
  accepted: "принято",
  rejected: "отклонено",
  in_work: "в работе",
  approved: "одобрено",
  in_progress: "в работе",
  archived: "в архиве",
  used: "использовано",
};

function Stat({
  label,
  value,
  hint,
  icon: Icon,
  to,
}: {
  label: string;
  value: number;
  hint: string;
  icon: LucideIcon;
  to: string;
}) {
  return (
    <Link to={to} className="studio-panel studio-stat">
      <span className="stat-label">{label}</span>
      <span className="stat-icon">
        <Icon size={20} />
      </span>
      <strong>{formatNumber(value)}</strong>
      <span className="stat-hint">{hint}</span>
    </Link>
  );
}

function Details({ data }: { data: DashboardSummary }) {
  const { status, analysis, channel, import_stats: stats } = data;
  const hermes = useQuery({
    queryKey: ["hermes-health"],
    queryFn: () => apiRequest<HermesHealth>("/hermes/health"),
    retry: false,
    refetchInterval: 30_000,
  });
  return (
    <>
      <div className="studio-details">
        <section className="studio-panel">
          <div className="panel-heading">
            <h2>Канал и импорт</h2>
            <Link to="/history">
              <History size={16} />
              История
            </Link>
          </div>
          {channel ? (
            <>
              <p className="channel-name">{channel.title.replace(/❗\uFE0F?/g, "!")}</p>
              <dl className="studio-list">
                <div>
                  <dt>Telegram ID</dt>
                  <dd>{channel.telegram_id}</dd>
                </div>
                <div>
                  <dt>Запусков импорта</dt>
                  <dd>{formatNumber(stats.batches)}</dd>
                </div>
                <div>
                  <dt>Последний импорт</dt>
                  <dd>{formatDate(stats.last_finished_at)}</dd>
                </div>
                <div>
                  <dt>Статус</dt>
                  <dd>
                    {stats.last_status === "completed" && <Check size={16} />}
                    {stats.last_status
                      ? importLabels[stats.last_status] || stats.last_status
                      : "Нет запусков"}
                  </dd>
                </div>
              </dl>
            </>
          ) : (
            <div className="studio-blank">
              Проверьте ID канала и загрузите архив
              <Link to="/history">Перейти к импорту</Link>
            </div>
          )}
        </section>
        <section className="studio-panel">
          <div className="panel-heading">
            <h2>Состояние систем</h2>
            <Link to="/analytics">
              <Activity size={16} />
              Мониторинг
            </Link>
          </div>
          <dl className="studio-list">
            <div>
              <dt>База данных</dt>
              <dd>{status.database === "ok" ? "Доступна" : status.database}</dd>
            </div>
            <div>
              <dt>Hermes</dt>
              <dd>
                {hermes.isLoading
                  ? "Проверка…"
                  : hermes.data?.ok
                    ? "Доступен"
                    : hermes.data?.status || "Недоступен"}
              </dd>
            </div>
            <div>
              <dt>Авторизация</dt>
              <dd>{status.auth_required ? "Включена" : "Отключена"}</dd>
            </div>
            <div>
              <dt>Голос бренда</dt>
              <dd>{analysis.brand_voice ? "Профиль готов" : "Нет профиля"}</dd>
            </div>
            <div>
              <dt>Текстовая модель</dt>
              <dd>{status.llm_configured ? "настроена" : "не настроена"}</dd>
            </div>
          </dl>
          <p className="model-note">
            {status.llm_model && (
              <span>
                {status.llm_model}
                {status.llm_source === "database" ? " · из базы" : " · из .env"}
                <br />
              </span>
            )}
            {status.llm_configured && "Соединение здесь не проверяется. "}
            <Link to="/models">Модели</Link>
          </p>
        </section>
      </div>
      <nav className="studio-shortcuts" aria-label="Быстрые действия">
        <Link to="/analysis">
          <BookOpen size={17} />
          Анализ и голос бренда
        </Link>
        <Link to="/assistant">
          <Sparkles size={17} />
          Спросить AI
        </Link>
        <Link to="/media">
          <Image size={17} />
          Медиатека
        </Link>
        <Link to="/audit">
          <ScrollText size={17} />
          Журнал действий
        </Link>
      </nav>
    </>
  );
}

export function DashboardPage() {
  const canEdit = useAuthStore((state) =>
    state.user?.roles.some((role) => role === "EDITOR" || role === "OWNER"),
  );
  const summary = useQuery({
    queryKey: ["dashboard-summary"],
    queryFn: () => apiRequest<DashboardSummary>("/dashboard/summary"),
  });
  const channelId = summary.data?.channel?.id;
  const report = useQuery({
    queryKey: ["analysis-report", channelId],
    queryFn: () => apiRequest<AnalysisReport>("/analysis/report", { params: { channel_id: channelId } }),
    enabled: Boolean(channelId),
    retry: false,
  });
  if (summary.isError)
    return <ErrorState message={summary.error.message} onRetry={() => summary.refetch()} />;
  if (!summary.data) return <LoadingState />;
  const data = summary.data;
  const { channel, media, analysis, messages, ideas } = data;
  const channelLabel = channel?.username ? "@" + channel.username : channel?.title;
  const coverage = report.data?.classified_percent;
  const ideaHint = Object.entries(ideas.by_status)
    .map(([key, count]) => formatNumber(count) + " " + (ideaLabels[key] ?? key))
    .join(" · ");

  return (
    <div className="overview">
      <section className="editorial-cover">
        <div className="cover-inner">
          <div className="channel-handle">
            <span className="sr-only">Статистика основного канала {channelLabel}</span>
            <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <path
                fillRule="evenodd"
                d="M12 0a12 12 0 1 0 0 24 12 12 0 1 0 0-24Zm5.66 6.43c.55-.16.84.15.77.86-.27 2.8-1.42 8.19-1.9 10.36-.18.88-.75 1.06-1.47.58L10.6 15c-.75-.54-.38-1.02.04-1.44l4.44-4.18c.21-.25.03-.39-.26-.2l-6.37 4.1c-.59.37-.88.37-1.48.2l-2.78-.9c-.82-.3-.82-.71.07-1.07 3.32-1.39 11.31-4.43 13.4-5.08Z"
              />
            </svg>
            <span>{channelLabel || "Основной канал не найден"}</span>
          </div>
          <h1>Обзор канала</h1>
          <div className="cover-actions">
            {channel && canEdit ? (
              <Link to="/posts#post-title">
                <Plus size={19} />
                Новый пост
              </Link>
            ) : (
              <Link to="/history">
                <History size={18} />
                История
              </Link>
            )}
            <Link to="/assistant">
              <Sparkles size={18} />
              AI-ассистент
            </Link>
          </div>
        </div>
      </section>

      <div className="overview-stats">
        <Stat
          to="/history"
          label="Сообщения"
          value={messages.total}
          icon={MessagesSquare}
          hint={formatNumber(messages.with_text) + " с текстом"}
        />
        <Stat
          to="/analysis"
          label="С метками"
          value={analysis.classified}
          icon={Layers}
          hint={
            coverage != null
              ? coverage.toLocaleString("ru-RU", { maximumFractionDigits: 1 }) + "% от текстовых"
              : "Рубрик · " + formatNumber(analysis.rubrics)
          }
        />
        <Stat
          to="/media"
          label="Медиафайлы"
          value={media.total}
          icon={Image}
          hint={formatNumber(media.copied) + " в хранилище"}
        />
        <Stat
          to="/ideas"
          label="Идеи"
          value={ideas.total}
          icon={Lightbulb}
          hint={ideaHint || "Пока нет идей"}
        />
      </div>

      <div className="overview-charts">
        <ActivityChart activity={data.activity ?? []} />
        <section className="studio-panel rubric-card">
          <div className="panel-heading">
            <h2>Рубрики</h2>
            <Link to="/analysis">Подробнее</Link>
          </div>
          {report.isError ? (
            <ErrorState message={report.error.message} onRetry={() => report.refetch()} />
          ) : report.isLoading ? (
            <LoadingState />
          ) : !channelId ? (
            <div className="studio-blank">Загрузите архив основного канала</div>
          ) : (
            <RubricChart distribution={report.data?.rubric_distribution ?? {}} />
          )}
          {report.data && (
            <details className="rubric-info">
              <summary>
                Как рассчитано <ChevronDown size={16} />
              </summary>
              <p>
                {analysis.rubrics} рубрик · {analysis.segments} сегментов. Доли рассчитаны среди сообщений с
                рубриками. Метод —{" "}
                {report.data.classification_method === "keyword_heuristic"
                  ? "по ключевым словам"
                  : report.data.classification_method}
                .
              </p>
            </details>
          )}
        </section>
      </div>
      <Details data={data} />
    </div>
  );
}
