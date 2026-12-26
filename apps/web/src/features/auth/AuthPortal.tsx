"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { sanitizeReturnTo } from "@/features/auth/redirect";
import { ApiProblemError, apiFetch, generateRequestId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { ALLOWED_LANGUAGE_OPTIONS } from "@/lib/i18n";

const INDIA_E164_REGEX = /^\+91[6-9][0-9]{9}$/;
const SIX_DIGIT_OTP_REGEX = /^[0-9]{6}$/;

type AuthMode = "otp" | "password" | "register";
type RegisterRole = "farmer" | "landowner" | "business";

export function AuthPortal({
  initialReturnTo = "/dashboard",
  initialMode = "otp",
}: {
  initialReturnTo?: string;
  initialMode?: AuthMode;
}) {
  const router = useRouter();
  const auth = useAuth();
  const safeReturnTo = sanitizeReturnTo(initialReturnTo);

  const [mode, setMode] = useState<AuthMode>(initialMode);
  const [phone, setPhone] = useState("+91");
  const [otpCode, setOtpCode] = useState("");
  const [dpdpConsent, setDpdpConsent] = useState(false);
  const [preferredLanguage, setPreferredLanguage] = useState("en");
  const [otpRequested, setOtpRequested] = useState(false);
  const [cooldownSeconds, setCooldownSeconds] = useState(0);
  const [idempotencyState, setIdempotencyState] = useState<{
    phone: string;
    key: string;
  } | null>(null);

  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");

  const [regName, setRegName] = useState("");
  const [regEmail, setRegEmail] = useState("");
  const [regPassword, setRegPassword] = useState("");
  const [regRole, setRegRole] = useState<RegisterRole>("farmer");
  const [regConsent, setRegConsent] = useState(false);
  const [otpNotice, setOtpNotice] = useState<string | null>(null);

  const [busy, setBusy] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    void auth.tryRestore({ protectedRoute: false });
    let active = true;
    apiFetch<{ otp_sms_available: boolean; otp_sms_notice: string }>(
      "/api/v1/auth/capabilities",
      { credentials: "omit", skipAuth: true },
    )
      .then((cap) => {
        if (active && !cap.otp_sms_available) {
          setOtpNotice(cap.otp_sms_notice);
        }
      })
      .catch(() => {
        // Silent when capability probe unavailable in unit mocks
      });
    return () => {
      active = false;
    };
    // Run hint-gated silent restore once on mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (cooldownSeconds <= 0) {
      return;
    }
    const timer = setTimeout(() => {
      setCooldownSeconds((prev) => Math.max(0, prev - 1));
    }, 1000);
    return () => clearTimeout(timer);
  }, [cooldownSeconds]);

  function getStableIdempotencyKey(normalizedPhone: string): string {
    if (idempotencyState && idempotencyState.phone === normalizedPhone) {
      return idempotencyState.key;
    }
    const next = generateRequestId();
    setIdempotencyState({ phone: normalizedPhone, key: next });
    return next;
  }

  async function handleOtpRequest(event: React.FormEvent) {
    event.preventDefault();
    setErrorMessage(null);
    setStatusMessage(null);

    const normalized = phone.trim();
    if (!INDIA_E164_REGEX.test(normalized)) {
      setErrorMessage("Enter a valid Indian mobile number in +91XXXXXXXXXX format.");
      return;
    }

    setBusy(true);
    try {
      const idempKey = getStableIdempotencyKey(normalized);
      const res = await auth.requestOtp(normalized, idempKey);
      setOtpRequested(true);
      setCooldownSeconds(60);
      setStatusMessage(res.message);
    } catch (err: unknown) {
      if (err instanceof ApiProblemError) {
        if (err.retryAfterSeconds !== null && err.retryAfterSeconds > 0) {
          setCooldownSeconds(err.retryAfterSeconds);
        }
        setErrorMessage(err.problem.detail);
      } else {
        setErrorMessage("Unable to initiate OTP request right now.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleOtpVerify(event: React.FormEvent) {
    event.preventDefault();
    setErrorMessage(null);
    setStatusMessage(null);

    const normalizedPhone = phone.trim();
    const normalizedOtp = otpCode.trim();
    if (!INDIA_E164_REGEX.test(normalizedPhone)) {
      setErrorMessage("Enter a valid Indian mobile number in +91XXXXXXXXXX format.");
      return;
    }
    if (!SIX_DIGIT_OTP_REGEX.test(normalizedOtp)) {
      setErrorMessage("Enter the 6-digit numeric OTP code.");
      return;
    }
    if (!dpdpConsent) {
      setErrorMessage("Explicit DPDP Act consent (v1.0) is required to sign in or register.");
      return;
    }

    setBusy(true);
    try {
      await auth.verifyOtp({
        phone_e164: normalizedPhone,
        otp_code: normalizedOtp,
        dpdp_consent_version: "v1.0",
        preferred_language: preferredLanguage,
      });
      setOtpCode("");
      router.push(safeReturnTo);
    } catch (err: unknown) {
      if (err instanceof ApiProblemError) {
        setErrorMessage(err.problem.detail);
      } else {
        setErrorMessage("OTP verification failed.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function handlePasswordLogin(event: React.FormEvent) {
    event.preventDefault();
    setErrorMessage(null);
    setStatusMessage(null);

    const trimmedIdentifier = identifier.trim();
    if (trimmedIdentifier.length < 3 || password.length === 0) {
      setErrorMessage("Enter your registered email or mobile number and password.");
      return;
    }

    setBusy(true);
    try {
      await auth.loginWithPassword(trimmedIdentifier, password);
      setPassword("");
      router.push(safeReturnTo);
    } catch (err: unknown) {
      if (err instanceof ApiProblemError) {
        setErrorMessage(err.problem.detail);
      } else {
        setErrorMessage("Sign-in failed.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleRegister(event: React.FormEvent) {
    event.preventDefault();
    setErrorMessage(null);
    setStatusMessage(null);

    if (regName.trim().length < 2) {
      setErrorMessage("Enter your full name.");
      return;
    }
    if (!regEmail.includes("@")) {
      setErrorMessage("Enter a valid email address.");
      return;
    }
    if (regPassword.length < 12 || regPassword.length > 128) {
      setErrorMessage("Password must be 12–128 characters with a letter and digit/symbol.");
      return;
    }
    if (!regConsent) {
      setErrorMessage("Explicit DPDP Act consent (v1.0) is required to create an account.");
      return;
    }

    setBusy(true);
    try {
      await auth.registerWithPassword({
        email: regEmail.trim(),
        password: regPassword,
        full_name: regName.trim(),
        onboarding_role: regRole,
        dpdp_consent_version: "v1.0",
        preferred_language: preferredLanguage,
      });
      setRegPassword("");
      router.push(safeReturnTo);
    } catch (err: unknown) {
      if (err instanceof ApiProblemError) {
        setErrorMessage(err.problem.detail);
      } else {
        setErrorMessage("Registration failed.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleLogout() {
    setErrorMessage(null);
    setBusy(true);
    try {
      await auth.logout();
      setStatusMessage("Signed out cleanly across tabs.");
    } finally {
      setBusy(false);
    }
  }

  if (auth.authenticated) {
    return (
      <div className="mx-auto max-w-xl px-4 py-12 sm:px-6">
        <div className="rounded-2xl border border-emerald-200 bg-white p-6 shadow-sm">
          <h1 className="text-xl font-bold text-slate-900">Active KISHAAN Session</h1>
          <p className="mt-2 text-sm text-slate-600">
            Signed in as user <code className="text-xs">{auth.userId}</code> with roles:{" "}
            <span className="font-semibold text-kishaan-green">
              {auth.roles.join(", ") || "farmer"}
            </span>
          </p>
          <div className="mt-6 flex flex-wrap gap-3">
            <button
              type="button"
              onClick={() => router.push(safeReturnTo)}
              className="rounded-lg bg-kishaan-green px-4 py-2 text-sm font-semibold text-white"
            >
              Continue to Workspace
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleLogout()}
              className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50"
            >
              Sign Out
            </button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-xl px-4 py-12 sm:px-6">
      <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8">
        <span className="inline-block rounded-full bg-emerald-50 px-3 py-1 text-xs font-semibold text-kishaan-green">
          /auth — Secure Authentication
        </span>
        <h1 className="mt-3 text-2xl font-bold text-slate-900">
          Sign In to KISHAAN
        </h1>
        <p className="mt-1 text-sm text-slate-600">
          Same-origin HttpOnly cookie sessions with DPDP Act 2023 consent governance.
        </p>

        <div className="mt-6 flex flex-wrap gap-2 border-b border-slate-200 pb-3" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "otp"}
            onClick={() => {
              setMode("otp");
              setErrorMessage(null);
            }}
            className={`rounded-md px-3 py-1.5 text-sm font-semibold ${
              mode === "otp"
                ? "bg-kishaan-green text-white"
                : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            Mobile OTP (+91)
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "password"}
            onClick={() => {
              setMode("password");
              setErrorMessage(null);
            }}
            className={`rounded-md px-3 py-1.5 text-sm font-semibold ${
              mode === "password"
                ? "bg-kishaan-industrial text-white"
                : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            Password Login
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "register"}
            onClick={() => {
              setMode("register");
              setErrorMessage(null);
            }}
            className={`rounded-md px-3 py-1.5 text-sm font-semibold ${
              mode === "register"
                ? "bg-slate-900 text-white"
                : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            Create Account
          </button>
        </div>

        {otpNotice && mode === "otp" && (
          <div
            role="note"
            className="mt-4 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900"
          >
            <p className="font-semibold">Honest SMS OTP Availability Notice</p>
            <p className="mt-1">{otpNotice}</p>
          </div>
        )}

        <div aria-live="polite" className="mt-4 space-y-2">
          {errorMessage && (
            <div
              role="alert"
              className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
            >
              {errorMessage}
            </div>
          )}
          {statusMessage && (
            <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
              {statusMessage}
            </div>
          )}
        </div>

        {mode === "otp" ? (
          <div className="mt-5 space-y-6">
            <form onSubmit={(e) => void handleOtpRequest(e)} className="space-y-4">
              <div>
                <label
                  htmlFor="auth-phone-e164"
                  className="block text-sm font-medium text-slate-700"
                >
                  Indian Mobile Number (+91)
                </label>
                <input
                  id="auth-phone-e164"
                  type="tel"
                  autoComplete="tel"
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  placeholder="+919876543210"
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-kishaan-green focus:outline-none"
                />
              </div>

              <button
                type="submit"
                disabled={busy || cooldownSeconds > 0}
                className="w-full rounded-lg bg-kishaan-green px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50"
              >
                {cooldownSeconds > 0
                  ? `Resend OTP in ${cooldownSeconds}s`
                  : otpRequested
                    ? "Resend OTP"
                    : "Send Verification OTP"}
              </button>
            </form>

            <form onSubmit={(e) => void handleOtpVerify(e)} className="space-y-4 border-t border-slate-200 pt-5">
              <div>
                <label
                  htmlFor="auth-otp-code"
                  className="block text-sm font-medium text-slate-700"
                >
                  6-Digit OTP Code
                </label>
                <input
                  id="auth-otp-code"
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={6}
                  value={otpCode}
                  onChange={(e) => setOtpCode(e.target.value)}
                  placeholder="123456"
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm tracking-widest focus:border-kishaan-green focus:outline-none"
                />
              </div>

              <div>
                <label
                  htmlFor="auth-preferred-lang"
                  className="block text-sm font-medium text-slate-700"
                >
                  Preferred Language
                </label>
                <select
                  id="auth-preferred-lang"
                  value={preferredLanguage}
                  onChange={(e) => setPreferredLanguage(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-kishaan-green focus:outline-none"
                >
                  {ALLOWED_LANGUAGE_OPTIONS.map((opt) => (
                    <option key={opt.code} value={opt.code}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>

              <label className="flex items-start gap-2.5 text-xs text-slate-700">
                <input
                  id="auth-dpdp-consent"
                  type="checkbox"
                  checked={dpdpConsent}
                  onChange={(e) => setDpdpConsent(e.target.checked)}
                  className="mt-0.5 h-4 w-4 rounded border-slate-300 text-kishaan-green"
                />
                <span>
                  I consent to KISHAAN processing my mobile number and profile data under the
                  DPDP Act 2023 notice (consent version <code>v1.0</code>).
                </span>
              </label>

              <button
                type="submit"
                disabled={busy}
                className="w-full rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50"
              >
                {busy ? "Verifying..." : "Verify OTP & Continue"}
              </button>
            </form>
          </div>
        ) : mode === "password" ? (
          <form onSubmit={(e) => void handlePasswordLogin(e)} className="mt-5 space-y-4">
            <div>
              <label
                htmlFor="auth-identifier"
                className="block text-sm font-medium text-slate-700"
              >
                Email or +91 Mobile Number
              </label>
              <input
                id="auth-identifier"
                type="text"
                autoComplete="username"
                value={identifier}
                onChange={(e) => setIdentifier(e.target.value)}
                placeholder="farmer@kishaan.in or +919876543210"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-kishaan-industrial focus:outline-none"
              />
            </div>

            <div>
              <label
                htmlFor="auth-password"
                className="block text-sm font-medium text-slate-700"
              >
                Password
              </label>
              <input
                id="auth-password"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-kishaan-industrial focus:outline-none"
              />
            </div>

            <button
              type="submit"
              disabled={busy}
              className="w-full rounded-lg bg-kishaan-industrial px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50"
            >
              {busy ? "Signing in..." : "Sign In with Password"}
            </button>
          </form>
        ) : (
          <form onSubmit={(e) => void handleRegister(e)} className="mt-5 space-y-4">
            <div>
              <label htmlFor="reg-full-name" className="block text-sm font-medium text-slate-700">
                Full Name
              </label>
              <input
                id="reg-full-name"
                type="text"
                autoComplete="name"
                value={regName}
                onChange={(e) => setRegName(e.target.value)}
                placeholder="Ramesh Kumar"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>

            <div>
              <label htmlFor="reg-email" className="block text-sm font-medium text-slate-700">
                Email Address
              </label>
              <input
                id="reg-email"
                type="email"
                autoComplete="email"
                value={regEmail}
                onChange={(e) => setRegEmail(e.target.value)}
                placeholder="ramesh@kishaan.in"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>

            <div>
              <label htmlFor="reg-password" className="block text-sm font-medium text-slate-700">
                Password (12–128 chars, letter + digit or symbol)
              </label>
              <input
                id="reg-password"
                type="password"
                autoComplete="new-password"
                minLength={12}
                maxLength={128}
                value={regPassword}
                onChange={(e) => setRegPassword(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="reg-role" className="block text-sm font-medium text-slate-700">
                  Account Role
                </label>
                <select
                  id="reg-role"
                  value={regRole}
                  onChange={(e) => setRegRole(e.target.value as RegisterRole)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                >
                  <option value="farmer">Farmer / Producer (किसान)</option>
                  <option value="landowner">Landowner (Agri / Commercial)</option>
                  <option value="business">Business / Enterprise</option>
                </select>
              </div>
              <div>
                <label htmlFor="reg-lang" className="block text-sm font-medium text-slate-700">
                  Preferred Language
                </label>
                <select
                  id="reg-lang"
                  value={preferredLanguage}
                  onChange={(e) => setPreferredLanguage(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                >
                  {ALLOWED_LANGUAGE_OPTIONS.map((opt) => (
                    <option key={opt.code} value={opt.code}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <label className="flex items-start gap-2.5 text-xs text-slate-700">
              <input
                id="reg-dpdp-consent"
                type="checkbox"
                checked={regConsent}
                onChange={(e) => setRegConsent(e.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-slate-300 text-kishaan-green"
              />
              <span>
                I consent to KISHAAN processing my profile and marketplace data under the DPDP Act
                2023 notice (consent version <code>v1.0</code>).
              </span>
            </label>

            <button
              type="submit"
              disabled={busy}
              className="w-full rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50"
            >
              {busy ? "Creating account..." : "Create KISHAAN Account"}
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
