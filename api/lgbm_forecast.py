from __future__ import annotations

import json
import sys
import time
import warnings
from pathlib import Path

# The production plan still uses only its first five forecast weeks.  The
# longer series also supports the nine-calendar-month expected-sale horizon on
# Design Suggestions (36 fixed report weeks; 40 Monday-Sunday weeks safely
# covers its final calendar chunk).
HORIZON_WEEKS = 40
_WEEK_LAGS = [1, 2, 4, 8, 12, 26, 52]
_WEEK_ROLL = [4, 8, 12]
_WEEK_STD = [4, 8]
_ACTIVE_WEEKS = 13
_DIRECT_HORIZON_WEEKS = 13
_DIRECT_TRAIN_WEEKS = 52
_DIRECT_N_ESTIMATORS_CAP = 700
_USE_FESTIVAL_FEATURES = True
MATURATION_DAYS = 7
_LAUNCH_WINDOW_DAYS = 20
# Feature groups from the 2026-11-23 model review (user-requested). Each is
# off until the walk-forward backtest (tools/backtest_report.py --set ...)
# shows it improves the published forecast.
_SEASONAL_FEATURES = False   # last year's change from the last observed week to the target week
_POST_EVENT_FEATURES = False  # days since the last sale / festival ended and its size, days to the next
_DROP_YEAR = False            # no "year" feature: trees can't extrapolate to a year they haven't seen
_TREND_FEATURES = False       # recent level (EWMA), 4- vs 12-week trend, recent share of zero weeks
_CATEGORY_FEATURES = False    # the Sub Category's recent trend and the Style's share of it
_CHANNEL_FEATURES = False     # each Style's marketplace mix x which marketplaces have a sale that week
_COLD_START_BLEND = True      # blend young Styles with similar designs' sales curves
# Last year's sales for the TARGET week (target - 52 weeks, and the 51-53 week
# mean). lag_52 is read at the forecast origin, so in the direct model at
# horizon h it is 51+h weeks before the target, not the same week last year.
_LY_TARGET_FEATURES = False
# 2026-11-24 audit switches (design model).
_SERVE_ALIGNED = False      # weekly[0] = the first SERVED week (data._forecast_week_start), not 1-2 weeks earlier
_CAP_MODE = "fixed"         # "fixed" = cap learned on the first 70% of weeks | "off" | "trailing"
_PIT_FESTIVAL = False       # training rows' festival effects fitted on earlier sales only
_DIRECT_CV = False          # choose the direct model's settings on its own multi-week error
_DIRECT_BANDS = False       # one direct model per horizon band (1-4, 5-8, 9+)
_DUPATTA_FEATURES = False   # the master sheet's dupatta columns
_DROP_FEATURES: list = []   # feature names left out
_DIRECT_EXTRA_WEEKS = 2     # most weeks between the model's first week and the first served week
_EWM_ALPHA = 1 - 0.5 ** (1 / 4)   # 4-week half-life
# Marketplace of a sales channel / of a sale in the festival calendar ("... (Amazon)").
_PLATFORMS = ("AMAZON", "FLIPKART", "MYNTRA", "MEESHO", "NYKAA", "AJIO")
_EVENT_CAP_DAYS = 120

COL_QTY = "qty"
COL_STATUS = "order_status"
COL_ORDER_DATE = "order_date"
COL_SKU = "product_sku_code"
COL_DESIGN = "DESIGN_NO"
COL_LAUNCH_DATE = "LAUNCH_DATE"
TARGET = "sales_qty"
_ATTR_COLS = ["category_name", "brand_name", "channel_name"]
_MASTER_ATTR_COLS = {
    "sub_category": "SUB CATEGORY",
    "top_fabric": "TOP_Fabric",
    "top_embroidery": "Top Emboidery_Type",
    "neck_style": "NECK STYLE",
}


_DUPATTA_ATTR_COLS = {
    "dupatta_type": "Dupatta Type",
    "dupatta_color": "Dupatta_Color",
    "dupatta_fabric": "Dupatta_Fabric",
    "dupatta_embroidery": "Duptta Emboidery_Type",   # spelled as in the sheet
}


def _attach_master_attrs(static, design_col: str) -> None:
    import design_attributes
    lookup = {d: design_attributes.get_forecast_attrs(d) for d in static[design_col].unique()}
    cols = {**_MASTER_ATTR_COLS, **(_DUPATTA_ATTR_COLS if _DUPATTA_FEATURES else {})}
    for feat_name, src_col in cols.items():
        static[feat_name] = [lookup.get(d, {}).get(src_col, "UNKNOWN") for d in static[design_col]]


_TIER_FEATURE = "forecast_tier"
_TIER_UNKNOWN = "Unknown"


def _point_in_time_tier(panel, design_col: str):
    import pandas as pd
    import catalog_style
    hist = catalog_style.get_tier_history()
    if not hist:
        return pd.Series(_TIER_UNKNOWN, index=panel.index)
    hist_df = pd.DataFrame(hist).rename(columns={"name": design_col})
    hist_df["effectiveFrom"] = pd.to_datetime(hist_df["effectiveFrom"]).astype("datetime64[ns]")
    hist_df = hist_df.sort_values("effectiveFrom")

    left = panel[[design_col, "_week"]].reset_index().rename(columns={"index": "_orig_idx"})
    left["_week"] = left["_week"].astype("datetime64[ns]")
    left = left.sort_values("_week")
    merged = pd.merge_asof(
        left, hist_df[[design_col, "effectiveFrom", "tier"]],
        left_on="_week", right_on="effectiveFrom", by=design_col, direction="backward",
    )
    result = merged.set_index("_orig_idx")["tier"].reindex(panel.index)
    return result.fillna(_TIER_UNKNOWN)


def _attach_current_tier(static, design_col: str) -> None:
    import catalog_style
    current = catalog_style.get_current_tier_map()
    static[_TIER_FEATURE] = static[design_col].map(current).replace("", _TIER_UNKNOWN).fillna(_TIER_UNKNOWN)

_SOLD_NORM = {
    "delivered", "shipped", "in transit", "ready to ship", "ready for pickup",
    "packed", "new", "processing", "pending",
    "manifested", "out for delivery", "picked up", "reached at destination", "delayed",
}
_GROSS_SALE_NORM = {
    "delivered", "new", "rto delivered", "manifested", "out for delivery",
    "reverse closed", "return received", "cancelled return received", "shipped",
    "cancel init", "ready to ship", "in transit", "return init", "packed",
    "rto in transit", "reached at destination", "reverse delivered", "undelivered",
    "reverse in transit", "partial return received", "rto processing",
    "partial cancelled return received", "rto out for delivery", "return rejected",
    "pending", "reverse out for delivery", "reverse out for pickup", "delayed",
    "reverse cancelled", "picked up", "reverse not picked", "damaged",
    "rto undelivered", "reverse manifest", "processing",
    "lost", "misrouted", "out of delivery area",
    "reached at origin", "reverse picked up",
}

_OUTLIER_CAP_QUANTILE = 0.99


def _cap_non_festival_outliers(wk, id_col: str, week_col: str, target_col: str, fit_cutoff=None):
    import numpy as np
    import pandas as pd

    import festival

    uniq_weeks = wk[week_col].dropna().unique()
    fest_week = {w: festival.week_signal(pd.Timestamp(w).date())[1] is not None for w in uniq_weeks}
    is_fest = wk[week_col].map(fest_week)

    fit_rows = wk.loc[~is_fest] if fit_cutoff is None else wk.loc[~is_fest & (wk[week_col] <= fit_cutoff)]
    caps = fit_rows.groupby(id_col)[target_col].quantile(_OUTLIER_CAP_QUANTILE)
    cap_for_row = wk[id_col].map(caps)
    wk[target_col] = np.where(
        (~is_fest) & cap_for_row.notna() & (wk[target_col] > cap_for_row),
        cap_for_row,
        wk[target_col],
    )
    return wk


def _cap_trailing(wk, id_col: str, week_col: str, target_col: str):
    """Cap isolated spikes only: a non-festival week is limited to 3x the
    Style's own best of its previous 8 weeks (at least 20 units). The limit
    moves up with the Style, so steady growth is never cut."""
    import numpy as np
    import pandas as pd

    import festival
    wk = wk.sort_values([id_col, week_col])
    best = wk.groupby(id_col)[target_col].transform(lambda s: s.shift(1).rolling(8, min_periods=3).max())
    fest = wk[week_col].map({w: festival.week_signal(pd.Timestamp(w).date())[1] is not None
                             for w in wk[week_col].dropna().unique()})
    cap = np.maximum(3.0 * best, 20.0)
    wk[target_col] = np.where(~fest & best.notna() & (wk[target_col] > cap), cap, wk[target_col])
    return wk


def _pit_signals(weeks, daily_units) -> dict:
    """{week: (festival_mult, event)} with the event effects fitted only on
    sales before that week's month (none until there is enough history)."""
    import pandas as pd

    import festival
    eff_of: dict = {}
    out = {}
    for w in weeks:
        w = pd.Timestamp(w)
        month = w.replace(day=1)
        if month not in eff_of:
            hist = daily_units[daily_units.index < month]
            eff_of[month] = (festival.fit_effects(hist) if len(hist) > 60 else None) or {}
        facs = [festival.factor_with(eff_of[month], (w + pd.Timedelta(days=i)).date()) for i in range(7)]
        names = [e for _m, e in facs if e]
        out[w] = (sum(m for m, _e in facs) / 7, max(set(names), key=names.count) if names else None)
    return out


def _season_context(wk, category_of: dict, id_col: str) -> dict:
    """Weekly unit totals, company-wide and per category, for the seasonal
    features (from the uncapped weekly sales)."""
    w = wk[[id_col, "_week", TARGET]].copy()
    w["_cat"] = w[id_col].map(category_of).fillna("UNKNOWN").astype(str)
    total = w.groupby("_week")[TARGET].sum()
    by_cat = w.groupby(["_cat", "_week"])[TARGET].sum()
    return {"all": {_ts(k): float(v) for k, v in total.items()},
            "cat": {(c, _ts(k)): float(v) for (c, k), v in by_cat.items()}}


def _ts(x):
    import pandas as pd
    return pd.Timestamp(x)


def _season_ratio(lookup, target, last_obs) -> float:
    """Last year's sales in the target week over last year's average of the
    4 weeks up to the last observed week: how much the season moved from
    "now" to the target week a year ago. Uses history only (target - 52
    weeks is before the last observed week for any horizon up to 13 weeks)."""
    import pandas as pd
    year, week = pd.Timedelta(weeks=52), pd.Timedelta(weeks=1)
    ly = lookup(target - year)
    base = [v for k in range(4) if (v := lookup(last_obs - year - k * week)) is not None]
    if ly is None or not base:
        return float("nan")
    mean = sum(base) / len(base)
    return ly / mean if mean > 0 else float("nan")


def _event_timing(week_start) -> tuple[int, float, int]:
    """(days since the last uplift event ended, that event's multiplier, days
    to the next one's start; 0 inside one) for the week starting ``week_start``."""
    import festival
    d = week_start.date() if hasattr(week_start, "date") else week_start
    since, mult, to_next = _EVENT_CAP_DAYS, 1.0, _EVENT_CAP_DAYS
    for _n, start, end, m in festival._uplift_windows():
        if end < d and (d - end).days < since:
            since, mult = (d - end).days, m
        if start <= d <= end:
            to_next = 0
        elif start > d:
            to_next = min(to_next, (start - d).days)
    return since, mult, to_next


def _add_target_features(frame, offset: int, ctx: dict | None) -> None:
    """Seasonal and post-event features of each row's TARGET week
    (``frame["_week"]``), whose last observed week is ``offset + 1`` weeks
    before it: 0 for the one-step model, the horizon minus 1 for the direct
    model. Known in advance - calendar and last year's sales only."""
    import numpy as np
    import pandas as pd
    tgt = pd.to_datetime(frame["_week"])
    if _SEASONAL_FEATURES and ctx is not None:
        last = tgt - pd.Timedelta(weeks=offset + 1)
        cats = frame["category_name"].astype(str) if "category_name" in frame else pd.Series("UNKNOWN", index=frame.index)
        pairs = {(t, l): _season_ratio(ctx["all"].get, t, l) for t, l in set(zip(tgt, last))}
        triples = {(c, t, l): _season_ratio(lambda w, c=c: ctx["cat"].get((c, w)), t, l)
                   for c, t, l in set(zip(cats, tgt, last))}
        frame["season_ratio_all"] = np.array([pairs[(t, l)] for t, l in zip(tgt, last)], dtype="float64")
        frame["season_ratio_cat"] = np.array([triples[(c, t, l)] for c, t, l in zip(cats, tgt, last)], dtype="float64")
        ratio = frame["season_ratio_cat"].fillna(frame["season_ratio_all"]).fillna(1.0)
        frame["season_expected"] = frame["rolling_mean_4"] * ratio
    if _POST_EVENT_FEATURES:
        timing = {t: _event_timing(t) for t in set(tgt)}
        frame["days_since_event"] = np.array([timing[t][0] for t in tgt], dtype="int32")
        frame["last_event_mult"] = np.array([timing[t][1] for t in tgt], dtype="float64")
        frame["days_to_next_event"] = np.array([timing[t][2] for t in tgt], dtype="int32")


def _platform_of(channel: str) -> str:
    c = str(channel).upper()
    if "WISHLINK" in c:
        return "AMAZON"
    return next((p for p in _PLATFORMS if p in c), "OTHER")


def _platform_event_mult(week_start) -> dict[str, float]:
    """{marketplace: the biggest uplift of its own sales overlapping the week}
    plus "ALL" for festivals / sales not tied to one marketplace."""
    from datetime import timedelta
    import festival
    d = week_start.date() if hasattr(week_start, "date") else week_start
    end = d + timedelta(days=6)
    out: dict[str, float] = {}
    for name, start, stop, m in festival._uplift_windows():
        if start > end or stop < d:
            continue
        tag = name.rsplit("(", 1)[-1].rstrip(")").strip().upper() if "(" in name else ""
        key = tag if tag in _PLATFORMS else "ALL"
        out[key] = max(out.get(key, 1.0), m)
    return out


def _add_channel_features(frame, shares: dict) -> None:
    """``channel_event_mult``: the uplift a Style can expect from the
    marketplace sales running in the target week, weighted by its own
    marketplace mix (``shares`` {Style: {marketplace: share}}); a festival not
    tied to one marketplace counts for every Style in full."""
    import numpy as np
    import pandas as pd
    tgt = pd.to_datetime(frame["_week"])
    ev = {t: _platform_event_mult(t) for t in set(tgt)}
    ids = frame[COL_DESIGN].astype(str) if COL_DESIGN in frame else frame["_id"].astype(str)
    vals = []
    for d, t in zip(ids, tgt):
        e = ev[t]
        mix = shares.get(d, {})
        vals.append(sum(sh * (e.get(p, 1.0) - 1.0) for p, sh in mix.items()) + (e.get("ALL", 1.0) - 1.0) + 1.0)
    frame["channel_event_mult"] = np.array(vals, dtype="float64")


def _extra_feature_cols() -> list[str]:
    cols = []
    if _CATEGORY_FEATURES:
        cols += ["subcat_trend", "subcat_share"]
    if _CHANNEL_FEATURES:
        cols += ["channel_event_mult"]
    if _SEASONAL_FEATURES:
        cols += ["season_ratio_all", "season_ratio_cat", "season_expected"]
    if _POST_EVENT_FEATURES:
        cols += ["days_since_event", "last_event_mult", "days_to_next_event"]
    if _TREND_FEATURES:
        cols += ["ewm_level", "trend_4_12", "zero_ratio_8"]
    if _LY_TARGET_FEATURES:
        cols += ["ly_target", "ly_target_3wk"]
    return cols


def _ly_from_shifts(frame, offset: int) -> None:
    """ly_target / ly_target_3wk for rows whose target week is ``offset``
    weeks after the row's own week, from the panel's _ly_s<k> columns
    (sales k weeks before the row's week)."""
    import pandas as pd
    s = lambda k: frame[f"_ly_s{k - offset}"]  # noqa: E731
    frame["ly_target"] = s(52)
    frame["ly_target_3wk"] = pd.concat([s(51), s(52), s(53)], axis=1).mean(axis=1)


def _ly_from_history(Hm, step_back: int):
    """(ly_target, ly_target_3wk) from history matrix ``Hm`` (newest last),
    where the target week minus 52 weeks is column ``-step_back``."""
    import numpy as np
    cols = [Hm[:, -(step_back + d)] if step_back + d >= 1 else np.full(Hm.shape[0], np.nan) for d in (-1, 0, 1)]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        return cols[1], np.nanmean(np.vstack(cols), axis=0)


def _trend_from_history(H, ewm_state, rolling_mean_4, rolling_mean_12) -> dict:
    """The trend features for forecast rows, from the weekly history matrix
    ``H`` (ids x weeks, newest last) and each id's EWMA level."""
    import numpy as np
    sl = H[:, -8:]
    cnt = np.sum(~np.isnan(sl), axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        zero = np.where(cnt > 0, np.sum(sl == 0, axis=1) / np.where(cnt > 0, cnt, 1), np.nan)
        trend = np.where(np.nan_to_num(rolling_mean_12) > 0, rolling_mean_4 / rolling_mean_12, np.nan)
    return {"ewm_level": ewm_state, "trend_4_12": trend, "zero_ratio_8": zero}


_LGBM_PARAMS = {
    "objective": "tweedie",
    "tweedie_variance_power": 1.3,
    "n_estimators": 3000,
    "learning_rate": 0.04,
    "max_depth": 8,
    "num_leaves": 31,
    "min_child_samples": 15,
    "subsample": 0.8,
    "subsample_freq": 1,
    "colsample_bytree": 0.8,
    "reg_alpha": 0.1,
    "reg_lambda": 1.0,
    "n_jobs": -1,
    "random_state": 42,
    "verbose": -1,
}

_VAL_FRAC = 0.15
_TEST_FRAC = 0.15
_GRID_N_ESTIMATORS = 3000
_GRID_LEARNING_RATE = 0.04
_GRID_EARLY_STOP = 50
_CV_FOLDS = 3
_RECENCY_HALFLIFE_WEEKS = 26
_LGBM_GRID = [
    {"max_depth": 8, "num_leaves": 31, "min_child_samples": 30, "reg_alpha": 1.0, "reg_lambda": 5.0,
     "subsample": 0.7, "colsample_bytree": 0.7, "tweedie_variance_power": 1.3},
    {"max_depth": 5, "num_leaves": 63, "min_child_samples": 30, "reg_alpha": 2.0, "reg_lambda": 8.0,
     "subsample": 0.6, "colsample_bytree": 0.6, "tweedie_variance_power": 1.1},
    {"max_depth": -1, "num_leaves": 63, "min_child_samples": 20, "reg_alpha": 0.5, "reg_lambda": 3.0,
     "subsample": 0.8, "colsample_bytree": 0.8, "tweedie_variance_power": 1.3}, 
]

_CACHE_DIR = Path(__file__).resolve().parent / ".cache"
# v50 / d37 (2026-10-19): promo_discount / promotion_flag removed from both
# models' features - they are known only after the week (summed discounts of
# that week's orders) and are always 0 when forecasting, so production
# predicted every future week as "no promotion" (measured on the training
# panel with promo = 0 as in production: SKU WAPE 68.6% -> 53.8% without
# them, bias -59% -> -20%; style 47.2% -> 43.1%, bias -32% -> -14%).
_CACHE_VERSION = "v51"


def _cache_file(snapshot: str) -> Path:
    return _CACHE_DIR / f"lgbm_forecasts_{_CACHE_VERSION}_{snapshot}.json"


def load_cache(snapshot: str) -> dict | None:
    path = _cache_file(snapshot)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def save_cache(snapshot: str, forecasts: dict) -> None:
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _cache_file(snapshot).write_text(json.dumps(forecasts))


# d39: direct weeks 1-13 style forecasts replace recursive predictions for
# the active three-month planning horizon.
_DESIGN_CACHE_VERSION = "d39"


def _design_cache_file(snapshot: str) -> Path:
    return _CACHE_DIR / f"lgbm_design_forecasts_{_DESIGN_CACHE_VERSION}_{snapshot}.json"


def load_design_cache(snapshot: str) -> dict | None:
    path = _design_cache_file(snapshot)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def save_design_cache(snapshot: str, forecasts: dict) -> None:
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _design_cache_file(snapshot).write_text(json.dumps(forecasts))


def latest_cached_file(kind: str, on_or_before: str) -> tuple[str, Path, bool] | None:
    """(snapshot ISO, path, is_current_version) of the newest saved forecast
    for ``kind`` ("sku" or "design") with snapshot <=
    ``on_or_before``, across every cache version (the on-disk schema is the
    same) - the current version wins a same-date tie. None if nothing is
    saved. Lets data.py keep serving the last trained model while a new
    snapshot's (or a new version's) model trains, instead of dropping to
    naive."""
    file_of = {"sku": _cache_file, "design": _design_cache_file}[kind]
    current = file_of("").name[: -len("_.json")]            # e.g. "lgbm_forecasts_v48"
    family = current.rstrip("0123456789")                    # e.g. "lgbm_forecasts_v"
    best: tuple[str, bool, int, Path] | None = None
    for f in _CACHE_DIR.glob(f"{family}*_*.json"):
        version, _, snap = f.stem.rpartition("_")
        if not version[len(family):].isdigit() or len(snap) != 10 or snap > on_or_before:
            continue
        key = (snap, version == current, int(version[len(family):]), f)
        if best is None or key[:3] > best[:3]:
            best = key
    return (best[0], best[3], best[1]) if best else None


def _wape(y_true, y_pred) -> float:
    import numpy as np
    y_true = np.asarray(y_true, dtype="float64")
    y_pred = np.asarray(y_pred, dtype="float64")
    denom = np.abs(y_true).sum()
    return float(np.abs(y_true - y_pred).sum() / denom * 100) if denom > 0 else 0.0


def _fetch_launch_dates():
    import pandas as pd

    try:
        import live_source
        master = live_source.fetch_erp_view(live_source.VIEW_MASTER)
        if master.empty or "DESIGN_NO" not in master.columns:
            return {}
        dt = pd.to_datetime(master.get("LAUNCH_DATE"), errors="coerce")
        out: dict = {}
        for dn, d in zip(master["DESIGN_NO"].astype(str), dt):
            if pd.isna(d) or d < pd.Timestamp("2015-01-01"):
                continue
            if dn not in out or d < out[dn]:
                out[dn] = d
        return out
    except Exception as exc:
        print(f"[lgbm_forecast] launch-date fetch failed: {exc!r}", file=sys.stderr)
        return {}


def _recency_weights(weeks):
    import numpy as np
    import pandas as pd

    weeks = pd.Series(weeks)
    ref = weeks.max()
    age_weeks = (ref - weeks).dt.days / 7.0
    return np.power(0.5, age_weeks.clip(lower=0) / _RECENCY_HALFLIFE_WEEKS).to_numpy()


def _rolling_folds(weeks_sorted, n_folds: int, val_frac: float, test_frac: float):
    n = len(weeks_sorted)
    if n < 4:
        train_end = max(1, int(n * (1 - val_frac - test_frac)))
        valid_end = max(train_end, int(n * (1 - test_frac)))
        return [(weeks_sorted[:train_end], weeks_sorted[train_end:valid_end])]

    cv_end = max(1, int(n * (1 - test_frac)))
    val_span = max(1, int(n * val_frac))
    folds = []
    for i in range(n_folds):
        v_end = cv_end - (n_folds - 1 - i) * val_span
        v_start = v_end - val_span
        if v_start <= 0 or v_end <= v_start:
            continue
        folds.append((weeks_sorted[:v_start], weeks_sorted[v_start:v_end]))
    if not folds:
        train_end = max(1, int(n * (1 - val_frac - test_frac)))
        valid_end = max(train_end, cv_end)
        folds = [(weeks_sorted[:train_end], weeks_sorted[train_end:valid_end])]
    return folds


def _train_select_and_refit(panel, feature_cols, target_col, weeks_sorted, test_weeks, log_prefix=""):
    import numpy as np
    import lightgbm as lgb

    _t0 = time.time()
    folds = _rolling_folds(weeks_sorted, _CV_FOLDS, _VAL_FRAC, _TEST_FRAC)
    train_weeks, valid_weeks = folds[-1]

    def _rows(weeks):
        m = panel["_week"].isin(weeks)
        return panel.loc[m, feature_cols], panel.loc[m, target_col]

    X_train, y_train = _rows(train_weeks)
    X_valid, y_valid = _rows(valid_weeks)
    X_test, y_test = _rows(test_weeks)
    has_valid, has_test = len(X_valid) > 0, len(X_test) > 0

    if not has_valid:
        print(f"[lgbm_forecast]{log_prefix} only {len(weeks_sorted)} distinct weeks — skipping "
              f"grid search, using a single fixed-param LightGBM fit", file=sys.stderr)
        final_lgbm = lgb.LGBMRegressor(**_LGBM_PARAMS)
        final_lgbm.fit(panel[feature_cols], panel[target_col])
        return (lambda X: final_lgbm.predict(X)), final_lgbm

    def _cv_lgbm(params):
        wapes, iters = [], []
        for f_train, f_valid in folds:
            Xtr, ytr = _rows(f_train)
            Xva, yva = _rows(f_valid)
            if len(Xtr) == 0 or len(Xva) == 0:
                continue
            m = lgb.LGBMRegressor(
                objective="tweedie", n_estimators=_GRID_N_ESTIMATORS,
                learning_rate=_GRID_LEARNING_RATE, subsample_freq=1,
                random_state=42, verbose=-1, n_jobs=-1, **params,
            )
            m.fit(Xtr, ytr, sample_weight=_recency_weights(panel.loc[panel["_week"].isin(f_train), "_week"]),
                  eval_set=[(Xva, yva)], eval_metric="mae",
                  callbacks=[lgb.early_stopping(_GRID_EARLY_STOP, verbose=False)])
            wapes.append(_wape(yva, m.predict(Xva)))
            iters.append(getattr(m, "best_iteration_", None) or _GRID_N_ESTIMATORS)
        return (float(np.mean(wapes)) if wapes else float("inf"),
                int(np.median(iters)) if iters else _GRID_N_ESTIMATORS)

    lgbm_search = []
    for p in _LGBM_GRID:
        wape, it = _cv_lgbm(p)
        lgbm_search.append({"params": p, "cv_wape": wape, "cv_iter": it})
    best_lgbm_cfg = min(lgbm_search, key=lambda r: r["cv_wape"])

    print(f"[lgbm_forecast]{log_prefix} CV grid search done in {time.time() - _t0:.0f}s over "
          f"{len(folds)} fold(s) | best_lgbm={best_lgbm_cfg['params']} "
          f"(cv_wape={best_lgbm_cfg['cv_wape']:.2f})", file=sys.stderr)

    sw_train = _recency_weights(panel.loc[X_train.index, "_week"])
    m_lgbm = lgb.LGBMRegressor(
        objective="tweedie", n_estimators=_GRID_N_ESTIMATORS,
        learning_rate=_GRID_LEARNING_RATE, subsample_freq=1,
        random_state=42, verbose=-1, n_jobs=-1, **best_lgbm_cfg["params"],
    )
    m_lgbm.fit(X_train, y_train, sample_weight=sw_train, eval_set=[(X_valid, y_valid)], eval_metric="mae",
               callbacks=[lgb.early_stopping(_GRID_EARLY_STOP, verbose=False)])

    pred_valid = m_lgbm.predict(X_valid)
    pred_test = m_lgbm.predict(X_test) if has_test else np.array([])
    print(f"[lgbm_forecast]{log_prefix} lightgbm valid_wape={_wape(y_valid, pred_valid):.2f} "
          f"test_wape={(_wape(y_test, pred_test) if has_test else float('nan')):.2f}", file=sys.stderr)

    try:
        from sklearn.metrics import r2_score, mean_absolute_error, mean_squared_error
        _diag = {
            split: {"r2": round(float(r2_score(y_true, pred)), 3),
                    "mae": round(float(mean_absolute_error(y_true, pred)), 3),
                    "rmse": round(float(np.sqrt(mean_squared_error(y_true, pred))), 3)}
            for split, y_true, pred, ok in (
                ("valid", y_valid, pred_valid, has_valid),
                ("test", y_test, pred_test, has_test),
            ) if ok
        }
        print(f"[lgbm_forecast]{log_prefix} diagnostics (lightgbm): {_diag}", file=sys.stderr)
    except Exception as exc:
        print(f"[lgbm_forecast]{log_prefix} diagnostics logging failed: {exc!r}", file=sys.stderr)

    full_rows, train_rows = len(panel), len(X_train)

    def _scaled_iters(cv_iter):
        if not cv_iter or train_rows <= 0:
            return _GRID_N_ESTIMATORS
        return max(1, min(_GRID_N_ESTIMATORS, int(cv_iter * (full_rows / train_rows))))

    final_lgbm = lgb.LGBMRegressor(
        objective="tweedie", n_estimators=_scaled_iters(best_lgbm_cfg["cv_iter"]),
        learning_rate=_GRID_LEARNING_RATE, subsample_freq=1,
        random_state=42, verbose=-1, n_jobs=-1, **best_lgbm_cfg["params"],
    )
    final_lgbm.fit(panel[feature_cols], panel[target_col], sample_weight=_recency_weights(panel["_week"]))

    print(f"[lgbm_forecast]{log_prefix} training total {time.time() - _t0:.0f}s", file=sys.stderr)
    return final_lgbm.predict, final_lgbm


def _direct_steps() -> int:
    """How many weeks past the last observed one the direct model covers."""
    return _DIRECT_HORIZON_WEEKS + (_DIRECT_EXTRA_WEEKS if _SERVE_ALIGNED else 0)


class _BandedModel:
    """One direct model per horizon band behind a single predict()."""

    def __init__(self, models):
        self.models = models   # [(first step, last step, model)]

    def predict(self, X):
        import numpy as np
        out = np.zeros(len(X))
        steps = X["horizon_step"].to_numpy()
        for lo, hi, m in self.models:
            mask = (steps >= lo) & (steps <= hi)
            if mask.any():
                out[mask] = m.predict(X[mask])
        return out


def _best_direct_params(train, features, params: dict) -> dict:
    """The _LGBM_GRID entry and tree count with the lowest error on the
    newest 8 target weeks, trained only on rows with an earlier target."""
    import lightgbm as lgb
    import pandas as pd

    cut = train["_week"].max() - pd.Timedelta(weeks=8)
    tr, va = train[train["_week"] <= cut], train[train["_week"] > cut]
    if tr.empty or va.empty:
        return params
    best, best_err = params, float("inf")
    for g in _LGBM_GRID:
        m = lgb.LGBMRegressor(**{**params, **g, "n_estimators": 600})
        m.fit(tr[features], tr["_direct_target"], sample_weight=_recency_weights(tr["_week"]))
        for n in (150, 300, 600):
            err = _wape(va["_direct_target"], m.predict(va[features], num_iteration=n))
            if err < best_err:
                best, best_err = {**params, **g, "n_estimators": n}, err
    return best


def _fit_direct_horizon_model(panel, id_col: str, target_col: str, feature_cols, cat_cols, final_lgbm,
                              season_ctx: dict | None = None, channel_shares: dict | None = None):
    """Fit one pooled *direct* multi-horizon model for weeks 1..13.

    The older recursive loop feeds a prediction back as the next week's lag.
    That is economical but causes the error at week 1 to compound through a
    three-month plan.  Here each row represents the state known at an origin
    week and labels demand at a specific future horizon.  Target-week calendar
    and festival features are replaced with what was knowable for that future
    week; lag/trend features remain at the origin, so no future sales leak in.
    """
    import numpy as np
    import pandas as pd
    import lightgbm as lgb

    if panel.empty:
        return None, [], {}
    gmax = panel["_week"].max()
    train_start = gmax - pd.Timedelta(weeks=_DIRECT_TRAIN_WEEKS + _DIRECT_HORIZON_WEEKS)
    base_panel = panel.loc[panel["_week"] >= train_start].copy()
    if base_panel.empty:
        return None, [], {}

    import festival
    samples = []
    grouped_target = base_panel.groupby(id_col)[target_col]
    for step in range(1, _direct_steps() + 1):
        offset = step - 1
        frame = base_panel.copy()
        frame["_direct_target"] = grouped_target.shift(-offset)
        frame["_week"] = frame["_week"] + pd.Timedelta(weeks=offset)
        frame = frame.dropna(subset=["_direct_target"])
        if frame.empty:
            continue

        target_week = pd.to_datetime(frame["_week"])
        frame["weekofyear"] = target_week.dt.isocalendar().week.astype("int16")
        frame["month"] = target_week.dt.month.astype("int16")
        frame["quarter"] = target_week.dt.quarter.astype("int16")
        frame["year"] = target_week.dt.year.astype("int32")
        frame["day_of_year"] = target_week.dt.dayofyear.astype("int16")
        frame["is_month_start"] = target_week.dt.is_month_start.astype("int8")
        frame["is_month_end"] = target_week.dt.is_month_end.astype("int8")
        frame["is_quarter_start"] = target_week.dt.is_quarter_start.astype("int8")
        frame["is_quarter_end"] = target_week.dt.is_quarter_end.astype("int8")
        if _USE_FESTIVAL_FEATURES:
            sig = {w: festival.week_signal(pd.Timestamp(w).date()) for w in target_week.drop_duplicates()}
            if _PIT_FESTIVAL:
                # Every training target is an observed week: reuse the panel's point-in-time signal.
                obs = panel.drop_duplicates("_week").set_index("_week")
                sig = {w: ((obs.at[w, "festival_mult"],
                            None if obs.at[w, "festival_event"] == "None" else obs.at[w, "festival_event"], s[2])
                           if w in obs.index else s) for w, s in sig.items()}
            # These may have category dtype in the source panel; turn them
            # into objects before assigning previously unseen future events.
            for c in ("festival_event", "category_festival"):
                if c in frame:
                    frame[c] = frame[c].astype(object)
            frame["festival_mult"] = target_week.map(lambda w: sig[w][0]).astype("float64")
            frame["festival_event"] = target_week.map(lambda w: sig[w][1] or "None").astype(object)
            frame["days_to_festival_peak"] = target_week.map(lambda w: sig[w][2]).astype("int32")
            frame["is_festival"] = (frame["festival_mult"] > 1.0).astype("int8")
            cat = frame["category_name"].astype(str) if "category_name" in frame else "UNKNOWN"
            frame["category_festival"] = cat + "_" + frame["festival_event"].astype(str)
        # Product age is deterministic at the target date.  Its original
        # value is at the one-week-ahead feature row, hence the extra offset.
        if "product_age_weeks" in frame:
            frame["product_age_weeks"] = (frame["product_age_weeks"] + offset).astype("int32")
        _add_target_features(frame, offset, season_ctx)
        if _LY_TARGET_FEATURES:
            _ly_from_shifts(frame, offset)
        if channel_shares is not None:
            _add_channel_features(frame, channel_shares)
        frame["horizon_step"] = np.int16(step)
        samples.append(frame[feature_cols + ["horizon_step", "_week", "_direct_target"]])

    if not samples:
        return None, [], {}
    train = pd.concat(samples, ignore_index=True)
    direct_features = list(feature_cols) + ["horizon_step"]
    for c in cat_cols:
        if c in train.columns:
            train[c] = train[c].astype("category")
    direct_cat_dtypes = {c: train[c].dtype for c in cat_cols if c in train.columns}
    params = final_lgbm.get_params(deep=False).copy()
    params["objective"] = "tweedie"
    params["n_estimators"] = max(50, min(_DIRECT_N_ESTIMATORS_CAP, int(params.get("n_estimators", 300))))
    params["verbose"] = -1
    params["n_jobs"] = -1
    if _DIRECT_CV:
        params = _best_direct_params(train, direct_features, params)

    def _fit(rows):
        m = lgb.LGBMRegressor(**params)
        m.fit(rows[direct_features], rows["_direct_target"], sample_weight=_recency_weights(rows["_week"]))
        return m

    if _DIRECT_BANDS:
        direct = _BandedModel([(lo, hi, _fit(train[train["horizon_step"].between(lo, hi)]))
                               for lo, hi in ((1, 4), (5, 8), (9, _direct_steps()))])
    else:
        direct = _fit(train)
    print(f"[lgbm_forecast][direct] fitted {len(train):,} origin-horizon rows "
          f"for weeks 1-{_DIRECT_HORIZON_WEEKS}", file=sys.stderr)
    return direct, direct_features, direct_cat_dtypes


def compute(df_full, through=None) -> dict:
    import numpy as np
    import pandas as pd
    import lightgbm as lgb

    id_col = COL_SKU
    clean = df_full.dropna(subset=[id_col]).copy()
    clean[id_col] = clean[id_col].astype(str).str.strip().str.upper()
    clean[COL_ORDER_DATE] = pd.to_datetime(clean[COL_ORDER_DATE], errors="coerce")
    clean = clean.dropna(subset=[COL_ORDER_DATE])
    clean = clean[clean[COL_ORDER_DATE] <= pd.Timestamp.today().normalize()]
    if through is not None:   # completed report weeks only (data._forecast_through())
        clean = clean[clean[COL_ORDER_DATE] < pd.Timestamp(through) + pd.Timedelta(days=1)]
    clean = clean.drop_duplicates()
    for c in _ATTR_COLS:
        if c in clean.columns:
            clean[c] = clean[c].astype(str).str.strip().str.upper()
    status_norm = clean[COL_STATUS].astype(str).str.strip().str.lower().str.replace(r"\s+", " ", regex=True)
    qty = pd.to_numeric(clean[COL_QTY], errors="coerce").fillna(0)
    clean[TARGET] = np.where(status_norm.isin(_GROSS_SALE_NORM), qty, 0.0).astype("float64")
    clean["promo_discount"] = pd.to_numeric(clean.get("promo_discount"), errors="coerce").fillna(0.0) \
        if "promo_discount" in clean.columns else 0.0

    _od = clean[COL_ORDER_DATE]
    clean["_week"] = _od - pd.to_timedelta(_od.dt.weekday, unit="D")
    wk = (
        clean.groupby([id_col, "_week"], as_index=False)
        .agg(**{TARGET: (TARGET, "sum"), "promo_discount": ("promo_discount", "sum")})
    )
    if wk.empty:
        return {}
    _true_last_date = clean[COL_ORDER_DATE].max()
    if pd.notna(_true_last_date):
        _maturity_cutoff = _true_last_date - pd.Timedelta(days=MATURATION_DAYS)
        wk = wk[wk["_week"] + pd.Timedelta(days=6) <= _maturity_cutoff]
        if wk.empty:
            return {}
    _cap_all_weeks = pd.date_range(wk["_week"].min(), wk["_week"].max(), freq="W-MON")
    _cap_train_end = max(1, int(len(_cap_all_weeks) * (1 - _VAL_FRAC - _TEST_FRAC)))
    _cap_fit_cutoff = _cap_all_weeks[_cap_train_end - 1]
    wk = _cap_non_festival_outliers(wk, id_col, "_week", TARGET, fit_cutoff=_cap_fit_cutoff)

    def _mode(s):
        m = s.dropna()
        return m.mode().iloc[0] if not m.mode().empty else "UNKNOWN"

    agg = {c: _mode for c in _ATTR_COLS if c in clean.columns}
    static = clean.loc[clean[id_col].notna()].groupby(id_col).agg(agg).reset_index()
    for c in _ATTR_COLS:
        if c not in static.columns:
            static[c] = "UNKNOWN"
        static[c] = static[c].fillna("UNKNOWN")

    design_of = clean.groupby(id_col)[COL_DESIGN].first().astype(str)
    static["design_no"] = static[id_col].map(design_of).fillna("UNKNOWN")
    def _size_of(row):
        sku, dn = str(row[id_col]), str(row["design_no"])
        return sku[len(dn):].lstrip("-") if sku.upper().startswith(dn.upper()) else "UNKNOWN"
    static["size"] = static.apply(_size_of, axis=1).replace("", "UNKNOWN")
    _attach_master_attrs(static, "design_no")
    _attach_current_tier(static, "design_no")

    first_week = wk.groupby(id_col)["_week"].min()
    launch_map = _fetch_launch_dates()
    static["_launch"] = static["design_no"].map(launch_map)
    static["_first_week"] = static[id_col].map(first_week)
    # to_datetime: an empty launch_map (ERP master unavailable) leaves an
    # object column under pandas 3, which breaks the .dt arithmetic below.
    static["_launch"] = pd.to_datetime(static["_launch"].fillna(static["_first_week"]))

    _lwo = wk[[id_col, "_week", TARGET]].merge(static[[id_col, "_launch"]], on=id_col, how="left")
    _lwo = _lwo.dropna(subset=["_launch"])
    _lwo["_dal"] = (_lwo["_week"] - _lwo["_launch"]).dt.days
    _lwo = _lwo[(_lwo["_dal"] >= 0) & (_lwo["_dal"] < _LAUNCH_WINDOW_DAYS)]
    _launch_units = _lwo.groupby(id_col)[TARGET].sum()
    _launch_days = _lwo.groupby(id_col)["_week"].count() * 7
    static["launch_drr"] = static[id_col].map(_launch_units / _launch_days.clip(lower=1)).fillna(0.0).astype("float64")

    gmax = wk["_week"].max()
    starts = wk.groupby(id_col)["_week"].min().reset_index(name="_start")
    starts["_w"] = starts["_start"].apply(lambda s: pd.date_range(s, gmax, freq="W-MON"))
    grid = starts.explode("_w")[[id_col, "_w"]].rename(columns={"_w": "_week"})
    panel = grid.merge(wk, on=[id_col, "_week"], how="left").sort_values([id_col, "_week"])
    panel[TARGET] = panel[TARGET].fillna(0.0)
    panel["promo_discount"] = panel["promo_discount"].fillna(0.0)
    panel = panel[panel["_week"].notna()].reset_index(drop=True)

    _cut = gmax - pd.Timedelta(weeks=12)
    _rec = wk[wk["_week"] > _cut].copy()
    _rec["_d"] = _rec[id_col].map(design_of)
    _design_weeks = _rec.dropna(subset=["_d"]).groupby(["_d", "_week"])[TARGET].sum()
    _dlevel = _design_weeks.groupby(level=0).median()
    static["design_level"] = static[id_col].map(design_of.map(_dlevel)).fillna(0.0).astype("float64")
    try:
        import similar_design
        sim_level = similar_design.borrow_design_level(_dlevel)
        static["similar_design_level"] = static[id_col].map(design_of.map(sim_level)).fillna(0.0).astype("float64")
    except Exception as exc:
        print(f"[lgbm_forecast] similar_design borrowing failed: {exc!r}", file=sys.stderr)
        static["similar_design_level"] = 0.0

    try:
        _sim_train_start = _cap_fit_cutoff - pd.Timedelta(weeks=12)
        _rec_train = wk[(wk["_week"] > _sim_train_start) & (wk["_week"] <= _cap_fit_cutoff)].copy()
        _rec_train["_d"] = _rec_train[id_col].map(design_of)
        _dlevel_train = (
            _rec_train.dropna(subset=["_d"]).groupby(["_d", "_week"])[TARGET].sum().groupby(level=0).median()
        )
        sim_level_train = similar_design.borrow_design_level(_dlevel_train)
        static["_similar_design_level_train"] = (
            static[id_col].map(design_of.map(sim_level_train)).fillna(0.0).astype("float64")
        )
    except Exception as exc:
        print(f"[lgbm_forecast] train-region similar_design borrowing failed: {exc!r}", file=sys.stderr)
        static["_similar_design_level_train"] = static["similar_design_level"]

    _design_weekly = (
        wk.assign(_d=wk[id_col].map(design_of)).dropna(subset=["_d"])
          .groupby(["_d", "_week"], as_index=False)[TARGET].sum()
          .sort_values(["_d", "_week"])
    )
    _design_weekly["_design_level_pit"] = (
        _design_weekly.groupby("_d")[TARGET]
        .transform(lambda s: s.shift(1).rolling(12, min_periods=1).median())
    )

    g = panel.groupby(id_col)[TARGET]
    for L in _WEEK_LAGS:
        panel[f"lag_{L}"] = g.shift(L)
    sh = panel.groupby(id_col)[TARGET].shift(1)
    gg = sh.groupby(panel[id_col])
    for w in _WEEK_ROLL:
        panel[f"rolling_mean_{w}"] = gg.rolling(w, min_periods=1).mean().reset_index(level=0, drop=True)
    for w in _WEEK_STD:
        panel[f"rolling_std_{w}"] = gg.rolling(w, min_periods=2).std().reset_index(level=0, drop=True)
    panel["rolling_max_4"] = gg.rolling(4, min_periods=1).max().reset_index(level=0, drop=True)
    panel["rolling_min_4"] = gg.rolling(4, min_periods=1).min().reset_index(level=0, drop=True)
    panel["sales_diff_1"] = panel["lag_1"] - panel["lag_2"]
    panel["sales_growth_pct"] = np.where(
        panel["lag_2"].fillna(0) == 0, 0.0,
        (panel["lag_1"] - panel["lag_2"]) / panel["lag_2"])
    panel["rolling_mean_ratio"] = np.where(
        panel["rolling_mean_4"].fillna(0) == 0, 0.0,
        panel["lag_1"] / panel["rolling_mean_4"])
    panel["trend_vs_avg"] = panel["lag_1"] - panel["rolling_mean_4"]
    panel["coefficient_variation"] = np.where(
        panel["rolling_mean_4"].fillna(0) == 0, 0.0,
        panel["rolling_std_4"] / panel["rolling_mean_4"])
    panel["avg_weekly_sales"] = g.transform(lambda s: s.shift(1).expanding().mean())
    _is_zero = (panel[TARGET] == 0).astype("float64")
    panel["zero_sales_ratio"] = (
        _is_zero.groupby(panel[id_col]).transform(lambda s: s.shift(1).expanding().mean())
    )
    panel["promotion_flag"] = (panel["promo_discount"] < 0).astype("int8")

    panel["weekofyear"] = panel["_week"].dt.isocalendar().week.fillna(0).astype("int16")
    panel["month"] = panel["_week"].dt.month.astype("int16")
    panel["quarter"] = panel["_week"].dt.quarter.astype("int16")
    panel["year"] = panel["_week"].dt.year.astype("int32")
    panel["day_of_year"] = panel["_week"].dt.dayofyear.astype("int16")
    panel["is_month_start"] = panel["_week"].dt.is_month_start.astype("int8")
    panel["is_month_end"] = panel["_week"].dt.is_month_end.astype("int8")
    panel["is_quarter_start"] = panel["_week"].dt.is_quarter_start.astype("int8")
    panel["is_quarter_end"] = panel["_week"].dt.is_quarter_end.astype("int8")

    if _USE_FESTIVAL_FEATURES:
        import festival
        uniq_weeks = panel["_week"].dropna().unique()
        wk_sig = {w: festival.week_signal(pd.Timestamp(w).date()) for w in uniq_weeks}
        panel["festival_mult"] = panel["_week"].map(lambda w: wk_sig[w][0]).astype("float64")
        panel["festival_event"] = panel["_week"].map(lambda w: wk_sig[w][1] or "None")
        panel["days_to_festival_peak"] = panel["_week"].map(lambda w: wk_sig[w][2]).astype("int32")
        panel["is_festival"] = (panel["festival_mult"] > 1.0).astype("int8")

    panel = panel.merge(static, on=id_col, how="left")
    age = (panel["_week"] - panel["_launch"]).dt.days.astype("float64")
    panel["product_age_weeks"] = (age.clip(lower=0) / 7).fillna(-1).astype("int32")
    panel["launch_drr"] = np.where(age >= _LAUNCH_WINDOW_DAYS, panel["launch_drr"], 0.0)
    panel = panel.drop(columns=["_launch", "_first_week"])

    panel = panel.merge(
        _design_weekly[["_d", "_week", "_design_level_pit"]].rename(columns={"_d": "design_no"}),
        on=["design_no", "_week"], how="left",
    )
    panel["design_level"] = panel["_design_level_pit"].fillna(0.0)
    panel["similar_design_level"] = panel["_similar_design_level_train"]
    panel = panel.drop(columns=["_design_level_pit", "_similar_design_level_train"])

    panel[_TIER_FEATURE] = _point_in_time_tier(panel, "design_no")

    if _USE_FESTIVAL_FEATURES:
        _cat_for_x = panel["category_name"].astype(str) if "category_name" in panel.columns else "UNKNOWN"
        panel["category_festival"] = _cat_for_x + "_" + panel["festival_event"].astype(str)

    lag_cols = [f"lag_{L}" for L in _WEEK_LAGS]
    roll_cols = [f"rolling_mean_{w}" for w in _WEEK_ROLL] + [f"rolling_std_{w}" for w in _WEEK_STD] \
        + ["rolling_max_4", "rolling_min_4"]
    trend_cols = ["sales_diff_1", "sales_growth_pct", "rolling_mean_ratio", "trend_vs_avg",
                  "coefficient_variation", "avg_weekly_sales", "zero_sales_ratio"]
    calendar_cols = ["year", "month", "quarter", "weekofyear", "day_of_year",
                     "is_month_start", "is_month_end", "is_quarter_start", "is_quarter_end"]
    prod_cat = [c for c in _ATTR_COLS if c in panel.columns] \
        + [c for c in _MASTER_ATTR_COLS if c in panel.columns] + [_TIER_FEATURE]
    festival_cols = ["festival_mult", "is_festival", "festival_event", "days_to_festival_peak",
                      "category_festival"] if _USE_FESTIVAL_FEATURES else []
    feature_cols = (lag_cols + roll_cols + trend_cols + calendar_cols
                    + prod_cat + ["design_no", "size", "product_age_weeks",
                                  "design_level", "similar_design_level", "launch_drr"]
                    + festival_cols)
    cat_cols = prod_cat + ["design_no", "size"] + \
        (["festival_event", "category_festival"] if _USE_FESTIVAL_FEATURES else [])
    for c in cat_cols:
        panel[c] = panel[c].astype("category")
    cat_dtypes = {c: panel[c].dtype for c in cat_cols}

    weeks_sorted = np.sort(panel["_week"].unique())
    valid_end = max(1, int(len(weeks_sorted) * (1 - _TEST_FRAC)))
    test_weeks = weeks_sorted[valid_end:]
    _predict, final_lgbm = _train_select_and_refit(
        panel, feature_cols, TARGET, weeks_sorted, test_weeks,
    )
    _imp = pd.Series(final_lgbm.feature_importances_, index=feature_cols).sort_values(ascending=False)
    print(f"[lgbm_forecast] top-10 features (lightgbm): {_imp.head(10).round(3).to_dict()}", file=sys.stderr)

    ids = np.sort(panel[id_col].unique())
    W = max(_WEEK_LAGS)
    last_week = panel["_week"].max()
    weeks_idx = pd.date_range(last_week - pd.Timedelta(weeks=W - 1), last_week, freq="W-MON")
    H = (panel[panel["_week"] >= weeks_idx[0]]
         .pivot_table(index=id_col, columns="_week", values=TARGET, aggfunc="sum")
         .reindex(index=ids, columns=weeks_idx).to_numpy(dtype="float64"))
    stat = static.set_index(id_col).reindex(ids)
    n = len(ids)
    out: dict[str, list[float]] = {str(s): [] for s in ids}

    _hist_by_sku = panel.groupby(id_col)[TARGET]
    run_sum = _hist_by_sku.sum().reindex(ids).fillna(0.0).to_numpy(dtype="float64")
    run_count = _hist_by_sku.count().reindex(ids).fillna(0).to_numpy(dtype="float64")
    run_zeros = (
        (panel[TARGET] == 0).groupby(panel[id_col]).sum()
        .reindex(ids).fillna(0.0).to_numpy(dtype="float64")
    )

    for step in range(1, HORIZON_WEEKS + 1):
        wkdate = last_week + pd.Timedelta(weeks=step)
        data: dict = {}
        for L in _WEEK_LAGS:
            data[f"lag_{L}"] = H[:, -L]
        for w in _WEEK_ROLL:
            sl = H[:, -w:]
            cnt = np.sum(~np.isnan(sl), axis=1)
            with np.errstate(invalid="ignore"):
                data[f"rolling_mean_{w}"] = np.nansum(sl, axis=1) / np.where(cnt > 0, cnt, np.nan)
        for w in _WEEK_STD:
            slw = H[:, -w:]
            cntw = np.sum(~np.isnan(slw), axis=1)
            mw = np.where(cntw > 0, np.nansum(slw, axis=1) / np.where(cntw > 0, cntw, np.nan), np.nan)
            with np.errstate(invalid="ignore"):
                data[f"rolling_std_{w}"] = np.sqrt(np.nansum((slw - mw[:, None]) ** 2, axis=1)
                                                    / np.where(cntw >= 2, cntw - 1, np.nan))
        sl4 = H[:, -4:]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            data["rolling_max_4"] = np.nanmax(sl4, axis=1)
            data["rolling_min_4"] = np.nanmin(sl4, axis=1)
        data["sales_diff_1"] = data["lag_1"] - data["lag_2"]
        with np.errstate(invalid="ignore", divide="ignore"):
            data["sales_growth_pct"] = np.where(
                np.nan_to_num(data["lag_2"]) == 0, 0.0,
                (data["lag_1"] - data["lag_2"]) / data["lag_2"])
            data["rolling_mean_ratio"] = np.where(
                np.nan_to_num(data["rolling_mean_4"]) == 0, 0.0,
                data["lag_1"] / data["rolling_mean_4"])
            data["coefficient_variation"] = np.where(
                np.nan_to_num(data["rolling_mean_4"]) == 0, 0.0,
                data["rolling_std_4"] / data["rolling_mean_4"])
        data["trend_vs_avg"] = data["lag_1"] - data["rolling_mean_4"]
        with np.errstate(invalid="ignore", divide="ignore"):
            data["avg_weekly_sales"] = np.where(run_count > 0, run_sum / run_count, 0.0)
            data["zero_sales_ratio"] = np.where(run_count > 0, run_zeros / run_count, 0.0)
        data["year"] = np.full(n, wkdate.year, dtype="int32")
        data["month"] = np.full(n, wkdate.month, dtype="int16")
        data["quarter"] = np.full(n, wkdate.quarter, dtype="int16")
        data["weekofyear"] = np.full(n, int(wkdate.isocalendar()[1]), dtype="int16")
        data["day_of_year"] = np.full(n, wkdate.dayofyear, dtype="int16")
        data["is_month_start"] = np.full(n, int(wkdate.is_month_start), dtype="int8")
        data["is_month_end"] = np.full(n, int(wkdate.is_month_end), dtype="int8")
        data["is_quarter_start"] = np.full(n, int(wkdate.is_quarter_start), dtype="int8")
        data["is_quarter_end"] = np.full(n, int(wkdate.is_quarter_end), dtype="int8")
        data["promo_discount"] = np.zeros(n, dtype="float64")
        data["promotion_flag"] = np.zeros(n, dtype="int8")
        if _USE_FESTIVAL_FEATURES:
            fmult, fevent, fdays = festival.week_signal(wkdate.date())
            data["festival_mult"] = np.full(n, fmult, dtype="float64")
            data["festival_event"] = np.full(n, fevent or "None", dtype=object)
            data["days_to_festival_peak"] = np.full(n, fdays, dtype="int32")
            data["is_festival"] = np.full(n, 1 if fmult > 1.0 else 0, dtype="int8")
        for c in prod_cat:
            if c in stat.columns:
                data[c] = stat[c].to_numpy()
        if _USE_FESTIVAL_FEATURES:
            _fevent_suffix = f"_{fevent or 'None'}"
            _cat_for_x_step = data["category_name"] if "category_name" in data else np.full(n, "UNKNOWN")
            data["category_festival"] = np.array([f"{c}{_fevent_suffix}" for c in _cat_for_x_step], dtype=object)
        data["design_no"] = stat["design_no"].to_numpy()
        data["size"] = stat["size"].to_numpy()
        data["design_level"] = stat["design_level"].to_numpy()
        data["similar_design_level"] = stat["similar_design_level"].to_numpy()
        data["launch_drr"] = stat["launch_drr"].to_numpy()
        age = (wkdate - stat["_launch"]).dt.days.astype("float64")
        data["product_age_weeks"] = (age.clip(lower=0) / 7).fillna(-1).astype("int32").to_numpy()
        X = pd.DataFrame(data)
        for c, dt in cat_dtypes.items():
            if c in X.columns:
                X[c] = X[c].astype(dt)
        preds = np.clip(_predict(X[feature_cols]), 0, None)
        H = np.concatenate([H[:, 1:], preds[:, None]], axis=1)
        run_sum = run_sum + preds
        run_count = run_count + 1
        run_zeros = run_zeros + (preds == 0).astype("float64")
        for i, s in enumerate(ids):
            out[str(s)].append(round(float(preds[i]), 3))

    try:
        import similar_design as _simdes
        _design_launch_map: dict = dict(zip(static["design_no"], static["_launch"]))

        _wkd = wk.copy()
        _wkd["_design"] = _wkd[id_col].map(design_of)
        _wkd = _wkd.dropna(subset=["_design"])
        _wkd["_launch"] = _wkd["_design"].map(_design_launch_map)
        _wkd = _wkd.dropna(subset=["_launch"])
        _wkd["_offset"] = ((_wkd["_week"] - _wkd["_launch"]).dt.days // 7).astype(int)
        _weekly_by_design_offset: dict = {}
        for (_dsn, _off), _grp in _wkd.groupby(["_design", "_offset"]):
            _weekly_by_design_offset.setdefault(_dsn, {})[int(_off)] = float(_grp[TARGET].sum())

        if _USE_FESTIVAL_FEATURES:
            _wkd["_is_fest"] = _wkd["_week"].map(lambda w: wk_sig[w][0] > 1.0)
            _design_saw_festival = _wkd.groupby("_design")["_is_fest"].any().to_dict()
        else:
            _design_saw_festival = {}

        try:
            import catalog_style as _catstyle
            _design_tier_map = _catstyle.get_current_tier_map()
        except Exception:
            _design_tier_map = {}
        _COLD_START_TIER_CAP = {"T0": 0.3, "T1": 0.6, "T2": 0.8}

        _REQUIRED_WEEKS = 13
        _blended = 0
        for i, sku in enumerate(ids):
            design = design_of.get(sku)
            if design is None or design not in _design_launch_map or pd.isna(_design_launch_map[design]):
                continue
            launch_dt = _design_launch_map[design]
            own_offsets = _weekly_by_design_offset.get(design, {})
            active_weeks = len(own_offsets)
            confidence = min(1.0, active_weeks / _REQUIRED_WEEKS)
            if not _design_saw_festival.get(design, False):
                confidence = min(confidence, 0.5)
            _tier_cap = _COLD_START_TIER_CAP.get(_design_tier_map.get(design, ""))
            if _tier_cap is not None:
                confidence = min(confidence, _tier_cap)
            if confidence >= 1.0:
                continue
            start_offset = int((last_week - launch_dt).days // 7) + 1
            own_early_vals = [v for o, v in own_offsets.items() if 0 <= o <= 2]
            own_early_level = sum(own_early_vals) / len(own_early_vals) if own_early_vals else 0.0
            curve = _simdes.similar_design_curve(
                design, _weekly_by_design_offset, start_offset, own_early_level,
                horizon_weeks=HORIZON_WEEKS)
            if curve is None:
                continue
            sku_key = str(sku)
            changed = False
            for step in range(HORIZON_WEEKS):
                if curve[step] is None:
                    continue
                blended = confidence * out[sku_key][step] + (1 - confidence) * curve[step]
                out[sku_key][step] = round(max(0.0, blended), 3)
                changed = True
            if changed:
                _blended += 1
        print(f"[lgbm_forecast] cold-start blend applied to {_blended} SKUs", file=sys.stderr)
    except Exception as exc:
        print(f"[lgbm_forecast] cold-start blend failed: {exc!r}", file=sys.stderr)

    recent = panel[panel["_week"] >= last_week - pd.Timedelta(weeks=_ACTIVE_WEEKS - 1)]
    active = set(recent.groupby(id_col)[TARGET].sum().loc[lambda s: s > 0].index.astype(str))
    return {s: {"weekly": v} for s, v in out.items() if s in active}


def compute_design(df_full, through=None) -> dict:
    import numpy as np
    import pandas as pd
    import lightgbm as lgb

    id_col = COL_DESIGN
    clean = df_full.dropna(subset=[id_col]).copy()
    clean[id_col] = clean[id_col].astype(str).str.strip().str.upper()
    clean[COL_ORDER_DATE] = pd.to_datetime(clean[COL_ORDER_DATE], errors="coerce")
    clean = clean.dropna(subset=[COL_ORDER_DATE])
    clean = clean[clean[COL_ORDER_DATE] <= pd.Timestamp.today().normalize()]
    if through is not None:   # completed report weeks only (data._forecast_through())
        clean = clean[clean[COL_ORDER_DATE] < pd.Timestamp(through) + pd.Timedelta(days=1)]
    clean = clean.drop_duplicates()
    for c in _ATTR_COLS:
        if c in clean.columns:
            clean[c] = clean[c].astype(str).str.strip().str.upper()
    status_norm = clean[COL_STATUS].astype(str).str.strip().str.lower().str.replace(r"\s+", " ", regex=True)
    qty = pd.to_numeric(clean[COL_QTY], errors="coerce").fillna(0)
    clean[TARGET] = np.where(status_norm.isin(_GROSS_SALE_NORM), qty, 0.0).astype("float64")
    clean["promo_discount"] = pd.to_numeric(clean.get("promo_discount"), errors="coerce").fillna(0.0) \
        if "promo_discount" in clean.columns else 0.0

    _od = clean[COL_ORDER_DATE]
    clean["_week"] = _od - pd.to_timedelta(_od.dt.weekday, unit="D")
    wk = (
        clean.groupby([id_col, "_week"], as_index=False)
        .agg(**{TARGET: (TARGET, "sum"), "promo_discount": ("promo_discount", "sum")})
    )
    if wk.empty:
        return {}
    _true_last_date = clean[COL_ORDER_DATE].max()
    if pd.notna(_true_last_date):
        _maturity_cutoff = _true_last_date - pd.Timedelta(days=MATURATION_DAYS)
        wk = wk[wk["_week"] + pd.Timedelta(days=6) <= _maturity_cutoff]
        if wk.empty:
            return {}
    wk_raw = wk.copy()   # uncapped, for the seasonal totals
    _cap_all_weeks = pd.date_range(wk["_week"].min(), wk["_week"].max(), freq="W-MON")
    _cap_train_end = max(1, int(len(_cap_all_weeks) * (1 - _VAL_FRAC - _TEST_FRAC)))
    _cap_fit_cutoff = _cap_all_weeks[_cap_train_end - 1]
    if _CAP_MODE == "trailing":
        wk = _cap_trailing(wk, id_col, "_week", TARGET)
    elif _CAP_MODE == "fixed":
        wk = _cap_non_festival_outliers(wk, id_col, "_week", TARGET, fit_cutoff=_cap_fit_cutoff)

    def _mode(s):
        m = s.dropna()
        return m.mode().iloc[0] if not m.mode().empty else "UNKNOWN"

    agg = {c: _mode for c in _ATTR_COLS if c in clean.columns}
    static = clean.loc[clean[id_col].notna()].groupby(id_col).agg(agg).reset_index()
    for c in _ATTR_COLS:
        if c not in static.columns:
            static[c] = "UNKNOWN"
        static[c] = static[c].fillna("UNKNOWN")
    _attach_master_attrs(static, id_col)
    _attach_current_tier(static, id_col)

    first_week = wk.groupby(id_col)["_week"].min()
    launch_map = _fetch_launch_dates()
    static["_launch"] = static[id_col].map(launch_map)
    static["_first_week"] = static[id_col].map(first_week)
    # to_datetime: an empty launch_map (ERP master unavailable) leaves an
    # object column under pandas 3, which breaks the .dt arithmetic below.
    static["_launch"] = pd.to_datetime(static["_launch"].fillna(static["_first_week"]))

    _lwo = wk[[id_col, "_week", TARGET]].merge(static[[id_col, "_launch"]], on=id_col, how="left")
    _lwo = _lwo.dropna(subset=["_launch"])
    _lwo["_dal"] = (_lwo["_week"] - _lwo["_launch"]).dt.days
    _lwo = _lwo[(_lwo["_dal"] >= 0) & (_lwo["_dal"] < _LAUNCH_WINDOW_DAYS)]
    _launch_units = _lwo.groupby(id_col)[TARGET].sum()
    _launch_days = _lwo.groupby(id_col)["_week"].count() * 7
    static["launch_drr"] = static[id_col].map(_launch_units / _launch_days.clip(lower=1)).fillna(0.0).astype("float64")

    gmax = wk["_week"].max()
    starts = wk.groupby(id_col)["_week"].min().reset_index(name="_start")
    starts["_w"] = starts["_start"].apply(lambda s: pd.date_range(s, gmax, freq="W-MON"))
    grid = starts.explode("_w")[[id_col, "_w"]].rename(columns={"_w": "_week"})
    panel = grid.merge(wk, on=[id_col, "_week"], how="left").sort_values([id_col, "_week"])
    panel[TARGET] = panel[TARGET].fillna(0.0)
    panel["promo_discount"] = panel["promo_discount"].fillna(0.0)
    panel = panel[panel["_week"].notna()].reset_index(drop=True)

    g = panel.groupby(id_col)[TARGET]
    for L in _WEEK_LAGS:
        panel[f"lag_{L}"] = g.shift(L)
    if _LY_TARGET_FEATURES:
        for k in range(52 - _direct_steps(), 54):   # target - 52 weeks for every direct offset, +/- 1 week
            panel[f"_ly_s{k}"] = g.shift(k)
        _ly_from_shifts(panel, 0)
    sh = panel.groupby(id_col)[TARGET].shift(1)
    gg = sh.groupby(panel[id_col])
    for w in _WEEK_ROLL:
        panel[f"rolling_mean_{w}"] = gg.rolling(w, min_periods=1).mean().reset_index(level=0, drop=True)
    for w in _WEEK_STD:
        panel[f"rolling_std_{w}"] = gg.rolling(w, min_periods=2).std().reset_index(level=0, drop=True)
    panel["rolling_max_4"] = gg.rolling(4, min_periods=1).max().reset_index(level=0, drop=True)
    panel["rolling_min_4"] = gg.rolling(4, min_periods=1).min().reset_index(level=0, drop=True)
    panel["sales_diff_1"] = panel["lag_1"] - panel["lag_2"]
    panel["sales_growth_pct"] = np.where(
        panel["lag_2"].fillna(0) == 0, 0.0,
        (panel["lag_1"] - panel["lag_2"]) / panel["lag_2"])
    panel["rolling_mean_ratio"] = np.where(
        panel["rolling_mean_4"].fillna(0) == 0, 0.0,
        panel["lag_1"] / panel["rolling_mean_4"])
    panel["trend_vs_avg"] = panel["lag_1"] - panel["rolling_mean_4"]
    panel["coefficient_variation"] = np.where(
        panel["rolling_mean_4"].fillna(0) == 0, 0.0,
        panel["rolling_std_4"] / panel["rolling_mean_4"])
    panel["avg_weekly_sales"] = g.transform(lambda s: s.shift(1).expanding().mean())
    _is_zero = (panel[TARGET] == 0).astype("float64")
    panel["zero_sales_ratio"] = (
        _is_zero.groupby(panel[id_col]).transform(lambda s: s.shift(1).expanding().mean())
    )
    panel["promotion_flag"] = (panel["promo_discount"] < 0).astype("int8")
    if _TREND_FEATURES:
        panel["ewm_level"] = gg.transform(lambda s: s.ewm(alpha=_EWM_ALPHA, adjust=False).mean())
        panel["trend_4_12"] = np.where(panel["rolling_mean_12"].fillna(0) > 0,
                                       panel["rolling_mean_4"] / panel["rolling_mean_12"], np.nan)
        _z = (sh == 0).astype("float64").where(sh.notna())
        panel["zero_ratio_8"] = _z.groupby(panel[id_col]).transform(lambda s: s.rolling(8, min_periods=1).mean())

    panel["weekofyear"] = panel["_week"].dt.isocalendar().week.fillna(0).astype("int16")
    panel["month"] = panel["_week"].dt.month.astype("int16")
    panel["quarter"] = panel["_week"].dt.quarter.astype("int16")
    panel["year"] = panel["_week"].dt.year.astype("int32")
    panel["day_of_year"] = panel["_week"].dt.dayofyear.astype("int16")
    panel["is_month_start"] = panel["_week"].dt.is_month_start.astype("int8")
    panel["is_month_end"] = panel["_week"].dt.is_month_end.astype("int8")
    panel["is_quarter_start"] = panel["_week"].dt.is_quarter_start.astype("int8")
    panel["is_quarter_end"] = panel["_week"].dt.is_quarter_end.astype("int8")

    if _USE_FESTIVAL_FEATURES:
        import festival
        uniq_weeks = panel["_week"].dropna().unique()
        wk_sig = {pd.Timestamp(w): festival.week_signal(pd.Timestamp(w).date()) for w in uniq_weeks}
        _fsig = wk_sig
        if _PIT_FESTIVAL:
            _fsig = _pit_signals(uniq_weeks, clean.groupby(clean[COL_ORDER_DATE].dt.normalize())[TARGET].sum())
        panel["festival_mult"] = panel["_week"].map(lambda w: _fsig[pd.Timestamp(w)][0]).astype("float64")
        panel["festival_event"] = panel["_week"].map(lambda w: _fsig[pd.Timestamp(w)][1] or "None")
        panel["days_to_festival_peak"] = panel["_week"].map(lambda w: wk_sig[w][2]).astype("int32")
        panel["is_festival"] = (panel["festival_mult"] > 1.0).astype("int8")

    panel = panel.merge(static, on=id_col, how="left")
    age = (panel["_week"] - panel["_launch"]).dt.days.astype("float64")
    panel["product_age_weeks"] = (age.clip(lower=0) / 7).fillna(-1).astype("int32")
    panel["launch_drr"] = np.where(age >= _LAUNCH_WINDOW_DAYS, panel["launch_drr"], 0.0)
    panel = panel.drop(columns=["_launch", "_first_week"])
    panel[_TIER_FEATURE] = _point_in_time_tier(panel, id_col)

    if _USE_FESTIVAL_FEATURES:
        _cat_for_x = panel["category_name"].astype(str) if "category_name" in panel.columns else "UNKNOWN"
        panel["category_festival"] = _cat_for_x + "_" + panel["festival_event"].astype(str)
    season_ctx = None
    if _SEASONAL_FEATURES:
        cat_of = dict(zip(static[id_col], static["category_name"].astype(str))) if "category_name" in static else {}
        season_ctx = _season_context(wk_raw, cat_of, id_col)
    _add_target_features(panel, 0, season_ctx)
    channel_shares = None
    if _CHANNEL_FEATURES and "channel_name" in clean.columns:
        recent = clean[clean[COL_ORDER_DATE] >= clean[COL_ORDER_DATE].max() - pd.Timedelta(weeks=26)]
        mix = recent.assign(_p=recent["channel_name"].map(_platform_of)).groupby([id_col, "_p"])[TARGET].sum()
        tot = mix.groupby(level=0).sum()
        channel_shares = {}
        for (d, p), q in mix.items():
            if tot[d] > 0 and p in _PLATFORMS:
                channel_shares.setdefault(d, {})[p] = float(q / tot[d])
        _add_channel_features(panel, channel_shares)
    sub_of = None
    if _CATEGORY_FEATURES and "sub_category" in panel.columns:
        sc = panel.pivot_table(index="_week", columns="sub_category", values=TARGET, aggfunc="sum", observed=True).fillna(0.0)
        sc_prev = sc.shift(1)
        rm4, rm12 = sc_prev.rolling(4, min_periods=1).mean(), sc_prev.rolling(12, min_periods=1).mean()
        trend = (rm4 / rm12.where(rm12 > 0)).stack()
        level = rm4.stack()
        keys = list(zip(panel["_week"], panel["sub_category"].astype(str)))
        trend_d = {(w, str(c)): v for (w, c), v in trend.items()}
        level_d = {(w, str(c)): v for (w, c), v in level.items()}
        panel["subcat_trend"] = np.array([trend_d.get(k, np.nan) for k in keys], dtype="float64")
        lv = np.array([level_d.get(k, np.nan) for k in keys], dtype="float64")
        panel["subcat_share"] = np.where(lv > 0, panel["rolling_mean_4"] / lv, np.nan)
        sub_of = static.set_index(id_col)["sub_category"].astype(str)

    lag_cols = [f"lag_{L}" for L in _WEEK_LAGS]
    roll_cols = [f"rolling_mean_{w}" for w in _WEEK_ROLL] + [f"rolling_std_{w}" for w in _WEEK_STD] \
        + ["rolling_max_4", "rolling_min_4"]
    trend_cols = ["sales_diff_1", "sales_growth_pct", "rolling_mean_ratio", "trend_vs_avg",
                  "coefficient_variation", "avg_weekly_sales", "zero_sales_ratio"]
    calendar_cols = ([] if _DROP_YEAR else ["year"]) + ["month", "quarter", "weekofyear", "day_of_year",
                     "is_month_start", "is_month_end", "is_quarter_start", "is_quarter_end"]
    prod_cat = [c for c in _ATTR_COLS if c in panel.columns] \
        + [c for c in (*_MASTER_ATTR_COLS, *_DUPATTA_ATTR_COLS) if c in panel.columns] + [_TIER_FEATURE]
    festival_cols = ["festival_mult", "is_festival", "festival_event", "days_to_festival_peak",
                      "category_festival"] if _USE_FESTIVAL_FEATURES else []
    feature_cols = (lag_cols + roll_cols + trend_cols + calendar_cols
                    + prod_cat + ["product_age_weeks", "launch_drr"]
                    + festival_cols)
    feature_cols += _extra_feature_cols()
    feature_cols = [c for c in feature_cols if c not in _DROP_FEATURES]
    cat_cols = prod_cat + (["festival_event", "category_festival"] if _USE_FESTIVAL_FEATURES else [])
    for c in cat_cols:
        panel[c] = panel[c].astype("category")
    cat_dtypes = {c: panel[c].dtype for c in cat_cols}

    weeks_sorted = np.sort(panel["_week"].unique())
    valid_end = max(1, int(len(weeks_sorted) * (1 - _TEST_FRAC)))
    test_weeks = weeks_sorted[valid_end:]
    _predict, final_lgbm = _train_select_and_refit(
        panel, feature_cols, TARGET, weeks_sorted, test_weeks, log_prefix="[design]",
    )
    try:
        direct_lgbm, direct_feature_cols, direct_cat_dtypes = _fit_direct_horizon_model(
            panel, id_col, TARGET, feature_cols, cat_cols, final_lgbm, season_ctx, channel_shares,
        )
    except Exception as exc:  # noqa: BLE001 - recursive remains a safe fallback
        print(f"[lgbm_forecast][design] direct-horizon fit failed ({exc!r}); using recursive forecast", file=sys.stderr)
        direct_lgbm, direct_feature_cols, direct_cat_dtypes = None, [], {}

    ids = np.sort(panel[id_col].unique())
    W = max(max(_WEEK_LAGS), 54 if _LY_TARGET_FEATURES else 0)
    last_week = panel["_week"].max()
    gap = 0
    if _SERVE_ALIGNED:
        _served0 = _true_last_date.normalize() - pd.Timedelta(days=_true_last_date.weekday()) + pd.Timedelta(days=7)
        gap = int((_served0 - last_week).days // 7) - 1
    n_steps = HORIZON_WEEKS + gap
    weeks_idx = pd.date_range(last_week - pd.Timedelta(weeks=W - 1), last_week, freq="W-MON")
    H = (panel[panel["_week"] >= weeks_idx[0]]
         .pivot_table(index=id_col, columns="_week", values=TARGET, aggfunc="sum")
         .reindex(index=ids, columns=weeks_idx).to_numpy(dtype="float64"))
    stat = static.set_index(id_col).reindex(ids)
    n = len(ids)
    out: dict[str, list[float]] = {str(s): [] for s in ids}

    _hist_by_id = panel.groupby(id_col)[TARGET]
    run_sum = _hist_by_id.sum().reindex(ids).fillna(0.0).to_numpy(dtype="float64")
    run_count = _hist_by_id.count().reindex(ids).fillna(0).to_numpy(dtype="float64")
    run_zeros = (
        (panel[TARGET] == 0).groupby(panel[id_col]).sum()
        .reindex(ids).fillna(0.0).to_numpy(dtype="float64")
    )
    # Direct horizons are all conditioned on the same observed origin state;
    # unlike the recursive state below they never consume their own forecasts.
    H_observed = H.copy()
    observed_run_sum = run_sum.copy()
    observed_run_count = run_count.copy()
    observed_run_zeros = run_zeros.copy()
    # EWMA level through the last observed week (the trend features' state).
    ewm_state = (panel.groupby(id_col)[TARGET]
                 .agg(lambda s: s.ewm(alpha=_EWM_ALPHA, adjust=False).mean().iloc[-1])
                 .reindex(ids).to_numpy(dtype="float64"))
    ewm_observed = ewm_state.copy()
    if sub_of is not None:
        _groups = sub_of.reindex(ids).fillna("UNKNOWN").to_numpy()
        _gcodes, _ginv = np.unique(_groups, return_inverse=True)

    def _subcat(Hm, rm4_style):
        """subcat_trend / subcat_share for every id from history matrix Hm."""
        G = np.zeros((len(_gcodes), Hm.shape[1]))
        np.add.at(G, _ginv, np.nan_to_num(Hm))
        g4, g12 = G[:, -4:].mean(axis=1), G[:, -12:].mean(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            tr = np.where(g12 > 0, g4 / g12, np.nan)[_ginv]
            sh = np.where(g4[_ginv] > 0, rm4_style / g4[_ginv], np.nan)
        return tr, sh

    for step in range(1, n_steps + 1):
        wkdate = last_week + pd.Timedelta(weeks=step)
        data: dict = {}
        for L in _WEEK_LAGS:
            data[f"lag_{L}"] = H[:, -L]
        for w in _WEEK_ROLL:
            sl = H[:, -w:]
            cnt = np.sum(~np.isnan(sl), axis=1)
            with np.errstate(invalid="ignore"):
                data[f"rolling_mean_{w}"] = np.nansum(sl, axis=1) / np.where(cnt > 0, cnt, np.nan)
        for w in _WEEK_STD:
            slw = H[:, -w:]
            cntw = np.sum(~np.isnan(slw), axis=1)
            mw = np.where(cntw > 0, np.nansum(slw, axis=1) / np.where(cntw > 0, cntw, np.nan), np.nan)
            with np.errstate(invalid="ignore"):
                data[f"rolling_std_{w}"] = np.sqrt(np.nansum((slw - mw[:, None]) ** 2, axis=1)
                                                    / np.where(cntw >= 2, cntw - 1, np.nan))
        sl4 = H[:, -4:]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            data["rolling_max_4"] = np.nanmax(sl4, axis=1)
            data["rolling_min_4"] = np.nanmin(sl4, axis=1)
        data["sales_diff_1"] = data["lag_1"] - data["lag_2"]
        with np.errstate(invalid="ignore", divide="ignore"):
            data["sales_growth_pct"] = np.where(
                np.nan_to_num(data["lag_2"]) == 0, 0.0,
                (data["lag_1"] - data["lag_2"]) / data["lag_2"])
            data["rolling_mean_ratio"] = np.where(
                np.nan_to_num(data["rolling_mean_4"]) == 0, 0.0,
                data["lag_1"] / data["rolling_mean_4"])
            data["coefficient_variation"] = np.where(
                np.nan_to_num(data["rolling_mean_4"]) == 0, 0.0,
                data["rolling_std_4"] / data["rolling_mean_4"])
        data["trend_vs_avg"] = data["lag_1"] - data["rolling_mean_4"]
        with np.errstate(invalid="ignore", divide="ignore"):
            data["avg_weekly_sales"] = np.where(run_count > 0, run_sum / run_count, 0.0)
            data["zero_sales_ratio"] = np.where(run_count > 0, run_zeros / run_count, 0.0)
        data["year"] = np.full(n, wkdate.year, dtype="int32")
        data["month"] = np.full(n, wkdate.month, dtype="int16")
        data["quarter"] = np.full(n, wkdate.quarter, dtype="int16")
        data["weekofyear"] = np.full(n, int(wkdate.isocalendar()[1]), dtype="int16")
        data["day_of_year"] = np.full(n, wkdate.dayofyear, dtype="int16")
        data["is_month_start"] = np.full(n, int(wkdate.is_month_start), dtype="int8")
        data["is_month_end"] = np.full(n, int(wkdate.is_month_end), dtype="int8")
        data["is_quarter_start"] = np.full(n, int(wkdate.is_quarter_start), dtype="int8")
        data["is_quarter_end"] = np.full(n, int(wkdate.is_quarter_end), dtype="int8")
        data["promo_discount"] = np.zeros(n, dtype="float64")
        data["promotion_flag"] = np.zeros(n, dtype="int8")
        if _USE_FESTIVAL_FEATURES:
            fmult, fevent, fdays = festival.week_signal(wkdate.date())
            data["festival_mult"] = np.full(n, fmult, dtype="float64")
            data["festival_event"] = np.full(n, fevent or "None", dtype=object)
            data["days_to_festival_peak"] = np.full(n, fdays, dtype="int32")
            data["is_festival"] = np.full(n, 1 if fmult > 1.0 else 0, dtype="int8")
        for c in prod_cat:
            if c in stat.columns:
                data[c] = stat[c].to_numpy()
        if _USE_FESTIVAL_FEATURES:
            _fevent_suffix = f"_{fevent or 'None'}"
            _cat_for_x_step = data["category_name"] if "category_name" in data else np.full(n, "UNKNOWN")
            data["category_festival"] = np.array([f"{c}{_fevent_suffix}" for c in _cat_for_x_step], dtype=object)
        age = (wkdate - stat["_launch"]).dt.days.astype("float64")
        data["product_age_weeks"] = (age.clip(lower=0) / 7).fillna(-1).astype("int32").to_numpy()
        data["launch_drr"] = stat["launch_drr"].to_numpy()
        X = pd.DataFrame(data)
        if _SEASONAL_FEATURES or _POST_EVENT_FEATURES:
            X["_week"] = wkdate
            _add_target_features(X, 0, season_ctx)
        if _LY_TARGET_FEATURES:
            X["ly_target"], X["ly_target_3wk"] = _ly_from_history(H, 52)
        if _TREND_FEATURES:
            for k, v in _trend_from_history(H, ewm_state, X["rolling_mean_4"].to_numpy(),
                                            X["rolling_mean_12"].to_numpy()).items():
                X[k] = v
        if sub_of is not None:
            X["subcat_trend"], X["subcat_share"] = _subcat(H, X["rolling_mean_4"].to_numpy())
        if channel_shares is not None:
            X["_week"], X[COL_DESIGN] = wkdate, ids
            _add_channel_features(X, channel_shares)
        for c, dt in cat_dtypes.items():
            if c in X.columns:
                X[c] = X[c].astype(dt)
        recursive_preds = np.clip(_predict(X[feature_cols]), 0, None)
        preds = recursive_preds
        if direct_lgbm is not None and step <= _direct_steps():
            # `data` already carries the target week's known calendar/event
            # features.  Replace only stateful lag/trend features with their
            # values at the last observed week before asking the direct model.
            direct_data = dict(data)
            for L in _WEEK_LAGS:
                direct_data[f"lag_{L}"] = H_observed[:, -L]
            for w in _WEEK_ROLL:
                sl = H_observed[:, -w:]
                cnt = np.sum(~np.isnan(sl), axis=1)
                direct_data[f"rolling_mean_{w}"] = np.nansum(sl, axis=1) / np.where(cnt > 0, cnt, np.nan)
            for w in _WEEK_STD:
                slw = H_observed[:, -w:]
                cntw = np.sum(~np.isnan(slw), axis=1)
                mw = np.where(cntw > 0, np.nansum(slw, axis=1) / np.where(cntw > 0, cntw, np.nan), np.nan)
                direct_data[f"rolling_std_{w}"] = np.sqrt(
                    np.nansum((slw - mw[:, None]) ** 2, axis=1) / np.where(cntw >= 2, cntw - 1, np.nan)
                )
            sl4 = H_observed[:, -4:]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", category=RuntimeWarning)
                direct_data["rolling_max_4"] = np.nanmax(sl4, axis=1)
                direct_data["rolling_min_4"] = np.nanmin(sl4, axis=1)
            direct_data["sales_diff_1"] = direct_data["lag_1"] - direct_data["lag_2"]
            with np.errstate(invalid="ignore", divide="ignore"):
                direct_data["sales_growth_pct"] = np.where(
                    np.nan_to_num(direct_data["lag_2"]) == 0, 0.0,
                    (direct_data["lag_1"] - direct_data["lag_2"]) / direct_data["lag_2"],
                )
                direct_data["rolling_mean_ratio"] = np.where(
                    np.nan_to_num(direct_data["rolling_mean_4"]) == 0, 0.0,
                    direct_data["lag_1"] / direct_data["rolling_mean_4"],
                )
                direct_data["coefficient_variation"] = np.where(
                    np.nan_to_num(direct_data["rolling_mean_4"]) == 0, 0.0,
                    direct_data["rolling_std_4"] / direct_data["rolling_mean_4"],
                )
                direct_data["avg_weekly_sales"] = np.where(
                    observed_run_count > 0, observed_run_sum / observed_run_count, 0.0,
                )
                direct_data["zero_sales_ratio"] = np.where(
                    observed_run_count > 0, observed_run_zeros / observed_run_count, 0.0,
                )
            direct_data["trend_vs_avg"] = direct_data["lag_1"] - direct_data["rolling_mean_4"]
            direct_data["horizon_step"] = np.full(n, step, dtype="int16")
            XD = pd.DataFrame(direct_data)
            if _SEASONAL_FEATURES or _POST_EVENT_FEATURES:
                XD["_week"] = wkdate
                _add_target_features(XD, step - 1, season_ctx)
            if _LY_TARGET_FEATURES:
                # H_observed ends at the origin: target - 52 is column -(53 - step)
                XD["ly_target"], XD["ly_target_3wk"] = _ly_from_history(H_observed, 53 - step)
            if _TREND_FEATURES:
                for k, v in _trend_from_history(H_observed, ewm_observed, XD["rolling_mean_4"].to_numpy(),
                                                XD["rolling_mean_12"].to_numpy()).items():
                    XD[k] = v
            if sub_of is not None:
                XD["subcat_trend"], XD["subcat_share"] = _subcat(H_observed, XD["rolling_mean_4"].to_numpy())
            if channel_shares is not None:
                XD["_week"], XD[COL_DESIGN] = wkdate, ids
                _add_channel_features(XD, channel_shares)
            for c, dt in direct_cat_dtypes.items():
                if c in XD.columns:
                    XD[c] = XD[c].astype(dt)
            preds = np.clip(direct_lgbm.predict(XD[direct_feature_cols]), 0, None)
        H = np.concatenate([H[:, 1:], preds[:, None]], axis=1)
        run_sum = run_sum + preds
        run_count = run_count + 1
        run_zeros = run_zeros + (preds == 0).astype("float64")
        ewm_state = _EWM_ALPHA * preds + (1 - _EWM_ALPHA) * ewm_state
        for i, s in enumerate(ids):
            out[str(s)].append(round(float(preds[i]), 3))

    try:
        if not _COLD_START_BLEND:
            raise RuntimeError("cold-start blend switched off")
        import similar_design as _simdes
        _design_launch_map: dict = dict(zip(static[id_col], static["_launch"]))

        _wkd = wk.copy()
        _wkd["_design"] = _wkd[id_col]
        _wkd["_launch"] = _wkd["_design"].map(_design_launch_map)
        _wkd = _wkd.dropna(subset=["_launch"])
        _wkd["_offset"] = ((_wkd["_week"] - _wkd["_launch"]).dt.days // 7).astype(int)
        _weekly_by_design_offset: dict = {}
        for (_dsn, _off), _grp in _wkd.groupby(["_design", "_offset"]):
            _weekly_by_design_offset.setdefault(_dsn, {})[int(_off)] = float(_grp[TARGET].sum())

        if _USE_FESTIVAL_FEATURES:
            _wkd["_is_fest"] = _wkd["_week"].map(lambda w: wk_sig[w][0] > 1.0)
            _design_saw_festival = _wkd.groupby("_design")["_is_fest"].any().to_dict()
        else:
            _design_saw_festival = {}

        try:
            import catalog_style as _catstyle
            _design_tier_map = _catstyle.get_current_tier_map()
        except Exception:
            _design_tier_map = {}
        _COLD_START_TIER_CAP = {"T0": 0.3, "T1": 0.6, "T2": 0.8}

        _REQUIRED_WEEKS = 13
        _blended = 0
        _raw_total = 0.0
        _new_total = 0.0
        _examples: list[tuple[str, float, float]] = []
        for design in ids:
            if design not in _design_launch_map or pd.isna(_design_launch_map[design]):
                continue
            launch_dt = _design_launch_map[design]
            own_offsets = _weekly_by_design_offset.get(design, {})
            active_weeks = len(own_offsets)
            confidence = min(1.0, active_weeks / _REQUIRED_WEEKS)
            if not _design_saw_festival.get(design, False):
                confidence = min(confidence, 0.5)
            _tier_cap = _COLD_START_TIER_CAP.get(_design_tier_map.get(design, ""))
            if _tier_cap is not None:
                confidence = min(confidence, _tier_cap)
            if confidence >= 1.0:
                continue
            start_offset = int((last_week - launch_dt).days // 7) + 1
            own_early_vals = [v for o, v in own_offsets.items() if 0 <= o <= 2]
            own_early_level = sum(own_early_vals) / len(own_early_vals) if own_early_vals else 0.0
            curve = _simdes.similar_design_curve(
                design, _weekly_by_design_offset, start_offset, own_early_level,
                horizon_weeks=n_steps)
            if curve is None:
                continue
            design_key = str(design)
            raw_sum = sum(out[design_key])
            changed = False
            for step in range(n_steps):
                if curve[step] is None:
                    continue
                blended = confidence * out[design_key][step] + (1 - confidence) * curve[step]
                out[design_key][step] = round(max(0.0, blended), 3)
                changed = True
            if changed:
                _blended += 1
                new_sum = sum(out[design_key])
                _raw_total += raw_sum
                _new_total += new_sum
                _examples.append((design_key, raw_sum, new_sum))
        _examples.sort(key=lambda t: abs(t[2] - t[1]), reverse=True)
        _pct = ((_new_total - _raw_total) / _raw_total * 100) if _raw_total > 0 else 0.0
        print(
            f"[lgbm_forecast][design] cold-start blend applied to {_blended} designs "
            f"(raw {HORIZON_WEEKS}-week total {_raw_total:.0f} -> blended {_new_total:.0f} units, "
            f"{_pct:+.1f}%) | top-5 by absolute change: "
            f"{[(d, round(r, 1), round(n, 1)) for d, r, n in _examples[:5]]}",
            file=sys.stderr,
        )
    except Exception as exc:
        print(f"[lgbm_forecast][design] cold-start blend failed: {exc!r}", file=sys.stderr)

    print(f"[lgbm_forecast][design] forecast built for {len(out)} designs", file=sys.stderr)
    # Drop the weeks before the first served one, so weekly[0] is the value
    # predicted FOR the week it is shown in (2026-11-24: it used to be shown
    # 1 week late with data to a Sunday, 2 weeks late otherwise).
    return {s: {"weekly": v[gap:]} for s, v in out.items()}
