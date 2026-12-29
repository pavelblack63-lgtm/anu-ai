import { useMutation, useQuery } from "@tanstack/react-query";
import { Eye, EyeOff } from "lucide-react";
import { useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";

import { Brand } from "@/components/layout/Brand";
import { Input, Label } from "@/components/ui/input";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/stores/auth";
import type { PublicSettings, TokenResponse, User } from "@/types";

export function LoginPage() {
  const navigate = useNavigate();
  const token = useAuthStore((state) => state.token);
  const setSession = useAuthStore((state) => state.setSession);
  const [visible, setVisible] = useState(false);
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
    <main className="studio-login">
      <section>
        <Brand />
        <h1>Вход в редакцию</h1>
        <p>Управление каналом и публикациями MANU</p>
        <form
          className="studio-login-form"
          onSubmit={(event) => {
            event.preventDefault();
            setError(null);
            login.mutate();
          }}
        >
          <div className="grid gap-2">
            <Label htmlFor="email">Электронная почта</Label>
            <Input
              id="email"
              type="email"
              autoComplete="username"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              required
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="password">Пароль</Label>
            <div className="studio-password">
              <Input
                id="password"
                type={visible ? "text" : "password"}
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                required
              />
              <button
                type="button"
                className="studio-icon"
                aria-label={visible ? "Скрыть пароль" : "Показать пароль"}
                onClick={() => setVisible(!visible)}
              >
                {visible ? <EyeOff size={19} /> : <Eye size={19} />}
              </button>
            </div>
          </div>

          {error ? (
            <p className="rounded-md border border-destructive/30 bg-destructive/5 p-2 text-sm text-destructive">
              {error}
            </p>
          ) : null}

          <button type="submit" className="w-full" disabled={login.isPending || !email || !password}>
            {login.isPending ? "Вход…" : "Войти"}
          </button>
        </form>

        {settings.data && !settings.data.auth_required ? (
          <p className="mt-4 rounded-md bg-amber-500/10 p-2 text-xs text-amber-700 dark:text-amber-400">
            Dev-режим: AUTH_REQUIRED=false. Можно работать без входа, но для проверки OWNER-функций войдите.
          </p>
        ) : null}
      </section>
      <div className="login-portrait" aria-hidden="true" />
    </main>
  );
}
