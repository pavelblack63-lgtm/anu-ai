import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { LoadingState } from "@/components/shared";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import { apiRequest } from "@/lib/api";
import { diffLines } from "@/lib/diff";
import { formatDate } from "@/lib/utils";
import type { PostVersion } from "@/types";

export function VersionDiff({
  postId,
  onClose,
}: {
  postId: string;
  onClose: () => void;
}) {
  const versions = useQuery({
    queryKey: ["post-versions", postId],
    queryFn: () => apiRequest<PostVersion[]>(`/posts/${postId}/versions`),
  });

  const [leftNumber, setLeftNumber] = useState<number | null>(null);
  const [rightNumber, setRightNumber] = useState<number | null>(null);

  useEffect(() => {
    const list = versions.data;
    if (!list || list.length === 0) return;
    if (rightNumber === null) {
      setRightNumber(list[list.length - 1].version_number);
    }
    if (leftNumber === null) {
      setLeftNumber(
        list.length > 1 ? list[list.length - 2].version_number : list[0].version_number,
      );
    }
  }, [versions.data, leftNumber, rightNumber]);

  const left = versions.data?.find((v) => v.version_number === leftNumber);
  const right = versions.data?.find((v) => v.version_number === rightNumber);
  const diff = useMemo(
    () => (left && right ? diffLines(left.content, right.content) : []),
    [left, right],
  );

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between">
        <div>
          <CardTitle>Сравнение версий</CardTitle>
          <CardDescription>
            {left && right
              ? `v${left.version_number} → v${right.version_number}`
              : "Выберите версии"}
          </CardDescription>
        </div>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Закрыть">
          <X className="h-4 w-4" />
        </Button>
      </CardHeader>
      <CardContent className="space-y-3">
        {versions.isLoading ? <LoadingState /> : null}
        {versions.isError ? (
          <p className="text-sm text-destructive">
            {(versions.error as Error).message}
          </p>
        ) : null}
        {versions.data && versions.data.length > 0 ? (
          <>
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <span className="text-muted-foreground">Слева:</span>
              <Select
                className="h-8 w-auto min-w-32"
                value={String(leftNumber ?? "")}
                onChange={(event) => setLeftNumber(Number(event.target.value))}
              >
                {versions.data.map((version) => (
                  <option key={version.id} value={version.version_number}>
                    v{version.version_number} · {formatDate(version.created_at)}
                  </option>
                ))}
              </Select>
              <span className="text-muted-foreground">Справа:</span>
              <Select
                className="h-8 w-auto min-w-32"
                value={String(rightNumber ?? "")}
                onChange={(event) => setRightNumber(Number(event.target.value))}
              >
                {versions.data.map((version) => (
                  <option key={version.id} value={version.version_number}>
                    v{version.version_number} · {formatDate(version.created_at)}
                  </option>
                ))}
              </Select>
            </div>

            {left && right ? (
              <>
                <div className="flex flex-wrap gap-4 text-xs text-muted-foreground">
                  <span>
                    v{left.version_number}: hash {left.content_hash.slice(0, 8)}
                  </span>
                  <span>
                    v{right.version_number}: hash {right.content_hash.slice(0, 8)}
                  </span>
                </div>
                <div className="max-h-80 overflow-auto rounded-md border bg-muted/20 p-2 font-mono text-xs">
                  {diff.map((line, index) => (
                    <div
                      key={`${index}-${line.type}`}
                      className={
                        line.type === "add"
                          ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400"
                          : line.type === "remove"
                            ? "bg-destructive/10 text-destructive"
                            : "text-muted-foreground"
                      }
                    >
                      <span className="mr-2 select-none">
                        {line.type === "add" ? "+" : line.type === "remove" ? "−" : " "}
                      </span>
                      {line.text || " "}
                    </div>
                  ))}
                </div>
              </>
            ) : null}
          </>
        ) : null}
      </CardContent>
    </Card>
  );
}
