"""Customer-facing horizons are independent of the research artifact contract."""

PUBLIC_HORIZONS = (3, 6, 12)
_RETURN_KEYS = frozenset(PUBLIC_HORIZONS) | {str(h) for h in PUBLIC_HORIZONS}


def public_prediction(result):
    forecasts = []
    for item in result["forecasts"]:
        if item.get("months") not in PUBLIC_HORIZONS:
            continue
        if "horizon_group" in item:
            item = {**item, "horizon_group": "short" if item["months"] == 3 else "mid"}
        forecasts.append(item)
    explanation = result.get("explanation")
    if explanation:
        served = {item["months"] for item in forecasts}
        explanation = {**explanation, "horizons": [
            item for item in explanation.get("horizons", []) if item.get("months") in served
        ]}
    return {**result, "forecasts": forecasts, "explanation": explanation}


def public_rows(rows):
    """Filter both maps on cached responses too, without changing the cache."""
    result = []
    for row in rows:
        cleaned = row.copy()
        for key in ("returns", "sort_returns"):
            if key in row:
                cleaned[key] = {h: value for h, value in row[key].items() if h in _RETURN_KEYS}
        result.append(cleaned)
    return result
