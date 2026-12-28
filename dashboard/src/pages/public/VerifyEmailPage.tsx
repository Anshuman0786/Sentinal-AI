import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, errorMessage } from "../../api/http";
import { PixelLoader } from "../../components/PixelLoader";
import { useAuth } from "../../context/AuthContext";
import { AuthCard, FormError } from "./authForms";

export default function VerifyEmailPage() {
  const [params] = useSearchParams();
  const { user, refresh } = useAuth();
  const [state, setState] = useState<"working" | "done" | "failed">("working");
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return; // the token is single-use; never submit it twice
    started.current = true;
    const token = params.get("token");
    if (!token) {
      setState("failed");
      setError("This verification link is incomplete.");
      return;
    }
    api
      .post("/auth/verify-email", { token })
      .then(() => {
        setState("done");
        void refresh();
      })
      .catch((err) => {
        setState("failed");
        setError(errorMessage(err));
      });
  }, [params, refresh]);

  return (
    <AuthCard kicker="EMAIL VERIFICATION" title="Verify your email">
      {state === "working" && <PixelLoader compact label="VERIFYING..." />}
      {state === "done" && (
        <div className="alert alert-info" role="status">
          Your email address is verified. <Link to={user ? "/app" : "/login"}>{user ? "Open the console" : "Sign in"}</Link>.
        </div>
      )}
      {state === "failed" && (
        <>
          <FormError message={error} />
          <p className="muted small">Sign in and use “Resend verification email” on the My account page to get a new link.</p>
        </>
      )}
    </AuthCard>
  );
}
