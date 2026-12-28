import { useState } from "react";
import { FileText } from "lucide-react";
import { Link } from "react-router-dom";
import { NoOrganization } from "../../components/settings";
import { DataState, PageHeader, Pagination, SeverityBadge, StatusBadge } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDateTime } from "../../lib/format";
import type { Paged, Severity } from "../../types";

interface ReportRow {
  incident_id: string;
  incident_number: number;
  incident_title: string;
  severity: Severity;
  status: string;
  version: number;
  generator: string;
  is_llm: boolean;
  created_at: string;
  root_cause: { service?: string | null; category?: string; uncertain?: boolean };
  summary: string;
}

const LIMIT = 25;

export default function ReportsPage() {
  const { org, orgPath } = useWorkspace();
  const [llmOnly, setLlmOnly] = useState(false);
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useApi<Paged<ReportRow>>(orgPath ? `${orgPath}/reports` : null, { llm_only: llmOnly, limit: LIMIT, offset });

  if (!orgPath) return <NoOrganization />;

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${org?.org_name ?? ""} / INVESTIGATIONS`.toUpperCase()}
        title="Reports"
        description="The latest investigation report of each incident. Every statement in a report cites stored evidence."
        icon={<FileText size={14} aria-hidden="true" />}
        actions={
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={llmOnly}
              onChange={(e) => {
                setLlmOnly(e.target.checked);
                setOffset(0);
              }}
            />
            <span>AI-generated only</span>
          </label>
        }
      />

      <DataState
        loading={loading}
        error={error}
        onRetry={reload}
        loadingLabel="LOADING REPORTS..."
        empty={data !== null && data.items.length === 0}
        emptyTitle={llmOnly ? "No AI-generated reports" : "No reports yet"}
        emptyBody={
          llmOnly
            ? "No incident currently has an LLM-generated report as its latest version. Clear the filter to see deterministic reports."
            : "Reports are produced automatically when an incident opens. Once telemetry is flowing and an incident is detected, its report appears here."
        }
      >
        {data && (
          <>
            <div className="glass-card table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Incident</th>
                    <th>Severity</th>
                    <th>Status</th>
                    <th>Probable root cause</th>
                    <th>Certainty</th>
                    <th>Generator</th>
                    <th>Source</th>
                    <th>Generated</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((r) => (
                    <tr key={r.incident_id}>
                      <td>
                        <Link to={`/app/incidents/${r.incident_id}`}>
                          <span className="mono">#{r.incident_number}</span> {r.incident_title}
                        </Link>
                      </td>
                      <td>
                        <SeverityBadge severity={r.severity} />
                      </td>
                      <td>
                        <StatusBadge status={r.status} />
                      </td>
                      <td>
                        {r.root_cause.service ? <span className="mono">{r.root_cause.service}</span> : <span className="muted">Not identified</span>}
                        {r.root_cause.category && <div className="muted small">{r.root_cause.category.replace(/_/g, " ")}</div>}
                      </td>
                      <td>{r.root_cause.uncertain ? <span className="badge sev-medium">Uncertain</span> : <span className="badge badge-neutral">Not marked uncertain</span>}</td>
                      <td className="mono small">
                        {r.generator} · v{r.version}
                      </td>
                      <td>{r.is_llm ? <span className="badge badge-accent">LLM-generated</span> : <span className="badge badge-neutral">Deterministic (no LLM)</span>}</td>
                      <td className="mono small">{formatDateTime(r.created_at)}</td>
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
