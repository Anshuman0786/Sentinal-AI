import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, setUnauthorizedHandler } from "../api/http";
import type { MembershipInfo, SessionInfo, User } from "../types";

interface RegisterInput {
  email: string;
  password: string;
  full_name: string;
  organization_name?: string;
  invitation_token?: string;
}

interface AuthContextValue {
  /** `undefined` while the session is being restored, `null` when signed out. */
  user: User | null | undefined;
  memberships: MembershipInfo[];
  login: (email: string, password: string) => Promise<void>;
  register: (input: RegisterInput) => Promise<void>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [memberships, setMemberships] = useState<MembershipInfo[]>([]);

  const apply = useCallback((session: SessionInfo | null) => {
    setUser(session?.user ?? null);
    setMemberships(session?.memberships ?? []);
  }, []);

  const refresh = useCallback(async () => {
    try {
      apply(await api.get<SessionInfo>("/auth/me"));
    } catch {
      apply(null);
    }
  }, [apply]);

  useEffect(() => {
    void refresh();
    setUnauthorizedHandler(() => apply(null));
    return () => setUnauthorizedHandler(null);
  }, [refresh, apply]);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      memberships,
      refresh,
      login: async (email, password) => apply(await api.post<SessionInfo>("/auth/login", { email, password })),
      register: async (input) => apply(await api.post<SessionInfo>("/auth/register", input)),
      logout: async () => {
        try {
          await api.post("/auth/logout");
        } finally {
          apply(null);
        }
      },
    }),
    [user, memberships, refresh, apply]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
