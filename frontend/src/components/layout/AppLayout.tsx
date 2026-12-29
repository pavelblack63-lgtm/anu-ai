import { useQuery } from "@tanstack/react-query";
import { CalendarDays, ChevronDown, LogOut, Menu, Moon, Search, Settings, Sun, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";

import { Brand } from "@/components/layout/Brand";
import { navigationFor } from "@/components/layout/nav";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/stores/auth";
import { useThemeStore } from "@/stores/theme";
import type { PublicSettings } from "@/types";

interface AppLayoutProps {
  mobileOpen: boolean;
  onCloseMobile: () => void;
  onOpenMobile: () => void;
}

const roleNames: Record<string, string> = { OWNER: "Владелец", EDITOR: "Редактор", VIEWER: "Просмотр" };
const dateFormat = new Intl.DateTimeFormat("ru-RU", {
  weekday: "long",
  day: "numeric",
  month: "long",
  year: "numeric",
  timeZone: "Europe/Moscow",
});

function Today() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const interval = window.setInterval(() => setNow(new Date()), 60000);
    return () => window.clearInterval(interval);
  }, []);
  return (
    <div className="studio-today" title="По московскому времени">
      <CalendarDays size={18} />
      <time dateTime={now.toISOString()}>{dateFormat.format(now).replace(/ г\.$/, "")}</time>
    </div>
  );
}

function SectionSearch({ groups }: { groups: ReturnType<typeof navigationFor> }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const navigate = useNavigate();
  const results = groups
    .flatMap((group) => group.links)
    .filter(({ label }) => label.toLowerCase().includes(query.trim().toLowerCase()));

  function open() {
    setQuery("");
    dialog.current?.showModal();
    input.current?.focus();
  }

  useEffect(() => {
    function keydown(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.code === "KeyK" && !event.altKey) {
        event.preventDefault();
        if (document.querySelector("dialog[open]")) return;
        open();
      }
    }
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  }, []);

  return (
    <>
      <button className="studio-search" onClick={open} aria-label="Поиск по разделам">
        <Search size={18} />
        <span>Поиск по разделам</span>
        <kbd>{/Mac|iPhone|iPad/.test(navigator.platform) ? "⌘ K" : "Ctrl K"}</kbd>
      </button>
      <dialog
        ref={dialog}
        aria-label="Поиск по разделам"
        className="studio-finder"
        onClick={(e) => {
          if (e.target === e.currentTarget) dialog.current?.close();
        }}
      >
        <div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (results.length) {
                dialog.current?.close();
                navigate(results[0].to);
              }
            }}
          >
            <Search size={20} />
            <input
              ref={input}
              aria-label="Название раздела"
              placeholder="Название раздела"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            <button
              type="button"
              className="studio-icon"
              aria-label="Закрыть поиск"
              onClick={() => dialog.current?.close()}
            >
              <X size={20} />
            </button>
          </form>
          <div className="studio-results">
            {results.map(({ to, label, icon: Icon }) => (
              <Link to={to} key={to} onClick={() => dialog.current?.close()}>
                <Icon size={18} />
                {label}
              </Link>
            ))}
            {!results.length && <p role="status">Такого раздела нет</p>}
          </div>
        </div>
      </dialog>
    </>
  );
}

function Account() {
  const user = useAuthStore((state) => state.user);
  const logout = useAuthStore((state) => state.logout);
  const [open, setOpen] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const name = user?.display_name || user?.email || "Гость";
  const initials = name
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((s) => s[0])
    .join("")
    .toUpperCase();
  const role = user ? user.roles.map((r) => roleNames[r] ?? r).join(", ") : "Без входа";

  useEffect(() => {
    if (!open) return;
    function close(e: Event) {
      if (!panel.current?.contains(e.target as Node)) setOpen(false);
    }
    function escape(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setOpen(false);
        button.current?.focus();
      }
    }
    document.addEventListener("pointerdown", close);
    document.addEventListener("focusin", close);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("focusin", close);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  return (
    <div className="studio-account" ref={panel}>
      <button
        ref={button}
        className="studio-user"
        aria-label={"Профиль · " + name}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span className="studio-initials">{initials}</span>
        <span className="studio-identity">
          <strong>{name}</strong>
          <small>{role}</small>
        </span>
        <ChevronDown size={16} />
      </button>
      {open && (
        <div className="studio-account-panel">
          <div>
            <strong>{name}</strong>
            <small>{role}</small>
          </div>
          <Link to="/settings" onClick={() => setOpen(false)}>
            <Settings size={17} />
            Настройки
          </Link>
          {user ? (
            <button onClick={logout}>
              <LogOut size={17} />
              Выйти
            </button>
          ) : (
            <Link to="/login" onClick={() => setOpen(false)}>
              Войти
            </Link>
          )}
        </div>
      )}
    </div>
  );
}

export function AppLayout({ mobileOpen, onCloseMobile, onOpenMobile }: AppLayoutProps) {
  const { pathname } = useLocation();
  const user = useAuthStore((state) => state.user);
  const theme = useThemeStore((state) => state.theme);
  const toggleTheme = useThemeStore((state) => state.toggle);
  const groups = navigationFor(!!user?.roles.includes("OWNER"));
  const menu = useRef<HTMLDialogElement>(null);

  const { data: settings } = useQuery({
    queryKey: ["public-settings"],
    queryFn: () => apiRequest<PublicSettings>("/settings/public"),
    staleTime: 60_000,
  });

  useEffect(() => {
    if (!mobileOpen) return;
    const dialog = menu.current!;
    dialog.showModal();
    const wide = window.matchMedia("(min-width: 1024px)");
    const closeIfWide = () => {
      if (wide.matches) onCloseMobile();
    };
    wide.addEventListener("change", closeIfWide);
    return () => {
      wide.removeEventListener("change", closeIfWide);
      dialog.close();
    };
  }, [mobileOpen]);

  useEffect(() => {
    window.scrollTo(0, 0);
    if (menu.current?.open) onCloseMobile();
  }, [pathname]);

  const sidebar = (
    <>
      <div className="studio-logo">
        <Link to="/" onClick={onCloseMobile}>
          <Brand />
        </Link>
        <button className="studio-icon lg:hidden" onClick={onCloseMobile} aria-label="Закрыть меню">
          <X size={22} />
        </button>
      </div>
      <nav aria-label="Основное меню">
        {groups.map(({ title, links }) => (
          <div key={title} className="studio-group">
            <h2>{title}</h2>
            {links.map(({ to, label, icon: Icon }) => (
              <NavLink key={to} to={to} end={to === "/"} onClick={onCloseMobile}>
                <Icon size={19} />
                {label}
              </NavLink>
            ))}
          </div>
        ))}
      </nav>
      {settings && !settings.auth_required && <p className="studio-warning">Вход без пароля разрешён</p>}
    </>
  );

  return (
    <div className="studio">
      <aside className="studio-side">{sidebar}</aside>
      {mobileOpen && (
        <dialog
          className="studio-menu"
          ref={menu}
          aria-label="Навигация"
          onCancel={onCloseMobile}
          onClick={(e) => {
            if (e.target === e.currentTarget) onCloseMobile();
          }}
        >
          <div className="studio-side">{sidebar}</div>
        </dialog>
      )}
      <header className="studio-top">
        <button className="studio-icon lg:hidden" onClick={onOpenMobile} aria-label="Открыть меню">
          <Menu size={23} />
        </button>
        <Link to="/" className="studio-mobile-logo">
          <Brand />
        </Link>
        <Today />
        <div className="studio-tools">
          <SectionSearch groups={groups} />
          <button
            className="studio-icon"
            onClick={toggleTheme}
            title="Сменить тему"
            aria-label="Сменить тему"
          >
            {theme === "dark" ? <Sun size={21} /> : <Moon size={21} />}
          </button>
          <Account />
        </div>
      </header>
      <main className="studio-main">
        <Outlet />
      </main>
    </div>
  );
}
