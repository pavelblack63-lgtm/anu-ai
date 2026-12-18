import { beforeEach, describe, expect, it } from "vitest";

import type { User } from "@/types";

import { useAuthStore } from "./auth";

const owner: User = {
  id: "00000000-0000-0000-0000-000000000001",
  email: "owner@example.com",
  display_name: "OWNER",
  is_active: true,
  telegram_user_id: null,
  roles: ["OWNER"],
  created_at: "2026-01-01T00:00:00Z",
};

describe("auth store", () => {
  beforeEach(() => {
    localStorage.clear();
    useAuthStore.setState({ token: null, user: null });
  });

  it("setSession persists the token and stores the user", () => {
    useAuthStore.getState().setSession("jwt-1", owner);

    expect(useAuthStore.getState().token).toBe("jwt-1");
    expect(useAuthStore.getState().user?.email).toBe("owner@example.com");
    expect(localStorage.getItem("manu_token")).toBe("jwt-1");
  });

  it("logout clears the token in store and localStorage", () => {
    useAuthStore.getState().setSession("jwt-1", owner);

    useAuthStore.getState().logout();

    expect(useAuthStore.getState().token).toBeNull();
    expect(useAuthStore.getState().user).toBeNull();
    expect(localStorage.getItem("manu_token")).toBeNull();
  });

  it("setUser updates the profile without touching the token", () => {
    useAuthStore.getState().setSession("jwt-1", owner);
    const viewer = { ...owner, email: "viewer@example.com", roles: ["VIEWER"] };

    useAuthStore.getState().setUser(viewer);

    expect(useAuthStore.getState().token).toBe("jwt-1");
    expect(useAuthStore.getState().user?.roles).toEqual(["VIEWER"]);
  });
});
