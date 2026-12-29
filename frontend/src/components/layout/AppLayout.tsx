import { useQuery } from "@tanstack/react-query";
import { LogOut, Moon, Sun, X } from "lucide-react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";

import { NAV_ITEMS } from "@/components/layout/nav";
import { Button } from "@/components/ui/button";
import { apiRequest } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/auth";
import { useThemeStore } from "@/stores/theme";
import type { PublicSettings } from "@/types";

interface AppLayoutProps {
  mobileOpen: boolean;
  onCloseMobile: () => void;
  onOpenMobile: () => void;
}

export function AppLayout({
  mobileOpen,
  onCloseMobile,
  onOpenMobile,
}: AppLayoutProps) {
  const { pathname } = useLocation();
  const current =
    NAV_ITEMS.find(
      (item) => pathname === item.to || (!item.end && pathname.startsWith(`${item.to}/`)),
    ) ?? NAV_ITEMS[0];

  const user = useAuthStore((state) => state.user);
  const logout = useAuthStore((state) => state.logout);
  const theme = useThemeStore((state) => state.theme);
  const toggleTheme = useThemeStore((state) => state.toggle);

  const { data: settings } = useQuery({
    queryKey: ["public-settings"],
    queryFn: () => apiRequest<PublicSettings>("/settings/public"),
    staleTime: 60_000,
  });

  return (
    <div className="min-h-screen">
      {mobileOpen ? (
        <div
          className="fixed inset-0 z-30 bg-black/40 lg:hidden"
          onClick={onCloseMobile}
          aria-hidden
        />
      ) : null}

      <aside
        className={cn(
          "fixed inset-y-0 left-0 z-40 flex w-64 flex-col border-r bg-card transition-transform duration-200 lg:translate-x-0",
          mobileOpen ? "translate-x-0" : "-translate-x-full",
        )}
      >
        <div className="flex h-14 items-center justify-between border-b px-4">
          <Link to="/" className="flex items-center gap-2" onClick={onCloseMobile}>
            <span className="grid h-8 w-8 place-items-center rounded-lg bg-primary text-sm font-bold text-primary-foreground">
              M
            </span>
            <span className="font-semibold tracking-tight">MANU AI</span>
          </Link>
          <button
            type="button"
            className="rounded-md p-1 text-muted-foreground hover:bg-accent lg:hidden"
            onClick={onCloseMobile}
            aria-label="Закрыть меню"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <nav className="flex-1 space-y-1 overflow-y-auto p-3">
          {NAV_ITEMS.map((item) => {
            if (item.to === "/giveaways" && !user?.roles.includes("OWNER")) return null;
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                onClick={onCloseMobile}
                className={({ isActive }) =>
                  cn(
                    "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                    isActive
                      ? "bg-primary/10 text-primary"
                      : "text-muted-foreground hover:bg-accent hover:text-foreground",
                  )
                }
              >
                <Icon className="h-4 w-4" />
                {item.label}
              </NavLink>
            );
          })}
        </nav>

        <div className="space-y-3 border-t p-3">
          {settings && !settings.auth_required ? (
            <div className="rounded-lg bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-400">
              Dev-режим: аутентификация выключена
            </div>
          ) : null}

          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <p className="truncate text-sm font-medium">
                {user?.display_name ?? "Гость"}
              </p>
              <p className="truncate text-xs text-muted-foreground">
                {user ? user.roles.join(", ") : settings?.environment ?? "—"}
              </p>
            </div>
            <div className="flex items-center gap-1">
              <Button
                variant="ghost"
                size="icon"
                onClick={toggleTheme}
                aria-label="Сменить тему"
                title="Сменить тему"
              >
                {theme === "dark" ? (
                  <Sun className="h-4 w-4" />
                ) : (
                  <Moon className="h-4 w-4" />
                )}
              </Button>
              {user ? (
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={logout}
                  aria-label="Выйти"
                  title="Выйти"
                >
                  <LogOut className="h-4 w-4" />
                </Button>
              ) : null}
            </div>
          </div>
        </div>
      </aside>

      <div className="lg:pl-64">
        <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b bg-background/80 px-4 backdrop-blur">
          <Button
            variant="ghost"
            size="icon"
            className="lg:hidden"
            onClick={onOpenMobile}
            aria-label="Открыть меню"
          >
            <span className="space-y-1">
              <span className="block h-0.5 w-5 bg-current" />
              <span className="block h-0.5 w-5 bg-current" />
              <span className="block h-0.5 w-5 bg-current" />
            </span>
          </Button>
          <div className="min-w-0">
            <p className="truncate text-sm font-medium">{current.label}</p>
            <p className="truncate text-xs text-muted-foreground">
              MANU AI · цифровой редактор
            </p>
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl animate-fade-in p-4 sm:p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
