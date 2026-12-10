"""Tests for the Diwali-aligned festive-season build-up (festival.season_ramp,
data._forecast_mult), 2026-11-26.

Run: python -m pytest api/tests/test_festival_season.py -v
"""
from __future__ import annotations

import os
import sys
from datetime import date, timedelta
from pathlib import Path

API = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(API))
os.environ["DEFER_INITIAL_LOAD"] = "1"
os.environ.setdefault("DAILY_REFRESH", "off")

import pandas as pd
import pytest

import data
import festival

DIWALI = date(2025, 10, 20)


def _season_sales(peak: float = 3.0) -> pd.Series:
    """100 units a day, rising to ``peak``x from 30 to 10 days before Diwali."""
    days = pd.date_range("2025-03-18", "2026-02-28", freq="D")
    units = []
    for d in days:
        r = (d.date() - DIWALI).days
        units.append(100.0 * (peak if -30 <= r <= -10 else 1.0))
    return pd.Series(units, index=days)


@pytest.fixture
def one_diwali(monkeypatch):
    monkeypatch.setattr(festival, "_DIWALIS", [DIWALI, date(2026, 11, 8)])
    monkeypatch.setattr(festival, "_SEASON_CURVE", {})
    yield


def test_curve_fitted_only_from_completed_seasons(one_diwali):
    curve = festival.fit_season_curve(_season_sales())
    assert curve, "the 2025 season lies inside the data"
    assert curve[-20] > 2.5          # the build-up
    assert curve[-100] == pytest.approx(1.0, abs=0.05)
    # Data ending before the season is over: nothing to fit.
    assert festival.fit_season_curve(_season_sales()[:"2025-11-01"]) == {}


def test_ramp_lifts_weeks_ahead_of_the_peak(one_diwali, monkeypatch):
    monkeypatch.setattr(festival, "_SEASON_CURVE", festival.fit_season_curve(_season_sales()))
    # Forecast made 60 days before the 2026 Diwali, for the week 20 days before.
    d26 = date(2026, 11, 8)
    up = festival.season_ramp(d26 - timedelta(days=60), d26 - timedelta(days=20))
    assert up > 2.0
    # Made at the peak, for the week after Diwali: the level falls back.
    down = festival.season_ramp(d26 - timedelta(days=15), d26 + timedelta(days=5))
    assert down < 0.6
    # Far from any Diwali: no effect.
    assert festival.season_ramp(date(2026, 4, 1), date(2026, 4, 20)) == 1.0


def test_no_extrapolation_past_the_curve(one_diwali, monkeypatch):
    """Made just after Diwali for weeks past the curve's end (+45 days): the
    curve says nothing there, so no seasonal cut (was a flat ~0.84)."""
    curve = {r: 1.0 for r in range(festival.SEASON_LO, festival.SEASON_HI + 1)}
    curve.update({r: 1.2 for r in range(0, festival.SEASON_HI + 1)})
    monkeypatch.setattr(festival, "_SEASON_CURVE", curve)
    d26 = date(2026, 11, 8)
    as_of = d26 + timedelta(days=14)
    assert festival.season_ramp(as_of, d26 + timedelta(days=30)) == pytest.approx(1.0)   # inside: 1.2/1.2
    assert festival.season_ramp(as_of, d26 + timedelta(days=60)) == 1.0                  # past the end
    assert festival.season_ramp(as_of, date(2027, 2, 1)) == 1.0


def test_no_curve_means_no_effect(one_diwali):
    assert festival.season_ramp(date(2026, 9, 1), date(2026, 10, 15)) == 1.0


def test_forecast_mult_strength(one_diwali, monkeypatch):
    monkeypatch.setattr(festival, "_SEASON_CURVE", festival.fit_season_curve(_season_sales()))
    as_of, week = date(2026, 9, 9), date(2026, 10, 19)
    fest = data._week_festival(week)[0]
    ramp = festival.season_ramp(as_of, week)
    monkeypatch.setattr(data, "SEASON_RAMP_K", 0.0)
    assert data._forecast_mult(as_of, week) == pytest.approx(fest)
    monkeypatch.setattr(data, "SEASON_RAMP_K", 0.5)
    assert data._forecast_mult(as_of, week) == pytest.approx(fest * ramp ** 0.5)


def test_forecast_mult_down_strength(one_diwali, monkeypatch):
    """After the peak the ramp is < 1 and uses SEASON_RAMP_K_DOWN."""
    monkeypatch.setattr(festival, "_SEASON_CURVE", festival.fit_season_curve(_season_sales()))
    d26 = date(2026, 11, 8)
    as_of, week = d26 - timedelta(days=15), d26 + timedelta(days=5)
    fest = data._week_festival(week)[0]
    ramp = festival.season_ramp(as_of, week)
    assert ramp < 1.0
    monkeypatch.setattr(data, "SEASON_RAMP_K", 0.25)
    monkeypatch.setattr(data, "SEASON_RAMP_K_DOWN", 1.0)
    assert data._forecast_mult(as_of, week) == pytest.approx(fest * ramp)
    monkeypatch.setattr(data, "SEASON_RAMP_K_DOWN", 0.25)
    assert data._forecast_mult(as_of, week) == pytest.approx(fest * ramp ** 0.25)
