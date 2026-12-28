"""Hybrid retrieval over `search_documents`: keyword + vector, fused and reranked.

Every query is filtered by organization id in SQL. There is no code path that
searches across organizations.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import SearchDocument, utcnow
from app.retrieval.embeddings import get_embedder

RRF_K = 60
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_]{2,}")
_STOP = {"the", "and", "for", "with", "from", "that", "this", "was", "are", "has", "have", "not", "but", "service", "error"}


@dataclass
class SearchHit:
    id: uuid.UUID
    kind: str
    ref_id: str
    service: str | None
    ts: datetime | None
    title: str
    content: str
    meta: dict
    score: float
    keyword_rank: int | None
    vector_rank: int | None


def index_documents(db: Session, docs: list[dict]) -> int:
    """Upsert documents and their embeddings. Each doc needs org_id, kind, ref_id, content."""
    if not docs:
        return 0
    embedder = get_embedder()
    vectors = embedder.embed([f"{d.get('title', '')}\n{d['content']}" for d in docs])
    now = utcnow()
    rows = [
        {
            "org_id": d["org_id"], "project_id": d.get("project_id"), "env_id": d.get("env_id"), "kind": d["kind"],
            "ref_id": str(d["ref_id"])[:64], "service": d.get("service"), "ts": d.get("ts"), "title": d.get("title", ""),
            "content": d["content"][:8000], "meta": d.get("meta", {}), "embedding": vector.tolist(),
            "embedding_model": embedder.name, "updated_at": now,
        }
        for d, vector in zip(docs, vectors, strict=True)
    ]
    stmt = insert(SearchDocument).values(rows)
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["org_id", "kind", "ref_id"],
            set_={c: getattr(stmt.excluded, c) for c in ("project_id", "env_id", "service", "ts", "title", "content", "meta", "embedding", "embedding_model", "updated_at")},
        )
    )
    return len(rows)


def reembed_stale(db: Session, limit: int = 64) -> int:
    """Re-embed documents whose vector came from a different model than the one now in use."""
    from app.retrieval.embeddings import is_ready

    if not is_ready():
        return 0
    embedder = get_embedder()
    rows = db.execute(
        select(SearchDocument).where((SearchDocument.embedding_model != embedder.name) | (SearchDocument.embedding_model.is_(None))).limit(limit)
    ).scalars().all()
    if rows:
        vectors = embedder.embed([f"{r.title}\n{r.content}" for r in rows])
        for row, vector in zip(rows, vectors, strict=True):
            row.embedding, row.embedding_model = vector.tolist(), embedder.name
    return len(rows)


def _tsquery(query: str) -> str:
    """OR together the distinct terms so partial matches still rank (recall over precision)."""
    terms = []
    for word in _WORD.findall(query.lower()):
        if word not in _STOP and word not in terms:
            terms.append(word)
    return " | ".join(terms[:24])


def hybrid_search(
    db: Session,
    org_id: uuid.UUID,
    query: str,
    *,
    kinds: list[str] | None = None,
    project_id: uuid.UUID | None = None,
    env_id: uuid.UUID | None = None,
    service: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    exclude_ref: str | None = None,
    limit: int = 10,
    candidates: int = 50,
    mode: str = "hybrid",
) -> list[SearchHit]:
    """`mode` is "hybrid" (default), "keyword" or "vector"; the single-retriever modes exist for evaluation."""
    filters = ["org_id = :org"]
    params: dict = {"org": org_id, "n": candidates}
    if kinds:
        filters.append("kind = ANY(:kinds)")
        params["kinds"] = kinds
    if project_id:
        filters.append("(project_id = :project OR project_id IS NULL)")
        params["project"] = project_id
    if env_id:
        filters.append("(env_id = :env OR env_id IS NULL)")
        params["env"] = env_id
    if since:
        filters.append("(ts IS NULL OR ts >= :since)")
        params["since"] = since
    if until:
        filters.append("(ts IS NULL OR ts <= :until)")
        params["until"] = until
    if exclude_ref:
        filters.append("ref_id <> :exclude")
        params["exclude"] = exclude_ref
    where = " AND ".join(filters)
    columns = "id, kind, ref_id, service, ts, title, content, meta"

    keyword_rows = []
    tsquery = _tsquery(query) if mode != "vector" else ""
    if tsquery:
        keyword_rows = db.execute(
            text(
                f"SELECT {columns} FROM search_documents, to_tsquery('english', :q) query "
                f"WHERE {where} AND tsv @@ query ORDER BY ts_rank_cd(tsv, query) DESC LIMIT :n"
            ),
            {**params, "q": tsquery},
        ).all()

    embedder = get_embedder()
    vector = "[" + ",".join(f"{x:.6f}" for x in embedder.embed([query])[0]) + "]"
    vector_rows = [] if mode == "keyword" else db.execute(
        text(
            f"SELECT {columns}, embedding <=> CAST(:v AS vector) AS distance FROM search_documents "
            f"WHERE {where} AND embedding IS NOT NULL AND embedding_model = :model ORDER BY distance LIMIT :n"
        ),
        {**params, "v": vector, "model": embedder.name},
    ).all()

    # Reciprocal rank fusion, then a light rerank on metadata the caller cares about.
    fused: dict[uuid.UUID, dict] = {}
    for rank, row in enumerate(keyword_rows, 1):
        fused[row.id] = {"row": row, "kw": rank, "vec": None, "score": 1.0 / (RRF_K + rank)}
    for rank, row in enumerate(vector_rows, 1):
        if row.distance is not None and row.distance > 0.85:  # effectively unrelated
            continue
        entry = fused.setdefault(row.id, {"row": row, "kw": None, "vec": None, "score": 0.0})
        entry["vec"] = rank
        entry["score"] += 1.0 / (RRF_K + rank)
    best = 2.0 / (RRF_K + 1)
    hits = []
    for entry in fused.values():
        row = entry["row"]
        score = 0.8 * (entry["score"] / best)
        if service and row.service == service:
            score += 0.15
        if entry["kw"] is not None and entry["vec"] is not None:
            score += 0.05  # agreement between both retrievers
        hits.append(SearchHit(row.id, row.kind, row.ref_id, row.service, row.ts, row.title, row.content, row.meta, round(score, 4), entry["kw"], entry["vec"]))
    hits.sort(key=lambda h: -h.score)
    return hits[:limit]
