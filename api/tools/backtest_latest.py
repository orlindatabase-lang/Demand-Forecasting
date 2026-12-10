"""Backtest of the dashboard's Latest forecast for every finished week
(2026-11-23, user-requested: "Run the Back test for Latest one for all week").

For each W1..W4 calendar week of the Weekly Sales grid (1-7, 8-15, 16-23,
24-end), it rebuilds the Latest forecast as made the day before the week
started: the sales history is cut at that day, the festival effects re-fitted,
lgbm_forecast.compute_design() trained and the published value built
(data._blend: model + run-rate x festival multiplier). Each Mon-Sun forecast
week is spread evenly over its 7 days and re-summed per calendar week, as the
grid does. Days in the cut-off day's own Mon-Sun week (not served by the
model) take the first served week's value.

Scored against the real Gross units, per week:
  company   accuracy of the TOTAL row  = 1 - |Latest - actual| / actual
  per Style accuracy over Styles     = 1 - sum|Latest - actual| / sum actual
with the run-rate alone and the same week last year as baselines.

Read-only: no production file, cache or model is changed. Uses the sales
history cached by backtest_report.py (api/.cache/backtest/sales.parquet).

Run (from the repo root):
    venv/Scripts/python.exe api/tools/backtest_latest.py                  # every week from 2025-07-01
    venv/Scripts/python.exe api/tools/backtest_latest.py --start 2026-01-01
    venv/Scripts/python.exe api/tools/backtest_latest.py --refresh-data   # fetch the sales history again
Results: api/.cache/backtest/latest_<date>.csv (per week) and
latest_styles_<date>.parquet (per Style and week).
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_report as br  # noqa: E402  (sets DEFER_INITIAL_LOAD / DAILY_REFRESH)

import pandas as pd  # noqa: E402

data, festival, lgbm_forecast = br.data, br.festival, br.lgbm_forecast


def calendar_weeks(start: date, last_end: date) -> list[tuple[date, date]]:
    out, y, m = [], start.year, start.month
    while date(y, m, 1) <= last_end:
        out += [c for c in data._month_chunks(y, m) if c[0] >= start and c[1] <= last_end]
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def run_week(df, gross, gross_daily, gross_weekly, first_sale, c_start, c_end) -> pd.DataFrame:
    cutoff = c_start - timedelta(days=1)
    trunc = df[df["order_date"] <= pd.Timestamp(cutoff)]
    last_date = trunc["order_date"].max().date()
    festival.calibrate(data._daily_gross_units(trunc))
    forecasts = lgbm_forecast.compute_design(trunc)
    g = gross[gross["order_date"] <= pd.Timestamp(last_date)]
    naive, _ = data._robust_runrate(g, pd.Timestamp(last_date), "DESIGN_NO")

    served0 = data._forecast_week_start(last_date, 0)
    days = [c_start + timedelta(days=i) for i in range((c_end - c_start).days + 1)]
    # Mon-Sun week -> number of this calendar week's days in it
    parts: dict[date, int] = {}
    for d in days:
        mon = d - timedelta(days=d.weekday())
        parts[mon] = parts.get(mon, 0) + 1

    rows = []
    for design, fc in forecasts.items():
        weekly = (fc or {}).get("weekly") or []
        if not weekly:
            continue
        nw = float(naive.get(design, 0.0))
        pub = rr = ly = model = base = 0.0
        for mon, n in parts.items():
            k = max(0, (mon - served0).days // 7)
            mult = data._forecast_mult(last_date, mon)   # festival x season build-up, as served
            m = weekly[k] if k < len(weekly) else None
            pub += data._blend(m, nw, mult) * n / 7
            rr += data._blend(None, nw, mult) * n / 7
            # Raw parts, so any blend weight / festival strength can be scored
            # afterwards without retraining (model: the run-rate where none).
            model += (m if m is not None else nw * mult) * n / 7
            base += nw * n / 7
        ly_days = [d - timedelta(weeks=52) for d in days]
        old = design in first_sale.index and first_sale[design] <= pd.Timestamp(ly_days[0])
        ly = float(sum(gross_daily.get((design, pd.Timestamp(d)), 0.0) for d in ly_days)) if old else rr
        act = float(sum(gross_daily.get((design, pd.Timestamp(d)), 0.0) for d in days))
        rows.append({"week": c_start, "design": design, "actual": act,
                     "latest": pub, "runrate": rr, "last_year": ly,
                     "model": model, "runrate_base": base})
    return pd.DataFrame(rows)


def acc(f: float, a: float) -> float | None:
    return round(100 * (1 - abs(f - a) / a), 1) if a else None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--start", default="2025-07-01", help="first calendar week start (default 2025-07-01)")
    ap.add_argument("--refresh-data", action="store_true", help="fetch the sales history again")
    args = ap.parse_args()

    df = br.load_sales(args.refresh_data)
    df["order_date"] = pd.to_datetime(df["order_date"])
    status = df["order_status"].astype(str).str.strip().str.lower()
    gross = df[status.isin(data._GROSS_SALE_STATUSES)].copy()
    gross["DESIGN_NO"] = gross["DESIGN_NO"].astype(str).str.strip().str.upper()
    gross["qty"] = pd.to_numeric(gross["qty"], errors="coerce").fillna(0)
    gross_daily = gross.groupby(["DESIGN_NO", gross["order_date"].dt.normalize()])["qty"].sum()
    first_sale = gross.groupby("DESIGN_NO")["order_date"].min()
    max_date = df["order_date"].max().date()

    weeks = calendar_weeks(date.fromisoformat(args.start), max_date)
    print(f"[latest] {len(weeks)} weeks {weeks[0][0]} .. {weeks[-1][1]}, data to {max_date}", file=sys.stderr)

    parts, summary = [], []
    for c_start, c_end in weeks:
        t0 = time.time()
        part = run_week(df, gross, gross_daily, None, first_sale, c_start, c_end)
        parts.append(part)
        a = part["actual"].sum()
        row = {"week": f"{c_start:%b %Y} W{[c[0] for c in data._month_chunks(c_start.year, c_start.month)].index(c_start) + 1}",
               "start": c_start.isoformat(), "actual": round(a)}
        for m in ("latest", "runrate", "last_year"):
            row[m] = round(part[m].sum())
            row[f"{m}_acc"] = acc(part[m].sum(), a)
            row[f"{m}_style_acc"] = round(100 * (1 - (part[m] - part["actual"]).abs().sum() / a), 1) if a else None
        summary.append(row)
        print(f"[latest] {row['week']:<14} actual {row['actual']:>8,}  latest {row['latest']:>8,} "
              f"({row['latest_acc']}%)  {time.time() - t0:.0f}s", file=sys.stderr, flush=True)

    out = pd.DataFrame(summary)
    styles = pd.concat(parts, ignore_index=True)
    stamp = date.today().isoformat()
    br.OUT_DIR.mkdir(parents=True, exist_ok=True)
    out.to_csv(br.OUT_DIR / f"latest_{stamp}.csv", index=False)
    styles.to_parquet(br.OUT_DIR / f"latest_styles_{stamp}.parquet", index=False)

    print(f"\n{'week':<14}{'actual':>9}{'latest':>9}{'acc':>7}{'style acc':>10}"
          f"{'runrate':>9}{'acc':>7}{'last yr':>9}{'acc':>7}")
    for r in summary:
        print(f"{r['week']:<14}{r['actual']:>9,}{r['latest']:>9,}{r['latest_acc']:>6}%{r['latest_style_acc']:>9}%"
              f"{r['runrate']:>9,}{r['runrate_acc']:>6}%{r['last_year']:>9,}{r['last_year_acc']:>6}%")
    a = styles["actual"].sum()
    print("\nAll weeks:")
    for m in ("latest", "runrate", "last_year"):
        wk = out[f"{m}_acc"].dropna()
        print(f"  {m:<10} avg company acc {wk.mean():5.1f}%   median {wk.median():5.1f}%   "
              f"per-Style acc {100 * (1 - (styles[m] - styles['actual']).abs().sum() / a):5.1f}%   "
              f"bias {100 * (styles[m].sum() - a) / a:+5.1f}%")
    print(f"\n[latest] saved {br.OUT_DIR / f'latest_{stamp}.csv'}", file=sys.stderr)


if __name__ == "__main__":
    main()
