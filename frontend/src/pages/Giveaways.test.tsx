import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "@/lib/api";
import { useAuthStore } from "@/stores/auth";
import type { User } from "@/types";

import { GiveawaysPage } from "./Giveaways";

const variants = ["Разбор вещи", "Лукбук", "Три модели"].map((title, i) => ({
  audience: i === 2 ? "Бренды" : "Клиенты", title,
  intro: "Идея для подписчиков " + title, prize: title,
}));
let root: Root;
let container: HTMLDivElement;
let client: QueryClient;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(["channels"], [{ id: "channel", title: "MANU" }]);
  useAuthStore.setState({ user: { id: "owner", roles: ["OWNER"] } as User });
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  client.clear();
  useAuthStore.setState({ user: null });
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderRound(item: object, ready = true) {
  client.setQueryData(["giveaways", "owner", "channel"], {
    week_of: "2030-01-07", weekly: true, bot_configured: ready,
    items: [{ id: "batch", week_of: "2030-01-07", variants, ...item }],
  });
  act(() => root.render(
    <QueryClientProvider client={client}>
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <GiveawaysPage />
      </MemoryRouter>
    </QueryClientProvider>,
  ));
}

function button(label: string) {
  return Array.from(container.querySelectorAll("button")).find((b) => b.textContent?.includes(label))!;
}

describe("Розыгрыши MANU", () => {
  it("подставляет выбранный приз и московское время, запрашивает только согласование", async () => {
    const request = vi.spyOn(api, "apiRequest").mockImplementation(() => new Promise(() => {}));
    renderRound({});
    act(() => button("Три модели").click());
    expect(container.querySelector("textarea")?.value).toContain("Три модели");
    await act(async () => button("На согласование").click());
    expect(request).toHaveBeenCalledTimes(1);
    expect(request).toHaveBeenCalledWith("/giveaways/batch/launch", {
      method: "POST",
      body: { ...variants[2], contact: "@katproductolog", closes_at: "2030-01-13T20:00:00+03:00" },
    });
  });

  it("не даёт отправить анонс без настройки бота", () => {
    renderRound({}, false);
    expect(button("На согласование").disabled).toBe(true);
  });

  it("не предлагает выбор до срока", () => {
    renderRound({ announcement_id: "post", announcement_status: "PUBLISHED", can_draw: false });
    expect(button("Выбрать победителя")).toBeUndefined();
  });

  it("перед выбором победителя просит подтверждение", async () => {
    const request = vi.spyOn(api, "apiRequest").mockImplementation(() => new Promise(() => {}));
    renderRound({ announcement_id: "post", announcement_status: "PUBLISHED", can_draw: true, entries: 8 });
    act(() => button("Выбрать победителя").click());
    expect(request).not.toHaveBeenCalled();
    await act(async () => button("Подтвердить итоги").click());
    expect(request).toHaveBeenCalledWith("/giveaways/batch/draw", { method: "POST" });
  });

  it("скрывает панель от редактора", () => {
    useAuthStore.setState({ user: { id: "editor", roles: ["EDITOR"] } as User });
    renderRound({});
    expect(container.textContent).toContain("Войдите как владелец");
    expect(button("На согласование")).toBeUndefined();
  });
});
