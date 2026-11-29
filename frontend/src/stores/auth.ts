import { create } from "zustand";

import { setToken as persistToken } from "@/lib/api";
import type { User } from "@/types";

interface AuthState {
  token: string | null;
  user: User | null;
  setSession: (token: string, user: User) => void;
  setUser: (user: User | null) => void;
  logout: () => void;
}

export const useAuthStore = create<AuthState>((set) => ({
  token: localStorage.getItem("manu_token"),
  user: null,
  setSession: (token, user) => {
    persistToken(token);
    set({ token, user });
  },
  setUser: (user) => set({ user }),
  logout: () => {
    persistToken(null);
    set({ token: null, user: null });
  },
}));
