import { useMutation, useQuery } from "@tanstack/react-query";
import { Bot, Play } from "lucide-react";
import { useState } from "react";

import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Textarea } from "@/components/ui/input";
import { apiRequest } from "@/lib/api";
import type { AgentRoleInfo } from "@/types";

const TASK_TYPES = [
  "text_generation",
  "classification",
  "summarize",
  "idea_generation",
  "research",
  "b2b_analysis",
  "b2c_advice",
  "fact_check",
  "visual_concept",
  "quality_review",
  "brand_voice",
  "orchestrate",
] as const;

interface AgentTaskResult {
  source: string;
  task_type: string;
  role: string;
  content: string;
  data?: Record<string, unknown> | null;
  usage?: Record<string, unknown> | null;
}

export function AgentsPage() {
  const [taskType, setTaskType] = useState<string>("summarize");
  const [payloadText, setPayloadText] = useState("{\n  \"prompt\": \"\"\n}");
  const [result, setResult] = useState<AgentTaskResult | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const roles = useQuery({
    queryKey: ["agent-roles"],
    queryFn: () => apiRequest<AgentRoleInfo[]>("/agents/roles"),
  });

  const run = useMutation({
    mutationFn: () => {
      let payload: Record<string, unknown>;
      try {
        payload = JSON.parse(payloadText) as Record<string, unknown>;
      } catch {
        throw new Error("payload должен быть валидным JSON-объектом");
      }
      return apiRequest<AgentTaskResult>("/agents/run", {
        method: "POST",
        body: { task_type: taskType, payload, json_output: false },
      });
    },
    onSuccess: (data) => {
      setResult(data);
      setNotice(null);
    },
    onError: (error: Error) => {
      setResult(null);
      setNotice(`Ошибка: ${error.message}`);
    },
  });

  const roleList = roles.data ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI Agents"
        description="11 специализированных ролей и запуск задачи через Orchestrator (Hermes → fallback LLM)."
      />

      {notice ? (
        <p className="rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-2 text-sm text-destructive">
          {notice}
        </p>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Bot className="h-4 w-4" /> Запуск AI-задачи
          </CardTitle>
          <CardDescription>
            Задачи research / b2b_analysis / fact_check и другие требуют Hermes; text_generation,
            classification, summarize работают и через прямой LLM.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="grid gap-3 md:grid-cols-[260px_1fr]">
            <label className="space-y-1 text-sm">
              <span className="text-muted-foreground">Тип задачи</span>
              <select
                className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                value={taskType}
                onChange={(event) => setTaskType(event.target.value)}
              >
                {TASK_TYPES.map((type) => (
                  <option key={type} value={type}>
                    {type}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1 text-sm">
              <span className="text-muted-foreground">payload (JSON)</span>
              <Textarea
                value={payloadText}
                onChange={(event) => setPayloadText(event.target.value)}
                className="min-h-[90px] font-mono text-xs"
              />
            </label>
          </div>
          <Button onClick={() => run.mutate()} disabled={run.isPending}>
            <Play className="h-4 w-4" /> {run.isPending ? "Выполняется…" : "Выполнить"}
          </Button>

          {result ? (
            <div className="rounded-lg border p-3 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="secondary">{result.task_type}</Badge>
                <Badge variant="outline">роль: {result.role}</Badge>
                <Badge variant={result.source === "hermes" ? "success" : "warning"}>
                  источник: {result.source}
                </Badge>
              </div>
              <pre className="mt-2 whitespace-pre-wrap break-words font-sans">{result.content}</pre>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Роли</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-2 md:grid-cols-2">
          {roles.isLoading ? (
            <LoadingState />
          ) : roles.isError ? (
            <ErrorState message={(roles.error as Error).message} onRetry={() => roles.refetch()} />
          ) : roleList.length === 0 ? (
            <EmptyState title="Роли не загрузились" />
          ) : (
            roleList.map((role) => (
              <div key={role.code} className="flex items-center gap-2 rounded-lg border p-3 text-sm">
                <span className="font-medium">{role.title}</span>
                <code className="text-xs text-muted-foreground">{role.code}</code>
                <Badge
                  className="ml-auto"
                  variant={role.allowed_without_hermes ? "success" : "outline"}
                >
                  {role.allowed_without_hermes ? "без Hermes" : "нужен Hermes"}
                </Badge>
              </div>
            ))
          )}
        </CardContent>
      </Card>
    </div>
  );
}
