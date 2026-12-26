"use client";

import type { ReactNode } from "react";
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import {
  type AuthTokenResponse,
  apiFetch,
  authSession,
} from "@/lib/api-client";

export interface OtpRequestResult {
  message: string;
}

export interface AuthStateSnapshot {
  authenticated: boolean;
  userId: string | null;
  roles: string[];
  expiresAtMs: number | null;
  generation: number;
}

export interface AuthContextValue extends AuthStateSnapshot {
  restoring: boolean;
  requestOtp: (phoneE164: string, idempotencyKey: string) => Promise<OtpRequestResult>;
  verifyOtp: (payload: {
    phone_e164: string;
    otp_code: string;
    dpdp_consent_version: string;
    preferred_language: string;
  }) => Promise<AuthTokenResponse>;
  registerWithPassword: (payload: {
    email: string;
    password: string;
    full_name: string;
    onboarding_role: "farmer" | "landowner" | "business";
    dpdp_consent_version: string;
    preferred_language: string;
  }) => Promise<AuthTokenResponse>;
  loginWithPassword: (identifier: string, password: string) => Promise<AuthTokenResponse>;
  logout: () => Promise<void>;
  refreshSession: () => Promise<AuthTokenResponse | null>;
  tryRestore: (options?: { protectedRoute?: boolean }) => Promise<boolean>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [snapshot, setSnapshot] = useState<AuthStateSnapshot>(() =>
    authSession.getSessionSnapshot(),
  );
  const [restoring, setRestoring] = useState(false);

  useEffect(() => {
    setSnapshot(authSession.getSessionSnapshot());
    return authSession.subscribe(() => {
      setSnapshot(authSession.getSessionSnapshot());
    });
  }, []);

  const requestOtp = useCallback(
    async (phoneE164: string, idempotencyKey: string): Promise<OtpRequestResult> => {
      return apiFetch<OtpRequestResult>("/api/v1/auth/otp/request", {
        method: "POST",
        skipAuth: true,
        headers: {
          "Idempotency-Key": idempotencyKey,
        },
        body: JSON.stringify({ phone_e164: phoneE164 }),
      });
    },
    [],
  );

  const verifyOtp = useCallback(
    async (payload: {
      phone_e164: string;
      otp_code: string;
      dpdp_consent_version: string;
      preferred_language: string;
    }): Promise<AuthTokenResponse> => {
      const bundle = await apiFetch<AuthTokenResponse>("/api/v1/auth/otp/verify", {
        method: "POST",
        skipAuth: true,
        body: JSON.stringify(payload),
      });
      authSession.setSession(bundle);
      return bundle;
    },
    [],
  );

  const registerWithPassword = useCallback(
    async (payload: {
      email: string;
      password: string;
      full_name: string;
      onboarding_role: "farmer" | "landowner" | "business";
      dpdp_consent_version: string;
      preferred_language: string;
    }): Promise<AuthTokenResponse> => {
      const bundle = await apiFetch<AuthTokenResponse>("/api/v1/auth/register", {
        method: "POST",
        skipAuth: true,
        body: JSON.stringify(payload),
      });
      authSession.setSession(bundle);
      return bundle;
    },
    [],
  );

  const loginWithPassword = useCallback(
    async (identifier: string, password: string): Promise<AuthTokenResponse> => {
      const bundle = await apiFetch<AuthTokenResponse>("/api/v1/auth/login", {
        method: "POST",
        skipAuth: true,
        body: JSON.stringify({ identifier, password }),
      });
      authSession.setSession(bundle);
      return bundle;
    },
    [],
  );

  const logout = useCallback(async (): Promise<void> => {
    try {
      await apiFetch<undefined>("/api/v1/auth/logout", {
        method: "POST",
        skipAuth: true,
      });
    } finally {
      authSession.clearSession("LOGOUT");
    }
  }, []);

  const refreshSession = useCallback(async (): Promise<AuthTokenResponse | null> => {
    return authSession.ensureFreshAccessToken();
  }, []);

  const tryRestore = useCallback(
    async (options: { protectedRoute?: boolean } = {}): Promise<boolean> => {
      setRestoring(true);
      try {
        return await authSession.trySilentRestore(options);
      } finally {
        setRestoring(false);
      }
    },
    [],
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      ...snapshot,
      restoring,
      requestOtp,
      verifyOtp,
      registerWithPassword,
      loginWithPassword,
      logout,
      refreshSession,
      tryRestore,
    }),
    [
      snapshot,
      restoring,
      requestOtp,
      verifyOtp,
      registerWithPassword,
      loginWithPassword,
      logout,
      refreshSession,
      tryRestore,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider.");
  }
  return ctx;
}

export function useOptionalAuth(): AuthContextValue | null {
  return useContext(AuthContext);
}
