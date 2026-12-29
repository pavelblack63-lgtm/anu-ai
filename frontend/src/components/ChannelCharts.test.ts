import { describe, expect, it } from "vitest";

import { activityWindow, rubricSlices } from "./ChannelCharts";
import { navigationFor } from "./layout/nav";

describe("График активности", () => {
  const start = { month: "2025-11", total: 14, with_text: 9 };
  const end = { month: "2026-02", total: 3, with_text: 2 };
  const december = { month: "2025-12", total: 0, with_text: 0 };
  const january = { month: "2026-01", total: 0, with_text: 0 };

  it("отсчитывает период от последней записи, отражая пропуск месяцев на границе года", () => {
    expect(activityWindow([start, end], 3)).toEqual([december, january, end]);
  });

  it("не добавляет нули до начала архива и после его конца", () => {
    expect(activityWindow([start, end], 12)).toEqual([start, december, january, end]);
    expect(activityWindow([end], 6)).toEqual([end]);
    expect(activityWindow([], 3)).toEqual([]);
  });
});

describe("Диаграмма рубрик", () => {
  it("объединяет рубрики после четвёртой, сохраняя исходные суммы", () => {
    const distribution = { А: 1, Б: 17, В: 30, Г: 4, Д: 10, Е: 22 };
    expect(rubricSlices(distribution)).toEqual([
      ["В", 30],
      ["Е", 22],
      ["Б", 17],
      ["Д", 10],
      ["Остальные", 5],
    ]);
    expect(distribution.А).toBe(1);
  });

  it("показывает пять рубрик по отдельности и пропускает пустые", () => {
    const entries = { А: 10, Б: 9, В: 8, Г: 7, Д: 6 };
    expect(rubricSlices({ ...entries, Е: 0 })).toEqual(Object.entries(entries));
    expect(rubricSlices({ А: 0 })).toEqual([]);
  });
});

it("раздел розыгрышей доступен в меню и поиске только владельцу", () => {
  const routes = (owner: boolean) => navigationFor(owner).flatMap(({ links }) => links.map(({ to }) => to));
  expect(routes(false)).not.toContain("/giveaways");
  expect(routes(true)).toContain("/giveaways");
  expect(routes(false)).toContain("/posts");
});
