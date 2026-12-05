"""Chronological driver diagnostics using only aligned, closed observations."""
from __future__ import annotations

import math
from statistics import median


def direction(value):
    return (value > 0) - (value < 0)


def _fit(pairs):
    """OLS with an intercept, using prior observations only."""
    x_mean = sum(x for x, _ in pairs) / len(pairs)
    y_mean = sum(y for _, y in pairs) / len(pairs)
    variance = sum((x - x_mean) ** 2 for x, _ in pairs)
    if variance <= 1e-10:
        return None
    beta = sum((x - x_mean) * (y - y_mean) for x, y in pairs) / variance
    return y_mean - beta * x_mean, beta


def validated_association(reference, factor, end, *, lag=0, signal=lambda bar: bar.move):
    """Compare frozen-fit holdout MAE with the same-window unconditional baseline."""
    if end not in reference or end - lag not in factor:
        return {"status": "NO_ALIGNED_OBSERVATION"}
    current_x = signal(factor[end - lag])
    if current_x is None:
        return {"status": "SIGNAL_UNAVAILABLE"}
    available = sorted(t for t in reference if t < end and t - lag in factor)
    pairs = [(value, reference[t].move) for t in available
             if (value := signal(factor[t - lag])) is not None]
    pairs = pairs[-120:]
    if len(pairs) < 60:
        return {"status": "INSUFFICIENT_ALIGNED_HISTORY", "samples": len(pairs), "required": 60}
    # The first half seeds the fit. Three subsequent blocks are disjoint tests.
    # A previously tested block is available only for later blocks' training.
    split = len(pairs) // 2
    boundaries = [split + (len(pairs) - split) * i // 3 for i in range(4)]
    folds = []
    for first, last in zip(boundaries, boundaries[1:]):
        train, holdout = pairs[:first], pairs[first:last]
        fit = _fit(train)
        if fit is None:
            return {"status": "INSUFFICIENT_FACTOR_VARIATION", "samples": len(pairs)}
        intercept, beta = fit
        baseline = median(y for _, y in train)
        median_mae = sum(abs(y - baseline) for _, y in holdout) / len(holdout)
        model_mae = sum(abs(y - (intercept + beta * x)) for x, y in holdout) / len(holdout)
        # Compare with the last already observed target independently of the factor.
        persistence_mae = sum(abs(pairs[i][1] - pairs[i - 1][1]) for i in range(first, last)) / len(holdout)
        folds.append({"training_samples": first, "holdout_samples": last - first,
                      "model_mae_bps": model_mae, "median_mae_bps": median_mae,
                      "persistence_mae_bps": persistence_mae, "beta": beta})
    count = len(pairs) - split
    model_error = sum(f["model_mae_bps"] * f["holdout_samples"] for f in folds) / count
    base_error = min(
        sum(f[key] * f["holdout_samples"] for f in folds) / count
        for key in ("median_mae_bps", "persistence_mae_bps")
    )
    improvement = 1 - model_error / base_error if base_error > 1e-10 else None
    wins = sum(f["model_mae_bps"] < min(f["median_mae_bps"], f["persistence_mae_bps"]) for f in folds)
    signs = {direction(f["beta"]) for f in folds}
    final_fit = _fit(pairs)
    if final_fit is None:
        return {"status": "INSUFFICIENT_FACTOR_VARIATION", "samples": len(pairs)}
    intercept, beta = final_fit
    stable = signs == {direction(beta)} and direction(beta) != 0
    qualified = improvement is not None and improvement >= .05 and wins >= 2 and stable
    status = "PRIOR_ASSOCIATION_VALIDATED" if qualified else "HOLDOUT_NOT_VALIDATED"
    component = beta * current_x
    actual = reference[end].move
    return {
        "status": status, "training_samples": len(pairs), "holdout_samples": count,
        "validation_method": "THREE_EXPANDING_WALK_FORWARD_FOLDS",
        "winning_folds": wins, "coefficient_sign_stable": stable, "folds": folds,
        "holdout_model_mae_bps": round(model_error, 4), "holdout_baseline_mae_bps": round(base_error, 4),
        "holdout_improvement": round(improvement, 6) if improvement is not None else None,
        "factor_value": round(current_x, 6), "beta": round(beta, 6),
        "estimated_component_bps": round(component, 4),
        "residual_bps": round(actual - (intercept + component), 4),
        "direction": "ALIGNED" if direction(component) and direction(component) == direction(actual)
        else "OPPOSED" if direction(component) and direction(actual) else "NEUTRAL",
        "lag_seconds": lag,
    }


def surprise(event):
    """Validate a pre-release consensus or an explicitly named baseline."""
    if "release" not in event:
        return None
    release = event["release"]
    numbers = [release[name] for name in ("actual", "expected", "scale")]
    if any(type(x) not in (float, int) or not math.isfinite(x) for x in numbers) or numbers[2] <= 0:
        raise ValueError("invalid surprise inputs")
    actual, expected, scale = numbers
    if release["expectation_kind"] not in ("CONSENSUS", "DECLARED_BASELINE"):
        raise ValueError("unknown expectation basis")
    if not release["unit"].strip() or not release["expectation_source"].startswith("https://"):
        raise ValueError("expectation needs a unit and a source")
    return {"actual": actual, "expected": expected, "unit": release["unit"],
            "basis": release["expectation_kind"], "source": release["expectation_source"],
            "expected_at": release["expected_at"], "difference": actual - expected,
            "normalized_difference": (actual - expected) / scale}


def compare_drivers(report, factors, prior, extra=()):
    """Expose coexisting evidence with its type, without adding unlike scores."""
    candidates = []
    for key, driver in report["drivers"].items():
        if driver["status"] in ("SUPPORTING_FLOW", "OPPOSING_FLOW", "RANGE_BREAKOUT"):
            candidates.append({"driver": key, "basis": driver["status"],
                               "direction": "OPPOSED" if driver["status"] == "OPPOSING_FLOW"
                               else "UNASSESSED" if (driver["status"] == "RANGE_BREAKOUT"
                                                     and not driver["aligns_with_candle"]) else "ALIGNED"})
        for event_id in driver.get("aligned_events", []):
            candidates.append({"driver": key, "basis": "POINT_IN_TIME_EVENT_HYPOTHESIS",
                               "event_id": event_id, "direction": "ALIGNED"})
        for event_id in driver.get("opposed_events", []):
            candidates.append({"driver": key, "basis": "POINT_IN_TIME_EVENT_HYPOTHESIS",
                               "event_id": event_id, "direction": "OPPOSED"})
        for item in driver.get("events", []) + driver.get("retrospective_events", []):
            if item["id"] not in driver.get("aligned_events", []) + driver.get("opposed_events", []):
                candidates.append({"driver": key, "basis": "PUBLICATION_OVERLAP",
                                   "event_id": item["id"], "direction": "UNASSESSED"})
    for key, result in factors.items():
        if result["status"] == "PRIOR_ASSOCIATION_VALIDATED":
            candidates.append({"driver": key, "basis": "CONTEMPORANEOUS_FACTOR_ASSOCIATION",
                               "direction": result["direction"]})
    for key, result in prior.items():
        if result["status"] == "PRIOR_ASSOCIATION_VALIDATED":
            candidates.append({"driver": key, "basis": "LAGGED_FLOW_ASSOCIATION",
                               "direction": result["direction"]})
    refs = {item["id"]: item["evidence_sha256"] for driver in report["drivers"].values()
            for item in driver.get("events", []) + driver.get("retrospective_events", [])
            if "evidence_sha256" in item}
    for candidate in candidates:
        if candidate.get("event_id") in refs:
            candidate["event_ref"] = refs[candidate["event_id"]]
    return candidates + list(extra)
