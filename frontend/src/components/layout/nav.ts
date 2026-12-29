import {
  BookOpen,
  Bot,
  CalendarDays,
  ChartNoAxesCombined,
  ChartPie,
  ClipboardList,
  Cpu,
  FileText,
  Gift,
  History,
  Image,
  LayoutDashboard,
  Library,
  Lightbulb,
  ScrollText,
  Settings,
  Sparkles,
  type LucideIcon,
} from "lucide-react";

interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  ownerOnly?: boolean;
}

export const NAV_GROUPS: { title: string; links: NavItem[] }[] = [
  {
    title: "Канал",
    links: [
      { to: "/", label: "Обзор", icon: LayoutDashboard },
      { to: "/history", label: "История канала", icon: History },
      { to: "/analysis", label: "Анализ канала", icon: ChartPie },
      { to: "/analytics", label: "Аналитика", icon: ChartNoAxesCombined },
    ],
  },
  {
    title: "Редакция",
    links: [
      { to: "/posts", label: "Публикации", icon: FileText },
      { to: "/calendar", label: "Календарь", icon: CalendarDays },
      { to: "/content-plan", label: "Контент-план", icon: ClipboardList },
      { to: "/ideas", label: "Идеи", icon: Lightbulb },
      { to: "/giveaways", label: "Розыгрыши", icon: Gift, ownerOnly: true },
      { to: "/media", label: "Медиатека", icon: Image },
    ],
  },
  {
    title: "Инструменты",
    links: [
      { to: "/assistant", label: "AI-ассистент", icon: Sparkles },
      { to: "/research", label: "Исследования", icon: BookOpen },
      { to: "/knowledge", label: "База знаний", icon: Library },
      { to: "/agents", label: "AI-агенты", icon: Bot },
      { to: "/models", label: "Модели", icon: Cpu },
    ],
  },
  {
    title: "Система",
    links: [
      { to: "/audit", label: "Журнал действий", icon: ScrollText },
      { to: "/settings", label: "Настройки", icon: Settings },
    ],
  },
];

export function navigationFor(owner: boolean) {
  return NAV_GROUPS.map(({ title, links }) => ({
    title,
    links: links.filter((item) => owner || !item.ownerOnly),
  }));
}
