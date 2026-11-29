import { useMutation } from "@tanstack/react-query";
import { Bot, Send, Sparkles, Trash2, User as UserIcon } from "lucide-react";
import { useState } from "react";

import { PageHeader } from "@/components/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Label, Select, Textarea } from "@/components/ui/input";
import { apiRequest } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { AgentTaskResult } from "@/types";

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  meta?: { source: string; role: string };
}

const TASKS: Array<{ value: string; label: string; hint: string }> = [
  { value: "text_generation", label: "Генерация текста", hint: "Post Writer" },
  { value: "summarize", label: "Резюме", hint: "Channel Analyst" },
  { value: "classification", label: "Классификация", hint: "Channel Analyst" },
  { value: "idea_generation", label: "Идеи контента", hint: "Content Strategist" },
  { value: "research", label: "Исследование", hint: "требует Hermes" },
  { value: "fact_check", label: "Проверка фактов", hint: "Fact Checker" },
  { value: "quality_review", label: "Редакторская проверка", hint: "Quality Editor" },
];

export function AssistantPage() {
  const [taskType, setTaskType] = useState("text_generation");
  const [prompt, setPrompt] = useState("");
  const [jsonOutput, setJsonOutput] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [error, setError] = useState<string | null>(null);

  const runTask = useMutation({
    mutationFn: () =>
      apiRequest<AgentTaskResult>("/agents/run", {
        method: "POST",
        body: {
          task_type: taskType,
          payload: { prompt },
          context: {},
          json_output: jsonOutput,
        },
      }),
    onSuccess: (data) => {
      setError(null);
      setMessages((current) => [
        ...current,
        {
          id: crypto.randomUUID(),
          role: "assistant",
          content: data.content,
          meta: { source: data.source, role: data.role },
        },
      ]);
      setPrompt("");
    },
    onError: (mutationError) => {
      setError((mutationError as Error).message);
    },
  });

  const submit = () => {
    const trimmed = prompt.trim();
    if (!trimmed || runTask.isPending) return;
    setError(null);
    setMessages((current) => [
      ...current,
      { id: crypto.randomUUID(), role: "user", content: trimmed },
    ]);
    runTask.mutate();
  };

  const selectedTask = TASKS.find((task) => task.value === taskType);

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI Assistant"
        description="Запросы уходят в MANU Orchestrator: сначала Hermes, затем — если задача разрешена — прямой LLM. Без ключей сервис честно ответит 503."
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setMessages([]);
              setError(null);
            }}
            disabled={messages.length === 0}
          >
            <Trash2 className="h-4 w-4" />
            Очистить
          </Button>
        }
      />

      <Card>
        <CardContent className="space-y-4 p-5">
          <div className="grid gap-3 md:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="task">Тип задачи</Label>
              <Select
                id="task"
                value={taskType}
                onChange={(event) => setTaskType(event.target.value)}
              >
                {TASKS.map((task) => (
                  <option key={task.value} value={task.value}>
                    {task.label} — {task.hint}
                  </option>
                ))}
              </Select>
            </div>
            <div className="flex items-end">
              <label className="flex items-center gap-2 text-sm text-muted-foreground">
                <input
                  type="checkbox"
                  className="h-4 w-4 rounded border-input"
                  checked={jsonOutput}
                  onChange={(event) => setJsonOutput(event.target.checked)}
                />
                Вернуть JSON (classification, fact_check)
              </label>
            </div>
          </div>

          <div className="space-y-1">
            <Label htmlFor="prompt">Запрос</Label>
            <Textarea
              id="prompt"
              rows={4}
              placeholder={
                selectedTask
                  ? `Например: ${selectedTask.label.toLowerCase()} для канала @manustylist…`
                  : "Опишите задачу…"
              }
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
                  event.preventDefault();
                  submit();
                }
              }}
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-muted-foreground">
              Ctrl/⌘ + Enter — отправить. Ответы не выдумываются: при отказе вы увидите причину.
            </p>
            <Button onClick={submit} disabled={!prompt.trim() || runTask.isPending}>
              {runTask.isPending ? (
                "Выполняется…"
              ) : (
                <>
                  <Send className="h-4 w-4" /> Отправить
                </>
              )}
            </Button>
          </div>

          {error ? (
            <div className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm">
              <p className="font-medium text-destructive">Задача не выполнена</p>
              <p className="mt-1 text-muted-foreground">{error}</p>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <div className="space-y-3">
        {messages.length === 0 ? (
          <div className="rounded-xl border border-dashed p-10 text-center">
            <Sparkles className="mx-auto h-6 w-6 text-muted-foreground" />
            <p className="mt-2 text-sm font-medium">Диалог пуст</p>
            <p className="text-sm text-muted-foreground">
              Выберите тип задачи и опишите запрос.
            </p>
          </div>
        ) : (
          messages.map((message) => (
            <div
              key={message.id}
              className={cn(
                "flex gap-3 rounded-xl border p-4",
                message.role === "assistant" ? "bg-card" : "bg-muted/30",
              )}
            >
              <div
                className={cn(
                  "grid h-8 w-8 shrink-0 place-items-center rounded-full",
                  message.role === "assistant"
                    ? "bg-primary/10 text-primary"
                    : "bg-secondary text-secondary-foreground",
                )}
              >
                {message.role === "assistant" ? (
                  <Bot className="h-4 w-4" />
                ) : (
                  <UserIcon className="h-4 w-4" />
                )}
              </div>
              <div className="min-w-0 flex-1 space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium">
                    {message.role === "assistant" ? "MANU AI" : "Вы"}
                  </span>
                  {message.meta ? (
                    <>
                      <Badge variant="outline">{message.meta.source}</Badge>
                      <Badge variant="secondary">{message.meta.role}</Badge>
                    </>
                  ) : null}
                </div>
                <p className="whitespace-pre-wrap text-sm">{message.content}</p>
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
