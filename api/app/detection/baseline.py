"""Statistical detectors: robust rolling baselines, cold-start thresholds and traffic checks.

Pure functions over numpy arrays so they are easy to test and to benchmark.
"""

from dataclasses import dataclass, field

import numpy as np

MAD_TO_SIGMA = 1.4826


@dataclass(frozen=True)
class SignalSpec:
    """How one signal is judged."""

    name: str
    z_threshold: float = 4.0
    sigma_floor_abs: float = 0.0  # minimum sigma: stops near-constant baselines from flagging noise
    sigma_floor_rel: float = 0.0
    min_delta: float = 0.0  # value must exceed baseline by at least this much
    min_ratio: float = 1.0  # ... and by at least this factor
    cold_start_threshold: float | None = None  # static threshold when history is insufficient
    require_new_high: bool = False  # value must exceed everything seen in the baseline window


SIGNALS = {
    "error_rate": SignalSpec("error_rate", 4.0, sigma_floor_abs=0.01, min_delta=0.03, cold_start_threshold=0.25),
    "latency_p95": SignalSpec("latency_p95", 4.0, sigma_floor_abs=2.0, sigma_floor_rel=0.08, min_delta=20.0, min_ratio=1.5, cold_start_threshold=5000.0),
    "log_error_rate": SignalSpec("log_error_rate", 4.0, sigma_floor_abs=1.0, sigma_floor_rel=0.15, min_delta=3.0, cold_start_threshold=None),
    # Arbitrary customer metrics have unknown scales and noise, so they must also set a new high.
    "metric": SignalSpec("metric", 5.0, sigma_floor_rel=0.05, min_ratio=1.25, require_new_high=True),
}


@dataclass
class Evaluation:
    firing: bool = False
    elevated: bool = False  # relaxed check used to keep an open anomaly open (hysteresis)
    cold_start: bool = False
    value: float | None = None
    baseline: float | None = None
    sigma: float | None = None
    z: float | None = None
    details: dict = field(default_factory=dict)


def robust_stats(history: np.ndarray, spec: SignalSpec) -> tuple[float, float] | None:
    """Median and MAD-based sigma of the finite history values, with floors applied."""
    finite = history[np.isfinite(history)]
    if finite.size == 0:
        return None
    median = float(np.median(finite))
    sigma = float(np.median(np.abs(finite - median))) * MAD_TO_SIGMA
    sigma = max(sigma, spec.sigma_floor_abs, abs(median) * spec.sigma_floor_rel, 1e-9)
    return median, sigma


def evaluate(
    values: np.ndarray,
    spec: SignalSpec,
    *,
    persistence: int,
    min_baseline: int,
    sensitivity: float = 1.0,
    exclude_from: int | None = None,
) -> Evaluation:
    """Judge the latest `persistence` buckets of `values` against the preceding history.

    `exclude_from` is the index where an already-open anomaly on this signal began;
    buckets from there on are left out of the baseline so a long incident does not
    become the new normal.
    """
    if values.size <= persistence:
        return Evaluation()
    recent = values[-persistence:]
    history_end = values.size - persistence if exclude_from is None else min(exclude_from, values.size - persistence)
    history = values[: max(history_end, 0)]
    latest = float(recent[-1]) if np.isfinite(recent[-1]) else None
    out = Evaluation(value=latest)
    if not np.all(np.isfinite(recent)):
        return out  # missing data in the evaluation window: no judgement

    stats = robust_stats(history, spec)
    if stats is None or np.isfinite(history).sum() < min_baseline:
        out.cold_start = True
        if spec.cold_start_threshold is not None:
            out.baseline = spec.cold_start_threshold
            out.firing = bool(np.all(recent >= spec.cold_start_threshold))
            out.elevated = bool(recent[-1] >= spec.cold_start_threshold * 0.6)
        return out

    median, sigma = stats
    threshold = spec.z_threshold / max(sensitivity, 0.1)
    z = (recent - median) / sigma
    strict = (z >= threshold) & (recent - median >= spec.min_delta) & (recent >= median * spec.min_ratio)
    if spec.require_new_high:
        strict &= recent > float(np.nanmax(history))
    out.baseline, out.sigma, out.z = median, sigma, float(z[-1])
    out.firing = bool(np.all(strict))
    out.elevated = bool(z[-1] >= threshold / 2 and recent[-1] - median >= spec.min_delta / 2)
    return out


def traffic_change(requests: np.ndarray, *, persistence: int, min_baseline: int, sensitivity: float = 1.0) -> tuple[str | None, Evaluation]:
    """Classify request volume: 'spike', 'drop' or None.

    A drop is only reported for services with a steady, non-trivial baseline, so
    naturally bursty or idle services do not page anyone.
    """
    if requests.size <= persistence:
        return None, Evaluation()
    recent, history = requests[-persistence:], requests[:-persistence]
    out = Evaluation(value=float(recent[-1]))
    if history.size < min_baseline:
        out.cold_start = True
        return None, out
    median = float(np.median(history))
    sigma = max(float(np.median(np.abs(history - median))) * MAD_TO_SIGMA, np.sqrt(max(median, 1.0)), 1.0)
    out.baseline, out.sigma, out.z = median, sigma, float((recent[-1] - median) / sigma)
    steady = median >= 5 and float(np.mean(history > 0)) >= 0.9
    if steady and bool(np.all(recent <= median * 0.1)):
        out.firing = True
        return "drop", out
    if bool(np.all((recent - median) / sigma >= 5.0 / max(sensitivity, 0.1))) and bool(np.all(recent >= median * 2)) and median > 0:
        out.firing = True
        return "spike", out
    out.elevated = steady and recent[-1] <= median * 0.3
    return None, out


def error_severity(rate: float) -> str:
    return "critical" if rate >= 0.5 else "high" if rate >= 0.2 else "medium" if rate >= 0.05 else "low"


def ratio_severity(value: float, baseline: float) -> str:
    ratio = value / baseline if baseline and baseline > 0 else float("inf")
    return "high" if ratio >= 10 else "medium" if ratio >= 3 else "low"


def score_from_z(z: float | None, threshold: float) -> float:
    """Squash a z-score into 0..1 for display and ranking. Not a probability."""
    if z is None:
        return 0.5
    return float(min(1.0, max(0.0, z / (threshold * 4))))
