"""Regression tests for the 2026-10-19 forecast fixes and data checks:
week-by-date matching, the published blend, no after-the-week model inputs,
no hard-coded ERP token, and the data-health warnings.

Run: python -m pytest api/tests/test_forecast_safeguards.py -v
"""
from __future__ import annotations

import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path

API = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(API))   # the api/ modules
os.environ["DEFER_INITIAL_LOAD"] = "1"   # import data.py without loading live data
os.environ.setdefault("DAILY_REFRESH", "off")

import pandas as pd
import pytest

import data


class _Monday(date):
    """date.today() = Monday 19 Oct 2026 (data through Sunday 18 Oct)."""
    @classmethod
    def today(cls):
        return cls(2026, 10, 19)


@pytest.fixture
def monday(monkeypatch):
    monkeypatch.setattr(data, "date", _Monday)
    monkeypatch.setattr(data, "SNAPSHOT_DATE", date(2026, 10, 18))
    monkeypatch.setattr(data, "_week_festival", lambda ws: (1.0, None))


def test_weekly_forecast_is_matched_to_its_week_by_date(monday):
    # series[w] = forecast of the week starting _forecast_week_start(snapshot, w):
    # 19 Oct, 26 Oct, 2 Nov, 9 Nov. On a Monday the 19 Oct week is the running
    # (historical) week; 26 Oct must get 200, not 100 (the old one-week shift).
    forecast, historical = data._build_week_points(3, 10.0, {}, [100.0, 200.0, 300.0, 400.0], {})
    assert [(p.date, p.qty) for p in forecast[:2]] == [("2026-10-26", 200), ("2026-11-02", 300)]
    # ...and the running week gets the model's forecast, not the run-rate (10).
    assert historical[-1].date == "2026-10-19" and historical[-1].forecast == 100


def test_published_blend_puts_festival_on_the_run_rate_only(monkeypatch):
    monkeypatch.setattr(data, "FORECAST_BLEND", 0.5)
    monkeypatch.setattr(data, "FESTIVAL_ON", "runrate")
    assert data._blend(100.0, 40.0, 1.5) == pytest.approx(0.5 * 100 + 0.5 * 40 * 1.5)
    assert data._blend(None, 40.0, 1.5) == pytest.approx(60.0)       # no model: run-rate x festival
    monkeypatch.setattr(data, "FESTIVAL_ON", "both")                 # the old formula, still selectable
    assert data._blend(100.0, 40.0, 1.5) == pytest.approx((50 + 20) * 1.5)


def test_models_have_no_inputs_known_only_after_the_week():
    src = (API / "lgbm_forecast.py").read_text(encoding="utf-8")
    blocks = re.findall(r"feature_cols = \((.*?)\n\s*\+ festival_cols\)", src, re.S)
    assert len(blocks) == 2, "expected the SKU and the style model's feature lists"
    for b in blocks:
        assert "promo_discount" not in b and "promotion_flag" not in b


def test_erp_token_is_not_hard_coded():
    src = (API / "live_source.py").read_text(encoding="utf-8")
    assert 'os.getenv("ERP_TOKEN", "")' in src


# --- data health ------------------------------------------------------------------
@pytest.fixture
def health(monkeypatch):
    """A quiet, complete load: 91 normal days of 1,000 units, data through yesterday."""
    snap = date.today() - timedelta(days=1)
    days = {(snap - timedelta(days=i)).isoformat(): 1000 for i in range(120)}
    monkeypatch.setattr(data, "SNAPSHOT_DATE", snap)
    monkeypatch.setattr(data, "_DAY_ACTUAL_GROSS", {"SKU-1": days})
    monkeypatch.setattr(data, "PLAN_ROWS", [])
    monkeypatch.setattr(data, "_LOADED_FROM", "live")
    monkeypatch.setattr(data, "_HEALTH_CACHE", None)
    monkeypatch.setattr(data, "_DATA_VERSION", -1)
    monkeypatch.setattr(data.festival_calendar, "events_overlapping", lambda a, b: [])
    monkeypatch.setattr(data.festival, "festival_factor", lambda d: (1.0, None))
    import live_source
    import weekly_log
    monkeypatch.setattr(live_source, "LAST_LOAD", {"sales_rows": 100, "sales_rows_expected": 100,
                                                   "master_ok": True, "wip_ok": True, "stock_ok": True})
    monkeypatch.setattr(weekly_log, "read", lambda style="", status="": [])
    import design_attributes
    import stock_log
    monkeypatch.setattr(design_attributes, "master_issues", lambda: [])
    monkeypatch.setattr(data.festival_calendar, "unconfirmed", lambda a, b: [])
    monkeypatch.setattr(stock_log, "days", lambda: [])
    return days, snap, live_source


def _codes():
    return {i["code"] for i in data.data_health()["issues"]}


def _two_sources(oms_last, today=date(2026, 11, 25)):
    """60 days of OMS 4,000 + WEBSITE 400 to yesterday; OMS's last days replaced."""
    rows = []
    for i in range(60):
        d = pd.Timestamp(today) - pd.Timedelta(days=60 - i)
        rows += [("S", d, 4000, "OMS"), ("S", d, 400, "WEBSITE")]
    df = pd.DataFrame(rows, columns=["product_sku_code", "order_date", "qty", "source"])
    oms = df.index[df["source"] == "OMS"][-len(oms_last):]
    df.loc[oms, "qty"] = oms_last
    return df


def test_day_with_no_orders_from_the_main_source_is_left_out(monkeypatch):
    monkeypatch.setattr(data, "_INCOMPLETE_DAYS", [])
    monkeypatch.setattr(data, "_INCOMPLETE_TRIMMED", False)
    monkeypatch.setattr(data, "_find_incomplete_days",
                        lambda df, f=data._find_incomplete_days: f(df, date(2026, 11, 25)))
    out = data._drop_incomplete_days(_two_sources([0]))
    assert out["order_date"].max() == pd.Timestamp("2026-11-23")
    assert data._INCOMPLETE_TRIMMED and data._INCOMPLETE_DAYS[0][:2] == ("2026-11-24", "OMS")
    # no rows at all for the source counts the same
    gone = _two_sources([0])
    gone = gone[~((gone["source"] == "OMS") & (gone["qty"] == 0))]
    assert data._drop_incomplete_days(gone)["order_date"].max() == pd.Timestamp("2026-11-23")
    # a longer gap is reported but not hidden
    gap = _two_sources([0, 0, 0, 0])
    assert len(data._drop_incomplete_days(gap)) == len(gap) and not data._INCOMPLETE_TRIMMED
    assert len(data._INCOMPLETE_DAYS) == 4


def test_quiet_days_and_small_sources_are_not_called_incomplete():
    today = date(2026, 11, 25)
    assert data._find_incomplete_days(_two_sources([1000]), today) == []   # post-festival low
    small = _two_sources([4000])
    small.loc[small.index[-1], "qty"] = 0                                    # WEBSITE, under 20%
    assert data._find_incomplete_days(small, today) == []


def test_missing_source_day_is_a_health_warning(health, monkeypatch):
    monkeypatch.setattr(data, "_INCOMPLETE_DAYS", [("2026-11-24", "OMS", 0, 4500)])
    monkeypatch.setattr(data, "_INCOMPLETE_TRIMMED", True)
    assert "source_day_missing" in _codes()


def test_clean_load_has_no_issues(health):
    assert _codes() == set()


def test_failed_erp_stock_is_an_error(health):
    _days, _snap, live_source = health
    live_source.LAST_LOAD["stock_ok"] = False
    issues = data.data_health()["issues"]
    assert issues[0]["code"] == "erp_stock_missing" and issues[0]["level"] == "error"


def test_incomplete_sales_download_is_an_error(health):
    _days, _snap, live_source = health
    live_source.LAST_LOAD["sales_rows"] = 90
    assert "sales_incomplete" in _codes()


def test_sale_spike_in_run_rate_and_missing_calendar_event_are_flagged(health):
    days, snap, _ls = health
    for i in (3, 4, 5):                                    # a 3-day sale, not in the calendar
        days[(snap - timedelta(days=i)).isoformat()] = 4000
    assert {"runrate_spike", "calendar_missing_event"} <= _codes()


def test_calendar_sale_with_normal_sales_is_flagged(health, monkeypatch):
    monkeypatch.setattr(data.festival, "festival_factor", lambda d: (1.5, "Some Sale"))
    assert "calendar_event_not_seen" in _codes()


def test_stale_data_is_flagged(health, monkeypatch):
    monkeypatch.setattr(data, "SNAPSHOT_DATE", date.today() - timedelta(days=5))
    assert "data_stale" in _codes()


def test_robust_runrate_drops_an_unlisted_catalogue_spike(monkeypatch):
    """A flash-sale day cannot lift every SKU's normal weekly baseline."""
    import pandas as pd

    start = pd.Timestamp("2026-01-01")
    days = pd.date_range(start, periods=21, freq="D")
    qty = [10.0] * len(days)
    qty[-1] = 100.0
    sales = pd.DataFrame({
        "order_date": days,
        "product_sku_code": ["A"] * len(days),
        "qty": qty,
    })
    monkeypatch.setattr(data, "RUNRATE_DAYS", 21)
    monkeypatch.setattr(data, "RUNRATE_MIN_CLEAN_DAYS", 14)
    monkeypatch.setattr(data.festival_calendar, "is_event_day", lambda _d: False)

    weekly, excluded = data._robust_runrate(sales, days[-1])

    assert weekly["A"] == pytest.approx(70.0)
    assert days[-1].date().isoformat() in excluded


# --- 2026-11-24 audit fixes --------------------------------------------------------
def _daily_sales(days, units):
    return pd.DataFrame({"order_date": days, "DESIGN_NO": "A", "qty": units})


@pytest.fixture
def no_events(monkeypatch):
    monkeypatch.setattr(data.festival, "festival_factor", lambda d: (1.0, None))
    monkeypatch.setattr(data, "RUNRATE_MODE", "smooth")


def test_smooth_runrate_of_constant_sales_is_the_weekly_total(no_events):
    days = pd.date_range("2026-01-01", periods=60)
    weekly, _ = data._robust_runrate(_daily_sales(days, 10.0), days[-1], "DESIGN_NO")
    assert weekly["A"] == pytest.approx(70.0)


def test_smooth_runrate_follows_a_new_level_and_never_jumps(no_events):
    days = pd.date_range("2026-01-01", periods=90)
    sales = _daily_sales(days, [30.0] * 60 + [10.0] * 30)
    rates = [data._robust_runrate(sales[sales["order_date"] <= d], d, "DESIGN_NO")[0]["A"] for d in days[59:]]
    assert rates[-1] < 95   # 30 days at 10/day: close to 70, far below the old 210
    assert max(abs(a - b) / a for a, b in zip(rates, rates[1:])) < 0.15


def test_smooth_runrate_removes_the_festival_uplift(monkeypatch):
    days = pd.date_range("2026-01-01", periods=60)
    fest = {d.date() for d in days[-20:]}
    monkeypatch.setattr(data, "RUNRATE_MODE", "smooth")
    monkeypatch.setattr(data.festival, "festival_factor", lambda d: (3.0, "Sale") if d in fest else (1.0, None))
    weekly, _ = data._robust_runrate(_daily_sales(days, [10.0] * 40 + [30.0] * 20), days[-1], "DESIGN_NO")
    assert weekly["A"] == pytest.approx(70.0)


def test_erp_failure_uses_the_last_good_copy_not_zero(monkeypatch, tmp_path):
    import live_source
    monkeypatch.setattr(live_source, "_erp_copy", lambda v: tmp_path / f"{v}.lastgood")
    monkeypatch.setattr(live_source, "STALE_VIEWS", {})
    good = pd.DataFrame({"X": [1, 2]})
    monkeypatch.setattr(live_source, "_fetch_erp_view_now", lambda v, **k: good)
    live_source.fetch_erp_view("V")
    assert not live_source.STALE_VIEWS
    monkeypatch.setattr(live_source, "_fetch_erp_view_now", lambda v, **k: pd.DataFrame())
    assert live_source.fetch_erp_view("V")["X"].tolist() == [1, 2]
    assert "V" in live_source.STALE_VIEWS


def test_expired_erp_copy_is_not_used(monkeypatch, tmp_path):
    import os
    import live_source
    path = tmp_path / "V.lastgood"
    pd.DataFrame({"X": [1]}).to_pickle(path, compression=None)
    os.utime(path, (1, 1))
    monkeypatch.setattr(live_source, "_erp_copy", lambda v: path)
    monkeypatch.setattr(live_source, "_fetch_erp_view_now", lambda v, **k: pd.DataFrame())
    assert live_source.fetch_erp_view("V").empty


def test_stale_erp_stock_is_a_warning_not_a_zero_stock_error(health):
    _d, _s, live_source = health
    live_source.LAST_LOAD.update(stock_ok=False, stock_stale=True)
    assert _codes() == {"erp_stale"}


def test_last_good_load_survives_mixed_types(monkeypatch, tmp_path):
    monkeypatch.setattr(data, "_LAST_GOOD_FILE", tmp_path / "x.parquet")
    data._save_last_good(pd.DataFrame({"qty": [1, "2"], "city": ["a", 5], "order_date": pd.to_datetime(["2026-01-01"] * 2)}))
    back = pd.read_parquet(tmp_path / "x.parquet")
    assert back["qty"].sum() == 3 and back["city"].tolist() == ["a", "5"]


def test_master_check_reports_duplicates_and_removed_styles(monkeypatch, tmp_path):
    import design_attributes as da
    monkeypatch.setattr(da, "_ROWCOUNT_FILE", tmp_path / "rows.json")
    da._check_master(pd.DataFrame({"STYLE NO": ["A", "B"]}), [])
    titles = " ".join(t for _l, t, _d in da._check_master(pd.DataFrame({"STYLE NO": ["A", "A"]}), []))
    assert "listed twice" in titles and "removed" in titles


def test_dupatta_columns_reach_the_model_attributes():
    import design_attributes as da
    import lgbm_forecast as lf
    assert set(lf._DUPATTA_ATTR_COLS.values()) <= set(da.FORECAST_ATTR_COLS)
    assert set(lf._DUPATTA_ATTR_COLS.values()) <= set(da._ATTR_COLS)
    header = (API.parent / "SKU_Master_Data_Final_Cleaned.csv").read_text(encoding="utf-8-sig").splitlines()[0]
    assert set(lf._DUPATTA_ATTR_COLS.values()) <= set(header.split(","))


def test_trailing_cap_cuts_a_spike_but_not_growth(monkeypatch):
    import festival
    import lgbm_forecast as lf
    monkeypatch.setattr(festival, "week_signal", lambda d: (1.0, None, 99))
    weeks = pd.date_range("2026-01-05", periods=20, freq="W-MON")
    grow = pd.DataFrame({"i": "G", "w": weeks, "y": [50.0 * 1.3 ** k for k in range(20)]})
    spike = pd.DataFrame({"i": "S", "w": weeks, "y": [50.0] * 19 + [1000.0]})
    out = lf._cap_trailing(pd.concat([grow, spike]), "i", "w", "y")
    assert out[out.i == "G"].y.tolist() == pytest.approx(grow.y.tolist())
    assert out[out.i == "S"].y.iloc[-1] == pytest.approx(150.0)


@pytest.mark.parametrize("today,snapshot,week,expected", [
    # 13 model weeks end Sun 14 Mar; Mar W2 is 8-15 Mar (2026-12-10, user-reported).
    (date(2026, 12, 10), date(2026, 12, 9), "2027-03-08", 80),
    # Tue 15 Dec: Mar W3 (16-23) enters the 3-month window, the 13 weeks end 21 Mar.
    (date(2026, 12, 15), date(2026, 12, 14), "2027-03-16", 80),
])
def test_week_is_complete_and_frozen_as_soon_as_it_is_forecast(monkeypatch, tmp_path, today, snapshot, week, expected):
    from types import SimpleNamespace as NS
    import forecast_freeze as ff

    class _Day(date):
        @classmethod
        def today(cls):
            return cls(today.year, today.month, today.day)

    monkeypatch.setattr(data, "date", _Day)
    monkeypatch.setattr(ff, "_DB", tmp_path / "freeze.sqlite")
    monkeypatch.setattr(data, "SNAPSHOT_DATE", snapshot)
    row = NS(skuCode="A-M", designNo="A", subCategory="Kurta", category="Kurta", inventoryQty=100, wipQty=0,
             launchDate="", daysSinceLaunch=-1)
    monkeypatch.setattr(data, "PLAN_ROWS", [row])
    monkeypatch.setattr(data, "PLAN_BY_SKU", {"A-M": row})
    monkeypatch.setattr(data, "_DAY_ACTUAL_GROSS", {"A-M": {   # 10 a day, as the forecast
        (snapshot - timedelta(days=i)).isoformat(): 10 for i in range(60)}})
    monkeypatch.setattr(data.festival, "festival_factor", lambda d: (1.0, None))
    monkeypatch.setattr(data, "get_festival_outlook",
                        lambda *a, **k: data.FestivalOutlook(upcomingFestival=None, upcomingSale=None))
    monkeypatch.setattr(data, "_aggregate_group_series", lambda skus, gross=False: (70.0, {}, [70.0] * 40, {}))

    grid = data._compute_weekly_grid("style", 13, 50)
    cell = grid.rows[0].cells[week]
    assert cell.liveForecast == expected          # all 8 days at 10 a day, none missing
    assert cell.frozenForecast == expected        # shown in Frozen the same day
    later = [c for w, c in grid.rows[0].cells.items() if w > week]
    assert all(c.liveForecast == 0 and c.frozenForecast is None for c in later)   # no placeholder frozen
    assert grid.rows[0].futureForecastTotal == 13 * 70   # Suggested Production still covers 13 weeks
    assert grid.rows[0].frozenFutureForecastTotal == 13 * 70

    # The frozen value never changes after that; Latest does.
    monkeypatch.setattr(data, "_aggregate_group_series", lambda skus, gross=False: (70.0, {}, [140.0] * 40, {}))
    cell = data._compute_weekly_grid("style", 13, 50).rows[0].cells[week]
    assert (cell.liveForecast, cell.frozenForecast) == (2 * expected, expected)


def _assemble_with(monkeypatch, plan, inv, stale):
    import live_source as ls
    sales = pd.DataFrame({"order_date": ["2026-12-01"], "product_sku_code": ["417-03-M"], "listing_sku_code": ["x"],
                          "channel_name": ["Myntra"], "order_status": ["delivered"], "qty": [1]})
    monkeypatch.setattr(ls, "fetch_sales_bigquery", lambda *a, **k: sales.reindex(
        columns=list(dict.fromkeys([*sales.columns, *ls._FINAL_COLS]))
    ).drop(columns=["TOTAL_WIP_QTY", "PENDING_QTY_PIECES", "DESIGN_NO", "DESIGN_GROUP", "CATALOG_NAME", "COLOR",
                    "LAUNCH_DATE", "SECTION"], errors="ignore"))
    monkeypatch.setattr(ls, "fetch_master", lambda: pd.DataFrame())
    monkeypatch.setattr(ls, "fetch_planning", lambda: plan)
    monkeypatch.setattr(ls, "fetch_inventory", lambda: inv)
    monkeypatch.setattr(ls, "STALE_VIEWS", stale)
    monkeypatch.setattr(ls, "LAST_LOAD", {})
    row = ls.assemble().iloc[0]
    return int(row["PENDING_QTY_PIECES"]), int(row["TOTAL_WIP_QTY"]), dict(ls.LAST_LOAD)


def test_stale_erp_copy_still_counts_as_stock(monkeypatch):
    """2026-12-10: the last good copy was loaded, then emptied - stock became 0
    and Suggested Production the whole forecast."""
    import live_source as ls
    plan = pd.DataFrame({"PLAN_DESIGN_NAME": ["417-03"], "PLAN_SIZE": ["M"], "PLAN_IN_HOUSE_QTY_WIP": [7]})
    inv = pd.DataFrame({"INV_DESIGN_NO": ["417-03"], "INV_SIZE": ["M"], "INV_PENDING_QTY_PIECES": [40]})
    stock, wip, load = _assemble_with(monkeypatch, plan.copy(), inv.copy(), {})
    assert (stock, wip, load["stock_ok"], load["wip_ok"]) == (40, 7, True, True)
    stock, wip, load = _assemble_with(monkeypatch, plan, inv, {ls.VIEW_PLANNING: 1.0, ls.VIEW_INVENTORY: 1.0})
    assert (stock, wip) == (40, 7)
    assert load["stock_stale"] and load["wip_stale"] and not load["stock_ok"]


def test_missing_erp_views_load_as_zero_and_are_flagged(monkeypatch):
    stock, wip, load = _assemble_with(monkeypatch, pd.DataFrame(), pd.DataFrame(), {})
    assert (stock, wip, load["stock_ok"], load["wip_ok"]) == (0, 0, False, False)


def test_cloud_copy_of_an_erp_view_keeps_its_age(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    from types import SimpleNamespace as NS
    import cache_sync
    old = datetime(2026, 12, 1, tzinfo=timezone.utc)
    blob = NS(name="erp_V.lastgood", updated=old, download_to_filename=lambda p: Path(p).write_bytes(b"x"))
    monkeypatch.setattr(cache_sync, "BUCKET", "b")
    monkeypatch.setattr(cache_sync, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(cache_sync, "_bucket", lambda: NS(list_blobs=lambda: [blob]))
    cache_sync.download_recent()
    assert (tmp_path / blob.name).stat().st_mtime == old.timestamp()


# --- the forecast is made from completed report weeks only (2026-12-11) ------- #

@pytest.mark.parametrize("snapshot,through", [
    (date(2026, 12, 7), date(2026, 11, 30)),     # week 1-7 ended, its next day not in yet
    (date(2026, 12, 8), date(2026, 12, 7)),
    (date(2026, 12, 10), date(2026, 12, 7)),     # mid-week: still the last completed week
    (date(2026, 12, 15), date(2026, 12, 7)),
    (date(2026, 12, 16), date(2026, 12, 15)),
    (date(2026, 12, 24), date(2026, 12, 23)),
    (date(2027, 1, 1), date(2026, 12, 31)),
    (date(2027, 3, 1), date(2027, 2, 28)),
])
def test_forecast_uses_completed_report_weeks_only(snapshot, through):
    assert data._forecast_through(snapshot) == through


def _running_week_forecast(monkeypatch, snapshot, naive, model):
    """Style A's held forecast of the model weeks 7-13 and 14-20 Dec on ``snapshot``."""
    monkeypatch.setattr(data, "SNAPSHOT_DATE", snapshot)
    shift = (data._forecast_week_start(snapshot, 0) - data._forecast_week_start(date(2026, 12, 7), 0)).days // 7
    series = data._design_weekly_series_preferred(
        "A", ["A-M"], {}, {"A": {"weekly": [model] * (39 - shift)}}, {"A-M": naive})
    held = data._LATEST_HOLD["A"]
    return held["2026-12-07"], held["2026-12-14"], round(sum(series[:4]), 6)


def test_forecast_holds_all_week_and_renews_when_the_week_completes(monkeypatch):
    monkeypatch.setattr(data.festival, "festival_factor", lambda d: (1.0, None))
    monkeypatch.setattr(data.festival, "season_ramp", lambda a, b: 1.0)
    monkeypatch.setattr(data, "_LATEST_HOLD", {})
    monkeypatch.setattr(data, "_LATEST_HOLD_ON", "")
    monkeypatch.setattr(data, "_LATEST_HOLD_THROUGH", "")
    monkeypatch.setattr(data, "_set_plan", lambda result: None)
    monkeypatch.setattr(data, "_load_real_plan", lambda *a, **k: None)
    for name in ("ACTIVE_FORECAST_MODEL", "_ACTIVE_FORECASTS", "_FC_WEEKLY_DESIGN", "FORECAST_SNAPSHOT"):
        monkeypatch.setattr(data, name, getattr(data, name))

    def publish(snapshot, model_day):
        monkeypatch.setattr(data, "_snapshot_of", lambda df: snapshot)
        data._publish_model_plan(None, {}, {}, model_day)
        return data._LATEST_HOLD_THROUGH

    assert publish(date(2026, 12, 8), "2026-12-07") == "2026-12-07"
    first = _running_week_forecast(monkeypatch, date(2026, 12, 8), 70.0, 70.0)
    # Daily refreshes of the same week: later cancellations, even over a Monday, change nothing.
    for day in (9, 13, 14, 15):
        publish(date(2026, 12, day), "2026-12-07")
        assert _running_week_forecast(monkeypatch, date(2026, 12, day), 50.0, 50.0)[:2] == first[:2]
    # The week completes: the old forecast stays until the new week's model is ready.
    publish(date(2026, 12, 16), "2026-12-07")
    assert data._LATEST_HOLD["A"]["2026-12-14"] == first[1]
    assert publish(date(2026, 12, 16), "2026-12-15") == "2026-12-15" and data._LATEST_HOLD == {}
    # A fallback to older data never brings an older forecast back.
    data._LATEST_HOLD["A"] = {"2026-12-21": 5.0}
    publish(date(2026, 12, 10), "2026-12-07")
    assert data._LATEST_HOLD == {"A": {"2026-12-21": 5.0}} and data._LATEST_HOLD_THROUGH == "2026-12-15"


def test_run_rate_ignores_the_running_week(monkeypatch):
    monkeypatch.setattr(data.festival, "festival_factor", lambda d: (1.0, None))
    days = [date(2026, 12, 10) - timedelta(days=i) for i in range(70)]
    df = pd.DataFrame({"order_date": pd.to_datetime(days), "DESIGN_NO": "A",
                       "qty": [1000 if d > date(2026, 12, 7) else 10 for d in days]})
    weekly, _ = data._robust_runrate(df, pd.Timestamp(data._forecast_through(date(2026, 12, 10))), "DESIGN_NO")
    assert weekly["A"] == pytest.approx(70.0)


# --- the backtest follows the same report weeks (2026-12-11) ------------------ #

def test_backtest_value_is_the_one_the_dashboard_shows(monkeypatch, tmp_path):
    from types import SimpleNamespace as NS
    import forecast_freeze as ff

    class _Day(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 9)

    snapshot, through = date(2026, 12, 8), date(2026, 12, 7)
    monkeypatch.setattr(data, "date", _Day)
    monkeypatch.setattr(ff, "_DB", tmp_path / "freeze.sqlite")
    monkeypatch.setattr(data, "SNAPSHOT_DATE", snapshot)
    monkeypatch.setattr(data, "_LATEST_HOLD", {})
    monkeypatch.setattr(data.festival, "festival_factor", lambda d: (1.0 + d.day / 100, None))
    monkeypatch.setattr(data.festival, "season_ramp", lambda a, b: 1.0 + (b - a).days / 1000)
    row = NS(skuCode="A-M", designNo="A", subCategory="Kurta", category="Kurta", inventoryQty=0, wipQty=0,
             launchDate="", daysSinceLaunch=-1)
    model = [5000.0 + 100 * i for i in range(40)]
    monkeypatch.setattr(data, "PLAN_ROWS", [row])
    monkeypatch.setattr(data, "PLAN_BY_SKU", {"A-M": row})
    monkeypatch.setattr(data, "_NAIVE_WEEK", {"A-M": 4000.0})
    monkeypatch.setattr(data, "_FC_WEEKLY", {})
    monkeypatch.setattr(data, "_FC_WEEKLY_DESIGN", {"A": {"weekly": model}})
    monkeypatch.setattr(data, "DESIGN_MODEL_HIST", {})
    monkeypatch.setattr(data, "_DAY_ACTUAL_GROSS", {})
    monkeypatch.setattr(data, "_WEEK_ACTUAL_GROSS", {})
    monkeypatch.setattr(data, "get_festival_outlook",
                        lambda *a, **k: data.FestivalOutlook(upcomingFestival=None, upcomingSale=None))
    cells = data._compute_weekly_grid("style", 13, 50).rows[0].cells
    parts = data._report_week_parts(through, 12)
    assert [p[0] for p in parts[:4]] == [date(2026, 12, 8), date(2026, 12, 16), date(2026, 12, 24), date(2027, 1, 1)]
    for start, _end, week in parts:
        assert cells[start.isoformat()].liveForecast == pytest.approx(
            data._report_week_value(week, model, 4000.0), abs=2)   # the grid rounds each model week


def test_backtest_scores_completed_report_weeks(monkeypatch, tmp_path):
    import json
    import lgbm_forecast
    monkeypatch.setattr(data.festival, "festival_factor", lambda d: (1.0, None))
    monkeypatch.setattr(data.festival, "season_ramp", lambda a, b: 1.0)
    monkeypatch.setattr(data, "__file__", str(tmp_path / "data.py"))
    monkeypatch.setattr(data, "_tier_accuracy_breakdown", lambda wd: {"weeks": sorted({w for _, w in wd})})
    (tmp_path / ".cache").mkdir()
    ver = lgbm_forecast._DESIGN_CACHE_VERSION
    # A daily file inside a running week must not be scored as its own forecast.
    for day in ("2026-10-31", "2026-11-05"):
        (tmp_path / ".cache" / f"lgbm_design_forecasts_{ver}_{day}.json").write_text(
            json.dumps({"A": {"weekly": [70.0] * 40}}))
    days = pd.date_range("2026-08-01", "2026-12-10")
    sales = pd.DataFrame({"order_date": days, "DESIGN_NO": "A", "qty": 10.0})   # 10 a day: a perfect forecast
    pct, used, hist, tiers = data._backtest_design_model_accuracy(sales, pd.Timestamp("2026-12-10"))
    # 1-7 Dec ended, but its sales have not matured (MATURATION_DAYS).
    assert tiers["weeks"] == ["2026-11-01", "2026-11-08", "2026-11-16", "2026-11-24"]
    assert (pct, used) == (100, 4)
    assert data.DESIGN_HORIZON_DETAIL[1] == {"accuracy": 100.0, "bias": 0.0, "actualUnits": 300}
    assert data.DESIGN_HORIZON_DETAIL[4]["actualUnits"] == 70 and 5 not in data.DESIGN_HORIZON_DETAIL
    assert all(date.fromisoformat(m).weekday() == 0 and v == pytest.approx(70.0) for m, v in hist["A"].items())


def test_backtest_without_saved_forecasts(monkeypatch, tmp_path):
    monkeypatch.setattr(data, "__file__", str(tmp_path / "data.py"))
    sales = pd.DataFrame({"order_date": pd.date_range("2026-11-01", "2026-12-10"), "DESIGN_NO": "A", "qty": 1.0})
    assert data._backtest_design_model_accuracy(sales, pd.Timestamp("2026-12-10"))[:3] == (0, 0, {})
