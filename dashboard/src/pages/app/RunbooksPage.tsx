import React, { useState } from "react";
import { BookOpen, Pencil, Plus, Search } from "lucide-react";
import { api } from "../../api/http";
import { NoOrganization, RoleNotice, Section, useMutation } from "../../components/settings";
import { ConfirmButton, DataState, ErrorAlert, Field, Modal, PageHeader } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDateTime } from "../../lib/format";

interface Runbook {
  id: string;
  title: string;
  content: string;
  project_id: string | null;
  updated_at: string | null;
}
interface SearchHit {
  kind: string;
  ref_id: string;
  title: string;
  snippet: string;
  score: number;
  matched: Array<"keyword" | "semantic">;
}
interface RunbookForm {
  id: string | null;
  title: string;
  content: string;
  project_id: string;
}

export default function RunbooksPage() {
  const { org, orgPath, projects, can } = useWorkspace();
  const base = orgPath ? `${orgPath}/runbooks` : null;
  const { data, error, loading, reload } = useApi<{ items: Runbook[] }>(base);
  const { mutate, pending, error: actionError, clearError } = useMutation(reload);
  const [form, setForm] = useState<RunbookForm | null>(null);
  const [draftQuery, setDraftQuery] = useState("");
  const [query, setQuery] = useState("");
  const search = useApi<{ items: SearchHit[] }>(orgPath && query ? `${orgPath}/search` : null, { q: query, kind: "runbook", limit: 10 });

  if (!orgPath || !base) return <NoOrganization />;
  const canEdit = can("developer");
  const projectName = (id: string | null) => (id ? (projects.find((p) => p.id === id)?.name ?? "Archived project") : "All projects");

  const open = (runbook?: Runbook) => {
    clearError();
    setForm({ id: runbook?.id ?? null, title: runbook?.title ?? "", content: runbook?.content ?? "", project_id: runbook?.project_id ?? "" });
  };
  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!form) return;
    const body = { title: form.title.trim(), content: form.content, project_id: form.project_id || null };
    const ok = await mutate(() => (form.id ? api.put(`${base}/${form.id}`, body) : api.post(base, body)));
    if (ok) {
      setForm(null);
      search.reload();
    }
  };

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${org?.org_name ?? ""} / KNOWLEDGE`.toUpperCase()}
        title="Runbooks"
        description="Operating procedures written by your team. When an incident opens, matching runbooks are retrieved and attached to it as evidence."
        icon={<BookOpen size={14} aria-hidden="true" />}
        actions={
          canEdit ? (
            <button type="button" className="btn btn-primary" onClick={() => open()}>
              <Plus size={15} aria-hidden="true" />
              <span>New runbook</span>
            </button>
          ) : undefined
        }
      />

      {!canEdit && <RoleNotice needs="developer">Runbooks are read-only for your role.</RoleNotice>}
      {actionError && !form && <ErrorAlert message={actionError} />}

      <Section title="Search runbooks">
        <form
          className="filters"
          role="search"
          onSubmit={(e) => {
            e.preventDefault();
            setQuery(draftQuery.trim().length >= 2 ? draftQuery.trim() : "");
          }}
        >
          <input type="search" value={draftQuery} onChange={(e) => setDraftQuery(e.target.value)} placeholder="Symptom, service or error text" aria-label="Search runbooks" minLength={2} maxLength={300} />
          <button type="submit" className="btn btn-secondary" disabled={draftQuery.trim().length < 2}>
            <Search size={14} aria-hidden="true" />
            <span>Search</span>
          </button>
        </form>
        <p className="muted small">Uses the same keyword and semantic retrieval that selects runbooks for incidents, so you can check what a description would match.</p>
        {query && (
          <DataState
            loading={search.loading}
            error={search.error}
            onRetry={search.reload}
            loadingLabel="SEARCHING..."
            empty={search.data !== null && search.data.items.length === 0}
            emptyTitle="No matching runbooks"
            emptyBody={`Nothing matched "${query}". Try different wording, or add a runbook that covers this case.`}
          >
            <ul className="hit-list" aria-label="Search results">
              {(search.data?.items ?? []).map((hit) => (
                <li key={hit.ref_id} className="glass-card stack-sm">
                  <div className="section-heading-row">
                    <strong>{hit.title}</strong>
                    <span className="inline-actions">
                      <span className="mono small">score {hit.score.toFixed(3)}</span>
                      {hit.matched.map((m) => (
                        <span key={m} className={`badge ${m === "semantic" ? "badge-accent" : "badge-neutral"}`}>
                          {m} match
                        </span>
                      ))}
                    </span>
                  </div>
                  <p className="small muted">{hit.snippet}</p>
                </li>
              ))}
            </ul>
          </DataState>
        )}
      </Section>

      <Section title="All runbooks">
        <DataState
          loading={loading}
          error={error}
          onRetry={reload}
          loadingLabel="LOADING RUNBOOKS..."
          empty={data !== null && data.items.length === 0}
          emptyTitle="No runbooks yet"
          emptyBody={
            canEdit
              ? "Add the procedures your team follows for known failure modes. They will be cited in investigation reports when they match an incident."
              : "No runbooks have been written. A developer or admin can add them."
          }
        >
          <div className="glass-card table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Title</th>
                  <th>Scope</th>
                  <th>Content</th>
                  <th>Updated</th>
                  {canEdit && <th>Actions</th>}
                </tr>
              </thead>
              <tbody>
                {(data?.items ?? []).map((runbook) => (
                  <tr key={runbook.id}>
                    <td>{runbook.title}</td>
                    <td>{projectName(runbook.project_id)}</td>
                    <td className="small muted cell-truncate">{runbook.content}</td>
                    <td className="mono small">{formatDateTime(runbook.updated_at)}</td>
                    {canEdit && (
                      <td>
                        <div className="inline-actions">
                          <button type="button" className="btn btn-secondary btn-compact" onClick={() => open(runbook)}>
                            <Pencil size={13} aria-hidden="true" />
                            <span>Edit</span>
                          </button>
                          <ConfirmButton
                            label="Delete"
                            confirmLabel="Delete runbook"
                            message={`Delete the runbook "${runbook.title}"? It will no longer be retrieved for new incidents.`}
                            onConfirm={async () => void (await mutate(() => api.delete(`${base}/${runbook.id}`)))}
                          />
                        </div>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </DataState>
      </Section>

      {form && (
        <Modal title={form.id ? "Edit runbook" : "New runbook"} onClose={() => setForm(null)}>
          <form className="stack" onSubmit={save}>
            <Field label="Title">
              <input value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} required minLength={2} maxLength={200} />
            </Field>
            <Field label="Project scope" hint="Limit the runbook to incidents of one project, or leave it available to all.">
              <select value={form.project_id} onChange={(e) => setForm({ ...form, project_id: e.target.value })}>
                <option value="">All projects</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Content" hint="10 to 20,000 characters. Describe symptoms, checks and remediation steps in plain text.">
              <textarea rows={12} value={form.content} onChange={(e) => setForm({ ...form, content: e.target.value })} required minLength={10} maxLength={20000} />
            </Field>
            {actionError && <ErrorAlert message={actionError} />}
            <div className="form-actions">
              <button type="submit" className="btn btn-primary" disabled={pending}>
                {form.id ? "Save changes" : "Create runbook"}
              </button>
              <button type="button" className="btn btn-secondary" onClick={() => setForm(null)}>
                Cancel
              </button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}
