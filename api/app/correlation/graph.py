"""Service dependency graph built from observed caller -> callee span relationships."""

import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

EXTERNAL_PREFIX = "ext:"


@dataclass
class Edge:
    caller: str
    callee: str
    calls: int
    errors: int
    avg_ms: float

    @property
    def observed(self) -> bool:
        """False for dependencies inferred from client spans with no instrumented callee."""
        return not self.callee.startswith(EXTERNAL_PREFIX)

    @property
    def error_rate(self) -> float:
        return self.errors / self.calls if self.calls else 0.0


@dataclass
class ServiceGraph:
    edges: list[Edge] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.callees: dict[str, set[str]] = defaultdict(set)
        self.callers: dict[str, set[str]] = defaultdict(set)
        for edge in self.edges:
            self.callees[edge.caller].add(edge.callee)
            self.callers[edge.callee].add(edge.caller)

    @property
    def nodes(self) -> set[str]:
        return set(self.callees) | set(self.callers)

    def _reach(self, start: str, adjacency: dict[str, set[str]], max_hops: int | None = None) -> dict[str, int]:
        seen, queue = {start: 0}, deque([start])
        while queue:
            node = queue.popleft()
            if max_hops is not None and seen[node] >= max_hops:
                continue
            for nxt in adjacency.get(node, ()):
                if nxt not in seen:
                    seen[nxt] = seen[node] + 1
                    queue.append(nxt)
        seen.pop(start)
        return seen

    def downstream(self, service: str, max_hops: int | None = None) -> dict[str, int]:
        """Services `service` depends on (directly or transitively) with hop distance."""
        return self._reach(service, self.callees, max_hops)

    def upstream(self, service: str, max_hops: int | None = None) -> dict[str, int]:
        """Services that depend on `service`."""
        return self._reach(service, self.callers, max_hops)

    def distance(self, a: str, b: str, max_hops: int = 3) -> int | None:
        """Undirected hop distance, or None if not connected within `max_hops`."""
        if a == b:
            return 0
        undirected = defaultdict(set)
        for edge in self.edges:
            undirected[edge.caller].add(edge.callee)
            undirected[edge.callee].add(edge.caller)
        return self._reach(a, undirected, max_hops).get(b)


def load_graph(db: Session, env_id: uuid.UUID, start: datetime, end: datetime) -> ServiceGraph:
    rows = db.execute(
        text(
            "SELECT caller, callee, sum(calls) AS calls, sum(errors) AS errors, sum(duration_sum_ms) AS dur "
            "FROM service_edges WHERE env_id = :env AND bucket >= :start AND bucket < :end GROUP BY caller, callee"
        ),
        {"env": env_id, "start": start, "end": end},
    ).all()
    known = {r.caller for r in rows} | {r.callee for r in rows if not r.callee.startswith(EXTERNAL_PREFIX)}
    merged: dict[tuple[str, str], list[float]] = {}
    for r in rows:
        callee = r.callee
        # A client call whose target host is a known service (callee span missing because the
        # service is down or not sampled) is the same dependency, not a separate external node.
        if callee.startswith(EXTERNAL_PREFIX) and callee[len(EXTERNAL_PREFIX):].split(":")[0] in known:
            callee = callee[len(EXTERNAL_PREFIX):].split(":")[0]
        if callee == r.caller:
            continue
        acc = merged.setdefault((r.caller, callee), [0, 0, 0.0])
        acc[0] += int(r.calls)
        acc[1] += int(r.errors)
        acc[2] += float(r.dur)
    return ServiceGraph([Edge(a, b, int(c), int(e), d / max(c, 1)) for (a, b), (c, e, d) in merged.items()])
