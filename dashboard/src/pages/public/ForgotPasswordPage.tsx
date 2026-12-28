import React, { useState } from "react";
import { Link } from "react-router-dom";
import { api, errorMessage } from "../../api/http";
import { AuthCard, FormError, TextField } from "./authForms";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.post("/auth/forgot-password", { email: email.trim() });
      setSent(true);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthCard kicker="ACCOUNT RECOVERY" title="Reset your password">
      {sent ? (
        <div className="alert alert-info" role="status">
          If an account exists for {email}, a reset link has been sent. The link works once and expires after one hour.
        </div>
      ) : (
        <>
          <FormError message={error} />
          <form className="stack" onSubmit={submit}>
            <TextField label="Email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus autoComplete="email" />
            <button type="submit" className="btn btn-primary btn-auth" disabled={busy}>
              {busy ? "Sending…" : "Send reset link"}
            </button>
          </form>
        </>
      )}
      <div className="auth-links">
        <Link to="/login">Back to sign in</Link>
      </div>
    </AuthCard>
  );
}
