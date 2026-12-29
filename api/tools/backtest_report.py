"""Walk-forward backtest report for the Style (design-level) forecast
(2026-11-23, user-requested: "1st priority fix" - measure the forecast before
changing it). Read-only: no production file, cache or model is changed.

Since 2026-12-11 (user-requested) it follows the served forecast: every cutoff is
the last day of a completed report week (data._forecast_through()), and "week"
below means a report week (1-7, 8-15, 16-23, 24-month end), not Monday-Sunday.

For each past cutoff date it does what the daily job does once that week has
completed: truncate the sales history to the cutoff, re-fit the festival effects, train
lgbm_forecast.compute_design() and build the published forecast (model blended
with the run-rate, data._blend). Then it scores every forecast week that has
real, matured sales, against two simple baselines:

  published         what the dashboard showed (model + run-rate, as served)
  published_aligned the same, with the model's weeks moved to the weeks it was
                    trained to predict (see "Week alignment" below)
  model / model_aligned   the raw model alone, both alignments
  runrate           run-rate x festival multiplier (no model)
  last_year         the same week last year (run-rate for Styles under a year old)
  tsb               TSB, a method for patchy sales: smoothed chance of a sale x smoothed
                    size of a sale, over the last 52 weeks (x festival multiplier)

Scored three ways, each as accuracy (1 - WAPE) and bias (+ = forecast too high):
  - per week ahead (1..13)
  - per Style, the next 4 weeks' total (about a month) and 13 weeks' total
    (about 3 months) - what production is planned on
  - per tier (the Styles' CURRENT tier)

Week alignment: the model trains only on weeks that ended at least
MATURATION_DAYS before the last order date, so its first forecast is for the
week after the last such week. data._forecast_week_start() serves that value
as the week after the snapshot's week - 1-2 weeks later. Scoring both on the
same target weeks shows whether that shift costs accuracy.

Known limits (it is a reconstruction, not a replay):
  - order statuses are today's (final), not the ones known on the cutoff day;
  - tiers, product attributes and launch dates are today's;
  - Styles first sold after a cutoff are not forecast there, so not scored.

Run (from the repo root):
    venv/Scripts/python.exe api/tools/backtest_report.py            # 8 cutoffs, about 27 days apart
    venv/Scripts/python.exe api/tools/backtest_report.py --cutoffs 4 --every 21
    venv/Scripts/python.exe api/tools/backtest_report.py --refresh-data
The sales history is fetched once and kept in api/.cache/backtest/sales.parquet
(--refresh-data fetches it again). Results: api/.cache/backtest/report_<date>.json
and the scored rows in scored_<date>.parquet.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, timedelta
from pathlib import Path

os.environ.setdefault("DEFER_INITIAL_LOAD", "1")
os.environ.setdefault("DAILY_REFRESH", "off")

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # the api/ modules
import data  # noqa: E402
import festival  # noqa: E402
import lgbm_forecast  # noqa: E402

OUT_DIR = Path(__file__).resolve().parent.parent / ".cache" / "backtest"
HORIZON = 13
METHODS = ["published", "published_aligned", "model", "model_aligned", "runrate", "last_year", "tsb"]
TSB_ALPHA, TSB_BETA = 0.2, 0.1   # smoothing of the sale size / of the chance of a sale
# What compute_design() and data._daily_gross_units() read.
_COLS = ["product_sku_code", "DESIGN_NO", "order_date", "order_status", "qty", "promo_discount",
         "category_name", "brand_name", "channel_name"]


def load_sales(refresh: bool) -> pd.DataFrame:
    path = OUT_DIR / "sales.parquet"
    if path.exists() and not refresh:
        df = pd.read_parquet(path)
        print(f"[backtest] sales history from {path.name}: {len(df):,} rows, "
              f"to {df['order_date'].max().date()}", file=sys.stderr)
        return df
    df = data._source_dataframe()
    # Duplicates are dropped on the FULL row, as data.py does, before keeping
    # only _COLS: two real order lines can look alike in these few columns
    # (2026-11-23: deduplicating after the cut dropped ~40% of the units).
    df = df.dropna(subset=["product_sku_code", "order_date"]).drop_duplicates()
    df = df[[c for c in _COLS if c in df.columns]]
    df = df[df["order_date"] <= pd.Timestamp.today().normalize()].reset_index(drop=True)
    # A unique row id, so the later drop_duplicates() calls (compute_design,
    # data._daily_gross_units) never merge two distinct orders (as in
    # data.save_serving_snapshot).
    df["_row"] = range(len(df))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
    print(f"[backtest] sales history fetched ({data._LOADED_FROM}): {len(df):,} rows, "
          f"to {df['order_date'].max().date()}", file=sys.stderr)
    return df


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def model_first_week(last_date: date) -> date:
    """The week compute_design()'s first forecast is for: the week after the
    last week that ended MATURATION_DAYS or more before ``last_date``."""
    cutoff = last_date - timedelta(days=lgbm_forecast.MATURATION_DAYS)
    last_week = _monday(cutoff) if _monday(cutoff) + timedelta(days=6) <= cutoff else _monday(cutoff) - timedelta(days=7)
    return last_week + timedelta(days=7)


def pick_cutoffs(max_date: date, n: int, every: int) -> list[date]:
    """``n`` completed report weeks' last days, about ``every`` days apart, the
    newest one the last with at least 4 report weeks matured by ``max_date``."""
    through = lambda d: data._forecast_through(d + timedelta(days=data.WEEK_SETTLE_DAYS))  # noqa: E731
    newest = through(max_date)
    while data._report_week_parts(newest, 4)[3][1] + timedelta(days=data.MATURATION_DAYS) > max_date:
        newest = through(newest - timedelta(days=1))
    return sorted({through(newest - timedelta(days=every * i)) for i in range(n)})


def tsb_rates(gross_weekly: pd.Series, last_week: date, first_sale: pd.Series) -> dict[str, float]:
    """{Style: TSB weekly forecast} from its weekly sales up to ``last_week``
    (the last 52 weeks, from its first sale on)."""
    weeks = pd.date_range(pd.Timestamp(last_week) - pd.Timedelta(weeks=51), pd.Timestamp(last_week), freq="W-MON")
    part = gross_weekly[gross_weekly.index.get_level_values(1).isin(weeks)]
    if part.empty:
        return {}
    m = part.astype("float64").unstack(fill_value=0.0).reindex(columns=weeks, fill_value=0.0)
    started = np.array([[w >= first_sale.get(d, pd.Timestamp.max).normalize() - pd.Timedelta(days=6)
                         for w in weeks] for d in m.index])
    y = m.to_numpy(dtype="float64")
    z = np.full(len(m), np.nan)   # smoothed size of a sale
    pr = np.full(len(m), np.nan)  # smoothed chance of a sale
    for j in range(y.shape[1]):
        on, sold = started[:, j], y[:, j] > 0
        first = on & np.isnan(pr)
        pr = np.where(first, sold.astype(float), pr)
        z = np.where(first & sold, y[:, j], z)
        upd = on & ~first
        pr = np.where(upd, pr + TSB_BETA * (sold.astype(float) - pr), pr)
        z = np.where(upd & sold, np.where(np.isnan(z), y[:, j], z + TSB_ALPHA * (y[:, j] - z)), z)
    return dict(zip(m.index, np.nan_to_num(pr) * np.nan_to_num(z)))


def run_cutoff(df: pd.DataFrame, gross_weekly: pd.Series, gross_daily: pd.DataFrame, first_sale: pd.Series,
               cutoff: date, scoreable_until: date) -> pd.DataFrame:
    """One cutoff: train as of ``cutoff``, return one row per (Style, target
    week) with the actual and every method's forecast."""
    trunc = df[df["order_date"] <= pd.Timestamp(cutoff)]
    last_date = trunc["order_date"].max().date()
    festival.calibrate(data._daily_gross_units(trunc))   # effects as fitted that day
    forecasts = lgbm_forecast.compute_design(trunc)

    status = trunc["order_status"].astype(str).str.strip().str.lower()
    gross = trunc[status.isin(data._GROSS_SALE_STATUSES)].copy()
    gross["DESIGN_NO"] = gross["DESIGN_NO"].astype(str).str.strip().str.upper()
    naive, _ = data._robust_runrate(gross, pd.Timestamp(last_date), "DESIGN_NO")

    served0 = data._forecast_week_start(last_date, 0)
    tsb = tsb_rates(gross_weekly, _monday(last_date) - timedelta(days=7), first_sale)
    gap = (served0 - model_first_week(last_date)).days // 7
    rows = []
    for k, (start, end, parts) in enumerate(data._report_week_parts(cutoff, HORIZON)):
        if end + timedelta(days=data.MATURATION_DAYS) > scoreable_until:
            break
        actual = gross_daily.loc[pd.Timestamp(start):pd.Timestamp(end)].sum()
        ly = pd.Timestamp(start - timedelta(weeks=52))
        last_year = gross_daily.loc[ly:pd.Timestamp(end - timedelta(weeks=52))].sum()
        tsb_days = sum(n * mult for _, n, mult in parts) / 7

        def model_only(weekly, nw):   # the run-rate for the days the model has no week for
            return sum((weekly[i] if 0 <= i < len(weekly) else nw * mult) * n / 7 for i, n, mult in parts)

        for design, fc in forecasts.items():
            weekly = (fc or {}).get("weekly") or []
            if not weekly:
                continue
            nw = float(naive.get(design, 0.0))
            aligned = weekly[gap:]
            runrate = data._report_week_value(parts, [], nw)
            old_enough = design in first_sale.index and first_sale[design] <= ly
            rows.append({
                "cutoff": cutoff, "design": design, "week": start, "horizon": k + 1,
                "actual": float(actual.get(design, 0.0)),
                "published": data._report_week_value(parts, weekly, nw),
                "published_aligned": data._report_week_value(parts, aligned, nw),
                "model": model_only(weekly, nw),
                "model_aligned": model_only(aligned, nw),
                "runrate": runrate,
                "last_year": float(last_year.get(design, 0.0)) if old_enough else runrate,
                "tsb": tsb.get(design, 0.0) * tsb_days,
            })
    out = pd.DataFrame(rows)
    print(f"[backtest] cutoff {cutoff} (data to {last_date}): {len(forecasts):,} Styles, "
          f"{out['horizon'].max() if len(out) else 0} weeks scored, model shift {gap} week(s)", file=sys.stderr)
    return out


def score(frame: pd.DataFrame) -> dict:
    act = frame["actual"].sum()
    out = {"actual": round(float(act))}
    for m in METHODS:
        err = (frame[m] - frame["actual"]).abs().sum()
        out[m] = {"accuracy": round(100 * (1 - err / act), 1) if act else None,
                  "bias": round(100 * (frame[m].sum() - act) / act, 1) if act else None}
    return out


def window_totals(scored: pd.DataFrame, weeks: int) -> pd.DataFrame:
    """Per (cutoff, Style): the total of its first ``weeks`` target weeks,
    only for cutoffs where all of them are scoreable."""
    part = scored[scored["horizon"] <= weeks]
    full = part.groupby("cutoff")["horizon"].transform("max") == weeks
    return part[full].groupby(["cutoff", "design", "tier"], as_index=False)[["actual"] + METHODS].sum()


def report(scored: pd.DataFrame) -> dict:
    rep = {"rows": len(scored), "cutoffs": sorted(str(c) for c in scored["cutoff"].unique())}
    rep["by_horizon"] = {int(h): score(g) for h, g in scored.groupby("horizon")}
    wk_units = scored.drop_duplicates(["week", "design"]).groupby("week")["actual"].sum()
    peak = set(wk_units[wk_units > 1.5 * wk_units.median()].index)
    rep["by_season"] = {n: score(g) for n, g in scored.groupby(
        scored["week"].map(lambda w: "peak weeks" if w in peak else "normal weeks"))}
    for weeks in (4, 13):
        tot = window_totals(scored, weeks)
        if tot.empty:
            continue
        rep[f"style_{weeks}w_total"] = score(tot)
        rep[f"style_{weeks}w_total_by_tier"] = {t: score(g) for t, g in tot.groupby("tier")}
        company = tot.groupby("cutoff", as_index=False)[["actual"] + METHODS].sum()
        rep[f"company_{weeks}w_total"] = score(company)
    return rep


def print_table(title: str, rows: dict) -> None:
    print(f"\n{title}")
    print(f"{'':<14}" + "".join(f"{m:>20}" for m in METHODS))
    for key, sc in rows.items():
        cells = "".join(
            f"{'-':>20}" if sc[m]['accuracy'] is None else f"{sc[m]['accuracy']:>9.1f}% {sc[m]['bias']:>+8.1f}%"
            for m in METHODS)
        print(f"{str(key):<14}{cells}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--cutoffs", type=int, default=8, help="how many past cutoff dates (default 8)")
    ap.add_argument("--every", type=int, default=27,
                    help="days between cutoffs (default 27: every weekday; a multiple of 7 tests one weekday only)")
    ap.add_argument("--refresh-data", action="store_true", help="fetch the sales history again")
    ap.add_argument("--set", action="append", default=[], metavar="MODULE.NAME=VALUE",
                    help="try a setting, e.g. lgbm_forecast._SEASONAL_FEATURES=true (VALUE is JSON; repeatable)")
    ap.add_argument("--label", default="", help="added to the result file names, to keep variants apart")
    args = ap.parse_args()
    for item in args.set:
        name, _, raw = item.partition("=")
        mod_name, _, attr = name.rpartition(".")
        mod = {"data": data, "lgbm_forecast": lgbm_forecast, "festival": festival}[mod_name]
        if not hasattr(mod, attr):
            raise SystemExit(f"unknown setting {name}")
        setattr(mod, attr, json.loads(raw))
        print(f"[backtest] {name} = {getattr(mod, attr)!r}", file=sys.stderr)

    df = load_sales(args.refresh_data)
    df["order_date"] = pd.to_datetime(df["order_date"])
    status = df["order_status"].astype(str).str.strip().str.lower()
    gross = df[status.isin(data._GROSS_SALE_STATUSES)].copy()
    gross["DESIGN_NO"] = gross["DESIGN_NO"].astype(str).str.strip().str.upper()
    gross["qty"] = pd.to_numeric(gross["qty"], errors="coerce").fillna(0)
    gross["_week"] = gross["order_date"].dt.normalize() - pd.to_timedelta(gross["order_date"].dt.weekday, unit="D")
    gross_weekly = gross.groupby(["DESIGN_NO", "_week"])["qty"].sum()
    gross_daily = gross.pivot_table(index=gross["order_date"].dt.normalize(), columns="DESIGN_NO", values="qty",
                                    aggfunc="sum").fillna(0).sort_index()
    first_sale = gross.groupby("DESIGN_NO")["order_date"].min()
    max_date = df["order_date"].max().date()

    cutoffs = pick_cutoffs(max_date, args.cutoffs, args.every)
    print(f"[backtest] {len(cutoffs)} cutoffs {cutoffs[0]} .. {cutoffs[-1]}, scored to {max_date}", file=sys.stderr)
    import catalog_style
    tier_of = {k.strip().upper(): (v or "Unclassified") for k, v in catalog_style.get_current_tier_map().items()}

    parts = []
    for cutoff in cutoffs:
        t0 = time.time()
        parts.append(run_cutoff(df, gross_weekly, gross_daily, first_sale, cutoff, max_date))
        print(f"[backtest]   {time.time() - t0:.0f}s", file=sys.stderr)
    scored = pd.concat(parts, ignore_index=True)
    scored["tier"] = scored["design"].map(tier_of).fillna("Unclassified")

    rep = report(scored)
    rep["generated"] = date.today().isoformat()
    rep["dataTo"] = max_date.isoformat()
    rep["settings"] = args.set
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = date.today().isoformat() + (f"_{args.label}" if args.label else "")
    (OUT_DIR / f"report_{stamp}.json").write_text(json.dumps(rep, indent=1))
    scored.to_parquet(OUT_DIR / f"scored_{stamp}.parquet", index=False)

    print("\nEach cell: accuracy (1 - WAPE) and bias (+ = forecast too high)")
    print_table("Per week ahead (one Style, one week)", rep["by_horizon"])
    print_table("Peak (over 1.5x the median week) and normal weeks", rep["by_season"])
    for weeks in (4, 13):
        if f"style_{weeks}w_total" in rep:
            print_table(f"Next {weeks} weeks' total", {
                "per Style": rep[f"style_{weeks}w_total"], "company": rep[f"company_{weeks}w_total"]})
            print_table(f"Next {weeks} weeks' total per Style, by tier", rep[f"style_{weeks}w_total_by_tier"])
    print(f"\n[backtest] saved {OUT_DIR / f'report_{stamp}.json'}", file=sys.stderr)


if __name__ == "__main__":
    main()
