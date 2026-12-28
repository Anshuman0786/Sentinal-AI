/** Shared frame for the small account pages (register, reset, verify, invite). */
import React from "react";
import { AlertTriangle } from "lucide-react";
import { PixelLogo } from "../../components/PixelLogo";

export function AuthCard({ kicker, title, children }: { kicker: string; title: string; children: React.ReactNode }) {
  return (
    <div className="auth-narrow">
      <section className="glass-card login-card stack">
        <div className="pixel-corner pixel-corner--tl" aria-hidden="true" />
        <div className="pixel-corner pixel-corner--tr" aria-hidden="true" />
        <div className="pixel-corner pixel-corner--bl" aria-hidden="true" />
        <div className="pixel-corner pixel-corner--br" aria-hidden="true" />
        <div className="login-card-header">
          <PixelLogo size={40} collapsed showTag={false} />
          <div>
            <div className="login-kicker">{kicker}</div>
            <h1 className="login-title">{title}</h1>
          </div>
        </div>
        {children}
      </section>
    </div>
  );
}

export function FormError({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <div className="alert alert-error" role="alert">
      <AlertTriangle size={16} className="alert-icon" aria-hidden="true" />
      <span>{message}</span>
    </div>
  );
}

export function TextField({
  label,
  hint,
  ...input
}: { label: string; hint?: string } & React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      <div className="input-wrap">
        <input {...input} />
      </div>
      {hint && <span className="field-hint muted small">{hint}</span>}
    </label>
  );
}
