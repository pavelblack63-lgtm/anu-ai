import { useQuery } from "@tanstack/react-query";

import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/shared";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { apiRequest } from "@/lib/api";
import { formatDate, shortId } from "@/lib/utils";
import type { AuditLog } from "@/types";

export function AuditPage() {
  const audit = useQuery({
    queryKey: ["audit"],
    queryFn: () => apiRequest<AuditLog[]>("/audit", { params: { limit: 100 } }),
    retry: false,
  });

  return (
    <div className="space-y-6">
      <PageHeader
        title="Журнал действий"
        description="Аудит входов и изменений. Доступен только роли OWNER."
      />

      {audit.isLoading ? <LoadingState /> : null}
      {audit.isError ? (
        <ErrorState
          title="Журнал недоступен"
          message={(audit.error as Error).message}
          onRetry={() => audit.refetch()}
        />
      ) : null}

      {!audit.isLoading && !audit.isError && (audit.data ?? []).length === 0 ? (
        <EmptyState
          title="Записей нет"
          description="События появятся после входов и изменений."
        />
      ) : null}

      {(audit.data ?? []).length > 0 ? (
        <Card>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Время</TableHead>
                  <TableHead>Действие</TableHead>
                  <TableHead>Пользователь</TableHead>
                  <TableHead>Объект</TableHead>
                  <TableHead>IP</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(audit.data ?? []).map((entry) => (
                  <TableRow key={entry.id}>
                    <TableCell className="whitespace-nowrap text-xs text-muted-foreground">
                      {formatDate(entry.created_at)}
                    </TableCell>
                    <TableCell>
                      <Badge variant="secondary">{entry.action}</Badge>
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      {shortId(entry.user_id)}
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">
                      {entry.entity ? `${entry.entity}:${shortId(entry.entity_id)}` : "—"}
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">
                      {entry.ip ?? "—"}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
