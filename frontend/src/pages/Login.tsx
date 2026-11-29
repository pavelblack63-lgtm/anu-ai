import { useMutation, useQuery } from "@tanstack/react-query";
import { LogIn } from "lucide-react";
import { useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/stores/auth";
import type { PublicSettings, TokenResponse, User } from "@/types";

export function LoginPage() {
  const navigate = useNavigate();
  const token = useAuthStore((state) => state.token);
  const setSession = useAuthStore((state) => state.setSession);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);

  const settings = useQuery({
    queryKey: ["public-settings"],
    queryFn: () => apiRequest<PublicSettings>("/settings/public"),
    staleTime: 60_000,
  });

  const login = useMutation({
    mutationFn: async () => {
      const response = await apiRequest<TokenResponse>("/auth/login", {
        method: "POST",
        body: { email, password },
      });
      const user = await apiRequest<User>("/auth/me", {
        token: response.access_token,
      });
      return { token: response.access_token, user };
    },
    onSuccess: ({ token: accessToken, user }) => {
      setSession(accessToken, user);
      navigate("/", { replace: true });
    },
    onError: (mutationError) => setError((mutationError as Error).message),
  });

  if (token) return <Navigate to="/" replace />;

  return (
    <div className="grid min-h-screen place-items-center bg-muted/30 p-4">
      <div className="w-full max-w-md space-y-4">
        <div className="flex items-center gap-3">
          <span className="grid h-10 w-10 place-items-center rounded-xl bg-primary text-base font-bold text-primary-foreground">
            M
          </span>
          <div>
            <p className="text-lg font-semibold tracking-tight">MANU AI</p>
            <p className="text-sm text-muted-foreground">
              Цифровой редактор канала
            </p>
          </div>
        </div>

        <Card>
          <CardHeader>
            <CardTitle>Вход</CardTitle>
            <CardDescription>
              Доступ только для пользователей платформы.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form
              className="space-y-4"
              onSubmit={(event) => {
                event.preventDefault();
                setError(null);
                login.mutate();
              }}
            >
              <div className="space-y-1">
                <Label htmlFor="email">Email</Label>
                <Input
                  id="email"
                  type="email"
                  autoComplete="username"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  required
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="password">Пароль</Label>
                <Input
                  id="password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  required
                />
              </div>

              {error ? (
                <p className="rounded-md border border-destructive/30 bg-destructive/5 p-2 text-sm text-destructive">
                  {error}
                </p>
              ) : null}

              <Button
                type="submit"
                className="w-full"
                disabled={login.isPending || !email || !password}
              >
                <LogIn className="h-4 w-4" />
                {login.isPending ? "Вход…" : "Войти"}
              </Button>
            </form>

            {settings.data && !settings.data.auth_required ? (
              <p className="mt-4 rounded-md bg-amber-500/10 p-2 text-xs text-amber-700 dark:text-amber-400">
                Dev-режим: AUTH_REQUIRED=false. Можно работать без входа, но для
                проверки OWNER-функций войдите.
              </p>
            ) : null}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
