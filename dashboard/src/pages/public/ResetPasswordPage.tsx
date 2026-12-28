import React, { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, errorMessage } from "../../api/http";
import { AuthCard, FormError, TextField } from "./authForms";

export default function ResetPasswordPage() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(token ? null : "This reset link is incomplete. Request a new one.");
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (password !== confirm) {
      setError("The two passwords do not match.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.post("/auth/reset-password", { token, password });
      setDone(true);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthCard kicker="ACCOUNT RECOVERY" title="Choose a new password">
      {done ? (
        <div className="alert alert-info" role="status">
          Your password was changed and all existing sessions were signed out. <Link to="/login">Sign in</Link> with the new password.
        </div>
      ) : (
        <>
          <FormError message={error} />
          <form className="stack" onSubmit={submit}>
            <TextField label="New password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={10} autoComplete="new-password" autoFocus />
            <TextField label="Repeat new password" type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required minLength={10} autoComplete="new-password" />
            <button type="submit" className="btn btn-primary btn-auth" disabled={busy || !token}>
              {busy ? "Saving…" : "Set new password"}
            </button>
          </form>
          <div className="auth-links">
            <Link to="/forgot-password">Request a new link</Link>
          </div>
        </>
      )}
    </AuthCard>
  );
}
