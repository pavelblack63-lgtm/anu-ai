import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import { describe, expect, it } from "vitest";

import type { DashboardSummary } from "@/types";

import { DashboardPage } from "./Dashboard";

function renderDashboard(
  status: DashboardSummary["status"],
  channel: DashboardSummary["channel"] = null,
) {
  const client = new QueryClient();
  client.setQueryData(["channels"], [{ id: "archive", title: "Работа" }]);
  client.setQueryData(["analysis-report", "archive"], {
    rubric_distribution: { "Чужая рубрика": 1 },
  });
  client.setQueryData(["analysis-report", "main"], {
    rubric_distribution: { "Гардероб": 1 },
    classification_method: "manual", classified_percent: 100,
  });
  client.setQueryData<DashboardSummary>(["dashboard-summary"], {
    channel,
    status,
    messages: { total: 0, with_text: 0, by_type: {} },
    import_stats: { batches: 0, last_status: null, last_total: null, last_imported: null, last_finished_at: null },
    analysis: { classified: 0, rubrics: 0, segments: 0, brand_voice: false },
    media: { total: 0, copied: 0, by_rights: {} },
    ideas: { total: 0, by_status: {} },
    knowledge: { documents: 0, chunks: 0 },
  });
  return renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <StaticRouter location="/">
        <DashboardPage />
      </StaticRouter>
    </QueryClientProvider>,
  );
}

describe("Dashboard", () => {
  const base = { database: "ok", codex_configured: true, auth_required: true };

  it("открывает рубрики по ID из сводки, даже если другой канал добавлен первым", () => {
    const html = renderDashboard({ ...base, llm_configured: false }, {
      id: "main", title: "MANU", username: "manustylist", telegram_id: -1001224099327,
    });
    expect(html).toContain("Статистика основного канала @manustylist");
    expect(html).toContain("Гардероб");
    expect(html).not.toContain("Чужая рубрика");
    expect(html).not.toContain("Работа");
  });

  it("при отсутствии основного канала предлагает импорт", () => {
    const html = renderDashboard({ ...base, llm_configured: false });
    expect(html).toContain("Основной канал не найден");
    expect(html).toContain("Перейти к импорту");
    expect(html).not.toContain("Чужая рубрика");
    expect(html).not.toContain("Работа");
  });

  it("показывает модель из БД, не обещая, что соединение работает", () => {
    const html = renderDashboard({
      ...base,
      llm_configured: true,
      llm_source: "database",
      llm_model: "deepseek-flash",
    });

    expect(html).toContain("deepseek-flash · из базы");
    expect(html).toContain("Соединение здесь не проверяется");
    expect(html).toContain('href="/models"');
  });

  it("сообщает об отсутствии настройки", () => {
    const html = renderDashboard({ ...base, llm_configured: false });
    expect(html).toContain("не настроена");
    expect(html).not.toContain("Соединение здесь не проверяется");
  });
});
