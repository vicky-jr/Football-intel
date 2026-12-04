"""Chronological, leakage-aware probabilistic forecast evaluation."""
from __future__ import annotations
from datetime import datetime,timezone
from math import isfinite, log
from typing import Any

def _parse_time(value:str)->datetime:
    if not value:raise ValueError("timestamp is required")
    parsed=datetime.fromisoformat(value.replace("Z","+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:raise ValueError("timestamps must include a timezone")
    return parsed.astimezone(timezone.utc)

def chronological_split(records:list[dict[str,Any]],cutoff:str)->dict[str,list[dict[str,Any]]]:
    boundary=_parse_time(cutoff);train=[];test=[]
    for row in records:
        predicted=_parse_time(row["predicted_at"]);start=_parse_time(row["event_start"])
        if predicted>start:raise ValueError("forecast timestamp occurs after event start (temporal leakage)")
        (train if predicted<boundary else test).append(row)
    key=lambda x:_parse_time(x["predicted_at"])
    return {"train":sorted(train,key=key),"test":sorted(test,key=key)}

def evaluate_forecasts(forecasts:list[dict[str,Any]],*,class_order:list[str],calibration_bins:int=10)->dict[str,Any]:
    if len(class_order)<2 or len(set(class_order))!=len(class_order):raise ValueError("class_order must contain at least two unique classes")
    if not 1<=calibration_bins<=50:raise ValueError("calibration_bins must be between 1 and 50")
    if not forecasts:return {"status":"insufficient_data","sample_size":0}
    briers=[];losses=[]
    bins=[{"lower":i/calibration_bins,"upper":(i+1)/calibration_bins,"count":0,
           "mean_confidence":0.0,"accuracy":0.0} for i in range(calibration_bins)]
    for row in forecasts:
        if _parse_time(row["predicted_at"])>_parse_time(row["event_start"]):
            raise ValueError("forecast timestamp occurs after event start (temporal leakage)")
        probs=row.get("probabilities") or {}
        if set(probs)!=set(class_order):raise ValueError("every forecast must provide exactly the declared classes")
        raw_vals=[probs[c] for c in class_order]
        if any(isinstance(p, bool) or not isinstance(p, (int, float)) for p in raw_vals):
            raise ValueError("probabilities must be finite numeric values")
        vals=[float(p) for p in raw_vals]
        if any(not isfinite(p) for p in vals):
            raise ValueError("probabilities must be finite numeric values")
        if any(p<0 or p>1 for p in vals):raise ValueError("probabilities must be between 0 and 1")
        if abs(sum(vals)-1)>1e-6:raise ValueError("class probabilities must sum to 1")
        outcome=row.get("outcome")
        if outcome not in class_order:raise ValueError("outcome is outside class_order")
        target=[1.0 if c==outcome else 0.0 for c in class_order]
        briers.append(sum((p-y)**2 for p,y in zip(vals,target))/len(class_order))
        losses.append(-log(max(1e-15,float(probs[outcome]))))
        idx=max(range(len(vals)),key=lambda i:vals[i]);conf=vals[idx]
        correct=1.0 if class_order[idx]==outcome else 0.0
        bucket=bins[min(calibration_bins-1,int(conf*calibration_bins))]
        bucket["count"]+=1;n=bucket["count"]
        bucket["mean_confidence"]+=(conf-bucket["mean_confidence"])/n
        bucket["accuracy"]+=(correct-bucket["accuracy"])/n
    n=len(forecasts)
    ece=sum(x["count"]/n*abs(x["mean_confidence"]-x["accuracy"]) for x in bins if x["count"])
    return {"status":"evaluated","sample_size":n,"class_order":class_order,
      "multiclass_brier_score":sum(briers)/n,"mean_log_loss":sum(losses)/n,
      "expected_calibration_error":ece,"calibration_bins":bins,
      "evaluation_policy":"chronological predictions only; no prediction timestamp may exceed event start"}



def compare_model_forecasts(
    forecasts: list[dict[str, Any]],
    *,
    class_order: list[str],
    minimum_common_events: int = 5,
    calibration_bins: int = 10,
) -> dict[str, Any]:
    """Compare model versions on the exact same verified event/market observations.

    Inputs must carry outcome_verified=True. Records are paired by canonical event,
    event start, market and selection. Unverified, disputed and unmatched records
    are excluded. Lower Brier/log-loss/ECE values are better; this is descriptive
    comparison, not a significance test or a promotion decision.
    """
    if minimum_common_events < 1:
        raise ValueError("minimum_common_events must be at least 1")
    if not isinstance(forecasts, list):
        raise ValueError("forecasts must be a list")

    models: dict[str, dict[tuple[str, str, str, str], dict[str, Any]]] = {}
    rejected_unverified = 0
    for row in forecasts:
        if row.get("outcome_verified") is not True:
            rejected_unverified += 1
            continue
        model_id = row.get("model_id")
        model_version = row.get("model_version")
        if not isinstance(model_id, str) or not model_id.strip():
            raise ValueError("every evaluable forecast requires model_id")
        if not isinstance(model_version, str) or not model_version.strip():
            raise ValueError("every evaluable forecast requires model_version")
        event_id = row.get("canonical_event_id") or row.get("event_id")
        if not isinstance(event_id, str) or not event_id.strip():
            raise ValueError("every evaluable forecast requires canonical_event_id")
        event_start = row.get("event_start")
        market_key = row.get("market_key")
        selection_key = row.get("selection_key")
        if not all(isinstance(x, str) and x.strip() for x in (event_start, market_key, selection_key)):
            raise ValueError("every evaluable forecast requires event_start, market_key and selection_key")
        start_time = _parse_time(event_start)
        predicted_time = _parse_time(row["predicted_at"])
        if predicted_time >= start_time:
            raise ValueError("forecast timestamp must be strictly before event start (temporal leakage)")
        key = (event_id.strip(), start_time.isoformat(), market_key.strip(), selection_key.strip())
        model_key = f"{model_id.strip()}@{model_version.strip()}"
        bucket = models.setdefault(model_key, {})
        if key in bucket:
            raise ValueError(f"duplicate forecast for model {model_key} and comparison key {key!r}")
        # Validate the forecast now, before allowing it into the paired intersection.
        evaluate_forecasts([row], class_order=class_order, calibration_bins=calibration_bins)
        bucket[key] = row

    if len(models) < 2:
        return {
            "status": "insufficient_models",
            "model_count": len(models),
            "rejected_unverified_count": rejected_unverified,
            "minimum_common_events": minimum_common_events,
        }

    common_keys = set.intersection(*(set(items) for items in models.values()))
    ordered_keys = sorted(common_keys)
    comparison_rows: list[dict[str, Any]] = []
    for model_key, records_by_key in sorted(models.items()):
        paired = [records_by_key[key] for key in ordered_keys]
        metrics = evaluate_forecasts(
            paired, class_order=class_order, calibration_bins=calibration_bins
        ) if paired else {"status": "insufficient_data", "sample_size": 0}
        comparison_rows.append({
            "model": model_key,
            "available_verified_count": len(records_by_key),
            "matched_sample_size": len(paired),
            "metrics": metrics,
        })

    paired_deltas: dict[str, Any] = {}
    if ordered_keys:
        reference = sorted(models)[0]
        ref_rows = [models[reference][key] for key in ordered_keys]
        ref_metric = evaluate_forecasts(ref_rows, class_order=class_order, calibration_bins=calibration_bins)
        for model_key in sorted(models):
            if model_key == reference:
                continue
            current_rows = [models[model_key][key] for key in ordered_keys]
            current_metric = evaluate_forecasts(current_rows, class_order=class_order, calibration_bins=calibration_bins)
            paired_deltas[model_key] = {
                "reference_model": reference,
                "multiclass_brier_score_delta": current_metric["multiclass_brier_score"] - ref_metric["multiclass_brier_score"],
                "mean_log_loss_delta": current_metric["mean_log_loss"] - ref_metric["mean_log_loss"],
                "expected_calibration_error_delta": current_metric["expected_calibration_error"] - ref_metric["expected_calibration_error"],
                "interpretation": "negative values favour the compared model; descriptive only",
            }

    return {
        "status": "compared" if len(ordered_keys) >= minimum_common_events else "insufficient_common_data",
        "model_count": len(models),
        "common_sample_size": len(ordered_keys),
        "minimum_common_events": minimum_common_events,
        "rejected_unverified_count": rejected_unverified,
        "models": comparison_rows,
        "paired_deltas": paired_deltas,
        "comparison_policy": "verified outcomes only; exact event/start/market/selection intersection; identical observations for every model; no significance or promotion claim",
    }


def compare_forecasts_to_market_baseline(
    forecasts: list[dict[str, Any]],
    *,
    class_order: list[str],
    minimum_common_events: int = 30,
    calibration_bins: int = 10,
    max_odds_age_seconds: int = 900,
) -> dict[str, Any]:
    """Compare a model with the contemporaneous de-vigged bookmaker baseline.

    Only verified outcomes and complete, strictly pre-event decimal-odds books
    are admitted. Each event is evaluated on the same observations for both
    forecasts. This is a benchmark, not independent evidence from the model.
    """
    if not isinstance(forecasts, list):
        raise ValueError("forecasts must be a list")
    if minimum_common_events < 1:
        raise ValueError("minimum_common_events must be at least 1")
    if isinstance(max_odds_age_seconds, bool) or not isinstance(max_odds_age_seconds, int) or not 1 <= max_odds_age_seconds <= 86400:
        raise ValueError("max_odds_age_seconds must be an integer between 1 and 86400")
    if len(class_order) < 2 or len(set(class_order)) != len(class_order):
        raise ValueError("class_order must contain at least two unique classes")

    model_rows: list[dict[str, Any]] = []
    market_rows: list[dict[str, Any]] = []
    rejected = {
        "unverified_outcome": 0,
        "missing_or_incomplete_odds": 0,
        "invalid_odds": 0,
        "missing_quote_provenance": 0,
        "stale_or_future_quote": 0,
    }
    seen: set[tuple[str, str, str, str]] = set()
    for row in forecasts:
        if row.get("outcome_verified") is not True:
            rejected["unverified_outcome"] += 1
            continue
        event_id = row.get("canonical_event_id") or row.get("event_id")
        event_start = row.get("event_start")
        market_key = row.get("market_key")
        selection_key = row.get("selection_key")
        if not all(isinstance(x, str) and x.strip() for x in (event_id, event_start, market_key, selection_key)):
            raise ValueError("every forecast requires event, start, market and selection identity")
        start = _parse_time(event_start)
        predicted = _parse_time(row["predicted_at"])
        if predicted >= start:
            raise ValueError("forecast timestamp must be strictly before event start (temporal leakage)")
        key = (event_id.strip(), start.isoformat(), market_key.strip(), selection_key.strip())
        if key in seen:
            raise ValueError("duplicate forecast for the same event and market")
        seen.add(key)

        bookmaker_id = row.get("odds_bookmaker_id")
        captured_at = row.get("odds_captured_at")
        if not isinstance(bookmaker_id, str) or not bookmaker_id.strip() or not isinstance(captured_at, str) or not captured_at.strip():
            rejected["missing_quote_provenance"] += 1
            continue
        captured = _parse_time(captured_at)
        quote_age = (predicted - captured).total_seconds()
        if quote_age < 0 or quote_age > max_odds_age_seconds or captured >= start:
            rejected["stale_or_future_quote"] += 1
            continue
        odds = row.get("offered_odds")
        if not isinstance(odds, dict) or set(odds) != set(class_order):
            rejected["missing_or_incomplete_odds"] += 1
            continue
        raw_odds = [odds[label] for label in class_order]
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in raw_odds):
            rejected["invalid_odds"] += 1
            continue
        decimal = [float(value) for value in raw_odds]
        if any(not isfinite(value) or value <= 1 for value in decimal):
            rejected["invalid_odds"] += 1
            continue

        # Normalise implied probabilities to remove the bookmaker overround.
        implied = [1.0 / value for value in decimal]
        total = sum(implied)
        market_probabilities = [value / total for value in implied]
        model_probabilities = row.get("probabilities")
        model_row = {
            "predicted_at": row["predicted_at"],
            "event_start": row["event_start"],
            "probabilities": model_probabilities,
            "outcome": row.get("outcome"),
        }
        market_row = {
            "predicted_at": row["predicted_at"],
            "event_start": row["event_start"],
            "probabilities": dict(zip(class_order, market_probabilities)),
            "outcome": row.get("outcome"),
        }
        # Validate both sides before admitting the pair.
        evaluate_forecasts([model_row], class_order=class_order, calibration_bins=calibration_bins)
        evaluate_forecasts([market_row], class_order=class_order, calibration_bins=calibration_bins)
        model_rows.append(model_row)
        market_rows.append(market_row)

    model_metrics = evaluate_forecasts(model_rows, class_order=class_order, calibration_bins=calibration_bins) if model_rows else {"status": "insufficient_data", "sample_size": 0}
    market_metrics = evaluate_forecasts(market_rows, class_order=class_order, calibration_bins=calibration_bins) if market_rows else {"status": "insufficient_data", "sample_size": 0}
    n = len(model_rows)
    return {
        "status": "compared" if n >= minimum_common_events else "insufficient_common_data",
        "sample_size": n,
        "minimum_common_events": minimum_common_events,
        "max_odds_age_seconds": max_odds_age_seconds,
        "model_metrics": model_metrics,
        "market_baseline_metrics": market_metrics,
        "metric_deltas_model_minus_market": ({
            "multiclass_brier_score": model_metrics["multiclass_brier_score"] - market_metrics["multiclass_brier_score"],
            "mean_log_loss": model_metrics["mean_log_loss"] - market_metrics["mean_log_loss"],
            "expected_calibration_error": model_metrics["expected_calibration_error"] - market_metrics["expected_calibration_error"],
            "interpretation": "negative values favour the model; descriptive paired comparison only",
        } if n else None),
        "rejected_counts": rejected,
        "baseline_definition": "complete contemporaneous decimal odds converted to implied probabilities and normalised to remove overround",
        "limitations": [
            "Market odds are a benchmark, not independent evidence from the bookmaker market.",
            "Normalising implied probabilities by total implied probability is a simple proportional de-vig method; alternative margin-allocation methods may differ.",
            "The comparison does not establish statistical significance, profitability or future performance.",
            "Odds capture time, bookmaker identity and execution availability should be retained by the caller and audited separately.",
        ],
    }
