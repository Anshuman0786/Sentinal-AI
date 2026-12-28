import { useState } from "react";
import { MessageSquare } from "lucide-react";
import { Link } from "react-router-dom";
import { NoOrganization } from "../../components/settings";
import { DataState, Kpi, PageHeader, Pagination } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDateTime, formatPercent } from "../../lib/format";
import type { Paged } from "../../types";

interface FeedbackRow {
  id: string;
  incident_id: string;
  incident_number: number;
  incident_title: string;
  target: string;
  verdict: "correct" | "incorrect" | "uncertain";
  candidate_service: string | null;
  actual_service: string | null;
  comment: string | null;
  user: string | null;
  created_at: string;
}

interface FeedbackPageData extends Paged<FeedbackRow> {
  root_cause_verdicts: Record<string, number>;
}

const LIMIT = 50;

export default function FeedbackPage() {
  const { org, orgPath } = useWorkspace();
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useApi<FeedbackPageData>(orgPath ? `${orgPath}/feedback` : null, { limit: LIMIT, offset });

  if (!orgPath) return <NoOrganization />;

  const verdicts = data?.root_cause_verdicts ?? {};
  const correct = verdicts.correct ?? 0;
  const incorrect = verdicts.incorrect ?? 0;
  const uncertain = verdicts.uncertain ?? 0;
  const verdictTotal = correct + incorrect + uncertain;

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${org?.org_name ?? ""} / INVESTIGATIONS`.toUpperCase()}
        title="Feedback"
        description="Verdicts engineers recorded on root-cause rankings and reports. To give feedback, open an incident and use the feedback section on its page."
        icon={<MessageSquare size={14} aria-hidden="true" />}
      />

      <DataState
        loading={loading}
        error={error}
        onRetry={reload}
        loadingLabel="LOADING FEEDBACK..."
        empty={data !== null && data.total === 0}
        emptyTitle="No feedback recorded"
        emptyBody="Nobody in this organization has rated a root-cause ranking or report yet. Open an incident and mark the top-ranked cause as correct, incorrect or uncertain."
        emptyAction={
          <Link to="/app/incidents" className="btn btn-primary">
            Open incidents
          </Link>
        }
      >
        {data && (
          <>
            {verdictTotal > 0 && (
              <section className="kpi-grid" aria-label="Root-cause verdicts">
                <Kpi
                  label="ENGINEER-CONFIRMED TOP-1 SHARE"
                  tone="blue"
                  value={formatPercent(correct / verdictTotal, 0)}
                  meta={`${correct} of ${verdictTotal} root-cause verdicts marked correct. This is not a measure of model accuracy.`}
                />
                <Kpi label="MARKED CORRECT" tone="success" value={correct} meta="Top-ranked cause confirmed" />
                <Kpi label="MARKED INCORRECT" tone="critical" value={incorrect} meta="Top-ranked cause rejected" />
                <Kpi label="MARKED UNCERTAIN" value={uncertain} meta="Engineer could not confirm" />
              </section>
            )}

            <div className="glass-card table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Recorded</th>
                    <th>Incident</th>
                    <th>Target</th>
                    <th>Verdict</th>
                    <th>Ranked service</th>
                    <th>Actual service</th>
                    <th>Comment</th>
                    <th>By</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((f) => (
                    <tr key={f.id}>
                      <td className="mono small">{formatDateTime(f.created_at)}</td>
                      <td>
                        <Link to={`/app/incidents/${f.incident_id}`}>
                          <span className="mono">#{f.incident_number}</span> {f.incident_title}
                        </Link>
                      </td>
                      <td className="small">{f.target.replace(/_/g, " ")}</td>
                      <td>
                        <span className={`badge fb-${f.verdict}`}>{f.verdict}</span>
                      </td>
                      <td className="mono small">{f.candidate_service ?? "—"}</td>
                      <td className="mono small">{f.actual_service ?? "—"}</td>
                      <td className="small">{f.comment || <span className="muted">—</span>}</td>
                      <td className="small">{f.user ?? <span className="muted">Deleted user</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
          </>
        )}
      </DataState>
    </div>
  );
}
