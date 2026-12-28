import React, { useRef, useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { errorMessage } from "../../api/http";
import { useAuth } from "../../context/AuthContext";
import { AuthCard, FormError, TextField } from "./authForms";

export default function RegisterPage() {
  const { user, register } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const invitation = params.get("invitation") ?? undefined;
  const [form, setForm] = useState({ full_name: "", email: params.get("email") ?? "", organization_name: "", password: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const registered = useRef(false);

  // A brand-new account goes straight to onboarding; an already signed-in visitor goes to the console.
  if (user) return <Navigate to={registered.current ? "/app/integrations" : "/app"} replace />;
  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm((f) => ({ ...f, [key]: e.target.value }));

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      registered.current = true;
      await register({ ...form, email: form.email.trim(), organization_name: invitation ? undefined : form.organization_name.trim() || undefined, invitation_token: invitation });
      navigate("/app/integrations", { replace: true });
    } catch (err) {
      registered.current = false;
      setError(errorMessage(err, "Registration failed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthCard kicker={invitation ? "JOIN AN ORGANIZATION" : "NEW ACCOUNT"} title="Create your account">
      <FormError message={error} />
      <form className="stack" onSubmit={submit}>
        <TextField label="Full name" value={form.full_name} onChange={set("full_name")} required autoComplete="name" maxLength={128} autoFocus />
        <TextField label="Work email" type="email" value={form.email} onChange={set("email")} required autoComplete="email" readOnly={Boolean(invitation && params.get("email"))} />
        {!invitation && <TextField label="Organization name" value={form.organization_name} onChange={set("organization_name")} placeholder="Your company or team" maxLength={128} hint="You become its owner and can invite teammates later." />}
        <TextField label="Password" type="password" value={form.password} onChange={set("password")} required minLength={10} autoComplete="new-password" hint="At least 10 characters. A long passphrase works well." />
        <button type="submit" className="btn btn-primary btn-auth" disabled={busy}>
          {busy ? "Creating account…" : invitation ? "Create account and join" : "Create account"}
        </button>
      </form>
      <div className="auth-links">
        <span className="muted">Already have an account?</span>
        <Link to="/login">Sign in</Link>
      </div>
    </AuthCard>
  );
}
