import {
  BarChart3,
  BookOpen,
  Bot,
  Cpu,
  Library,
  Lightbulb,
  CalendarDays,
  ClipboardList,
  FileText,
  Gift,
  Image,
  LayoutDashboard,
  MessagesSquare,
  ScrollText,
  Settings,
  Sparkles,
  TrendingUp,
  type LucideIcon,
} from "lucide-react";

export interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  end?: boolean;
}

export const NAV_ITEMS: NavItem[] = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard, end: true },
  { to: "/history", label: "История канала", icon: MessagesSquare },
  { to: "/analysis", label: "Анализ канала", icon: BarChart3 },
  { to: "/analytics", label: "Аналитика", icon: TrendingUp },
  { to: "/posts", label: "Публикации", icon: FileText },
  { to: "/calendar", label: "Календарь", icon: CalendarDays },
  { to: "/content-plan", label: "Контент-план", icon: ClipboardList },
  { to: "/research", label: "Research", icon: BookOpen },
  { to: "/knowledge", label: "База знаний", icon: Library },
  { to: "/ideas", label: "Идеи", icon: Lightbulb },
  { to: "/giveaways", label: "Розыгрыши", icon: Gift },
  { to: "/assistant", label: "AI Assistant", icon: Sparkles },
  { to: "/agents", label: "AI Agents", icon: Bot },
  { to: "/models", label: "Модели", icon: Cpu },
  { to: "/media", label: "Медиатека", icon: Image },
  { to: "/audit", label: "Журнал действий", icon: ScrollText },
  { to: "/settings", label: "Настройки", icon: Settings },
];
