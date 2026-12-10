"""Tests for GET /api/designs (design_suggest.get_design_catalog), 2026-12-02.

Run: python -m pytest api/tests/test_design_catalog.py -v
"""
from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("DEFER_INITIAL_LOAD", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # the api/ modules

import pandas as pd  # noqa: E402
import pytest  # noqa: E402

import catalog_style  # noqa: E402
import data  # noqa: E402
import design_suggest  # noqa: E402

SNAP = date(2026, 11, 30)


@pytest.fixture
def catalog(monkeypatch):
    attrs = pd.DataFrame([
        {"style": "084-01", "subCategory": "Kurta Set", "colour": "Blue", "fabric": "Cotton", "neck": "Round Neck", "sleeve": "3/4 Sleeve", "embroidery": "Coding + Sequence"},
        {"style": "100-02", "subCategory": "Kurti", "colour": "", "fabric": "Rayon", "neck": "", "sleeve": "", "embroidery": ""},
    ])
    sales = pd.DataFrame({
        "DESIGN_NO": ["084-01", "084-01", "100-02", "200-01"],
        "order_date": pd.to_datetime(["2026-01-10", "2026-11-20", "2026-11-01", "2026-06-01"]),
    })
    rows = [SimpleNamespace(designNo="084-01", launchDate="2026-01-05"),
            SimpleNamespace(designNo="084-01", launchDate="2025-12-20"),   # earliest SKU wins
            SimpleNamespace(designNo="300-01", launchDate="2026-11-25")]   # launched, not sold yet
    dupatta = {"084-01": {"dupattaType": "Dyed", "dupattaColour": "Blue", "dupattaFabric": "Silk",
                          "dupattaEmbroidery": "Coding + Sequence"},
               "100-02": {"dupattaType": "", "dupattaColour": "", "dupattaFabric": "", "dupattaEmbroidery": ""}}
    monkeypatch.setattr(design_suggest, "_load_attributes", lambda: attrs)
    monkeypatch.setattr(design_suggest, "_load_dupatta", lambda: dupatta)
    monkeypatch.setattr(design_suggest, "_CATALOG_CACHE", None)
    monkeypatch.setattr(catalog_style, "get_image_map", lambda: {"084-01": "https://img/084.jpeg"})
    monkeypatch.setattr(data, "_channel_source_base_df", lambda: sales)
    monkeypatch.setattr(data, "PLAN_ROWS", rows)
    monkeypatch.setattr(data, "SNAPSHOT_DATE", SNAP)
    monkeypatch.setattr(data, "_DATA_VERSION", 1)
    return {d["style"]: d for d in design_suggest.get_design_catalog()["designs"]}


def test_every_source_listed_once(catalog):
    assert sorted(catalog) == ["084-01", "100-02", "200-01", "300-01"]


def test_fields(catalog):
    d = catalog["084-01"]
    assert d == {"image": "https://img/084.jpeg", "style": "084-01", "newLaunch": False,
                 "launchDate": "2025-12-20", "subCategory": "Kurta Set", "colour": "Blue",
                 "fabric": "Cotton", "neck": "Round Neck", "sleeve": "3/4 Sleeve", "embroidery": "Coding + Sequence",
                 "hasDupatta": True, "dupattaType": "Dyed", "dupattaColour": "Blue",
                 "dupattaFabric": "Silk", "dupattaEmbroidery": "Coding + Sequence"}
    # no image / no launch date / blank attributes -> ""
    assert catalog["200-01"]["image"] == "" and catalog["200-01"]["launchDate"] == ""
    assert catalog["200-01"]["subCategory"] == ""


def test_dupatta(catalog):
    assert catalog["100-02"]["hasDupatta"] is False      # "Not Applied" in the sheet
    assert catalog["200-01"]["hasDupatta"] is False      # not in the sheet at all
    assert catalog["200-01"]["dupattaFabric"] == ""


def test_dupatta_from_the_real_sheet():
    d = design_suggest._load_dupatta()
    assert d, "SKU master sheet present"
    values = [v for row in d.values() for v in row.values()]
    assert "Not Applied" not in values and "NOT APPLIED" not in values


def test_new_launch_rule(catalog):
    assert catalog["100-02"]["newLaunch"] is True     # first sold 29 days before the snapshot
    assert catalog["084-01"]["newLaunch"] is False    # first sold in January
    assert catalog["200-01"]["newLaunch"] is False    # first sold in June
    assert catalog["300-01"]["newLaunch"] is True     # never sold, launched 5 days ago
