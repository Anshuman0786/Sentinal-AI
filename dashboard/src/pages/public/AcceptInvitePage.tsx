import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, errorMessage } from "../../api/http";
import { PixelLoader } from "../../components/PixelLoader";
import { useAuth } from "../../context/AuthContext";
import { useApi } from "../../hooks/useApi";
import { AuthCard, FormError } from "./authForms";

interface Preview {
  organization_name: string;
  email: string;
  role: string;
  account_exists: boolean;
}

export default function AcceptInvitePage() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const { user, refresh, logout } = useAuth();
  const navigate = useNavigate();
  const { data, error, loading } = useApi<Preview>(token ? `/auth/invitations/${encodeURIComponent(token)}` : null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const accept = async () => {
    setBusy(true);
    setActionError(null);
    try {
      await api.post("/auth/invitations/accept", { token });
      await refresh();
      navigate("/app", { replace: true });
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const registerLink = `/register?invitation=${encodeURIComponent(token)}&email=${encodeURIComponent(data?.email ?? "")}`;
  return (
    <AuthCard kicker="TEAM INVITATION" title="Join an organization">
      {!token && <FormError message="This invitation link is incomplete." />}
      {loading && <PixelLoader compact label="LOADING INVITATION..." />}
      <FormError message={error ?? actionError} />
      {data && (
        <div className="stack">
          <p>
            You have been invited to join <strong>{data.organization_name}</strong> as <span className={`role-badge role-${data.role}`}>{data.role}</span>. The invitation was sent to <span className="mono">{data.email}</span>.
          </p>
          {user === undefined ? (
            <PixelLoader compact label="CHECKING SESSION..." />
          ) : user && user.email.toLowerCase() === data.email.toLowerCase() ? (
            <button type="button" className="btn btn-primary btn-auth" onClick={accept} disabled={busy}>
              {busy ? "Joining…" : `Join ${data.organization_name}`}
            </button>
          ) : user ? (
            <div className="stack-sm">
              <div className="notice notice--warn">
                You are signed in as {user.email}, but this invitation is for {data.email}.
              </div>
              <button type="button" className="btn btn-secondary" onClick={() => logout()}>
                Sign out and continue
              </button>
            </div>
          ) : data.account_exists ? (
            <Link to="/login" state={{ from: `/accept-invite?token=${encodeURIComponent(token)}` }} className="btn btn-primary btn-auth">
              Sign in to accept
            </Link>
          ) : (
            <Link to={registerLink} className="btn btn-primary btn-auth">
              Create an account to accept
            </Link>
          )}
        </div>
      )}
    </AuthCard>
  );
}
