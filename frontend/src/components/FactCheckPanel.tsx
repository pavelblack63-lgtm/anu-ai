import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Label, Textarea } from "@/components/ui/input";
import { apiRequest } from "@/lib/api";
import type { Post, PostVersion } from "@/types";

export function factCheckLabel(version: PostVersion | null): string {
  if (version?.fact_check_status === "passed") return "Проверка фактов: пройдена";
  if (version?.fact_check_status === "blocked") return "Проверка фактов: заблокировано";
  return "Проверка фактов: не проведена";
}

export function factCheckAllowsApproval(post: Post): boolean {
  if (post.current_version?.fact_check_status === "blocked") return false;
  return post.fact_check_required === false || post.current_version?.fact_check_status === "passed";
}

export function FactCheckPanel({ post, version, onSaved, onClose }: {
  post: Post;
  version: PostVersion;
  onSaved: () => void;
  onClose: () => void;
}) {
  const [current, setCurrent] = useState(version);
  const [notes, setNotes] = useState(version.fact_check_report?.notes ?? "");
  const [sources, setSources] = useState(version.fact_check_report?.source_urls?.join("\n") ?? "");
  const [noFacts, setNoFacts] = useState(version.fact_check_report?.no_factual_claims ?? false);
  const [message, setMessage] = useState("");
  const record = useMutation({
    mutationFn: (status: "passed" | "blocked") => apiRequest<PostVersion>(
      `/posts/${post.id}/fact-check`, {
        method: "POST",
        body: {
          expected_version_id: version.id,
          status, notes,
          no_factual_claims: noFacts,
          source_urls: sources.split("\n").map((line) => line.trim()).filter(Boolean),
        },
      },
    ),
    onSuccess: (saved) => {
      setCurrent(saved);
      setMessage("Результат сохранён для этой версии.");
      onSaved();
    },
    onError: (error) => setMessage((error as Error).message),
  });
  const advice = useMutation({
    mutationFn: () => apiRequest<PostVersion>(`/posts/${post.id}/fact-check/advice`, {
      method: "POST", body: { expected_version_id: version.id },
    }),
    onSuccess: (saved) => {
      setCurrent(saved);
      setMessage("AI подготовил рекомендации. Нужна ручная сверка.");
      onSaved();
    },
    onError: (error) => setMessage((error as Error).message),
  });
  const busy = advice.isPending || record.isPending;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Проверка фактов · v{version.version_number}</CardTitle>
        <p className="text-sm text-muted-foreground">{factCheckLabel(current)}.
          {" "}Подтверждайте только факты, которые действительно проверили.</p>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="font-medium">{version.title}</p>
        <pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded border p-3 text-sm font-sans">
          {version.content}
        </pre>
        <Button variant="outline" disabled={busy} onClick={() => advice.mutate()}>
          {advice.isPending ? "AI проверяет…" : "Запросить рекомендации AI"}
        </Button>
        {current.fact_check_advice && (
          <section aria-label="Рекомендации AI" className="space-y-2 rounded border p-3">
            <p className="font-medium">AI-подсказка (не подтверждение достоверности)</p>
            <p>{current.fact_check_advice.verdict}</p>
            {current.fact_check_advice.findings.map((item, index) => (
              <div key={index} className="border-t pt-2 text-sm">
                <p>{item.status}: {item.claim}</p>
                {item.source && <p>Предложенный источник: {item.source}</p>}
                {item.reason && <p>{item.reason}</p>}
                {item.recommendation && <p>{item.recommendation}</p>}
              </div>
            ))}
          </section>
        )}
        <div>
          <Label htmlFor="fact-notes">Результат ручной сверки / причина блокировки</Label>
          <Textarea id="fact-notes" value={notes} onChange={(e) => setNotes(e.target.value)}
            maxLength={4000} placeholder="Какие факты сверены и что подтверждают источники?" />
        </div>
        <div>
          <Label htmlFor="fact-sources">Проверенные URL (по одному на строку)</Label>
          <Textarea id="fact-sources" value={sources} onChange={(e) => setSources(e.target.value)} />
          <p className="text-xs text-muted-foreground">
            Можно использовать вручную проверенные факты, прикреплённые в разделе «Исследования».
          </p>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={noFacts} onChange={(e) => setNoFacts(e.target.checked)} />
          Не содержит проверяемых фактических утверждений
        </label>
        {message && <p role="status" className="text-sm">{message}</p>}
        <div className="flex flex-wrap gap-2">
          <Button disabled={busy || !notes.trim()} onClick={() => record.mutate("passed")}>
            Подтвердить ручную проверку
          </Button>
          <Button disabled={busy || !notes.trim()} variant="outline"
            onClick={() => record.mutate("blocked")}>Заблокировать версию</Button>
          <Button variant="ghost" onClick={onClose}>Закрыть</Button>
        </div>
      </CardContent>
    </Card>
  );
}
