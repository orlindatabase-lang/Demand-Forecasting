"""Upcoming platform sales list (festival_calendar.upcoming_sales), from the real calendar CSV."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import festival_calendar as fc  # noqa: E402


def test_split_name():
    assert fc.split_name("Amazon Republic Day Sale (Amazon)") == ("Amazon Republic Day Sale", "Amazon")
    assert fc.split_name("No Tag") == ("No Tag", "")


def test_upcoming_sales_next_12_months():
    today = date(2026, 12, 29)
    sales = fc.upcoming_sales(today)
    assert sales, "the calendar has sales in the next 12 months"
    assert all(s["platform"] in fc.PLATFORM_ORDER for s in sales)
    assert all(s["end"] >= today.isoformat() and s["start"] <= "2027-12-29" for s in sales)
    assert [s["start"] for s in sales] == sorted(s["start"] for s in sales)
    rd = next(s for s in sales if s["name"] == "Amazon Republic Day Sale")
    assert (rd["start"], rd["end"], rd["days"], rd["status"], rd["running"]) == ("2027-01-20", "2027-01-26", 7, "estimated", False)
    assert not any(s["name"].endswith(")") for s in sales)   # platform tag removed
    assert {"Amazon", "Flipkart", "Myntra", "Meesho", "Shopify"} <= {s["platform"] for s in sales}


def test_running_sale_is_included():
    on = fc.upcoming_sales(date(2027, 1, 22), days_ahead=1)
    assert any(s["name"] == "Amazon Republic Day Sale" and s["running"] for s in on)


def test_myntra_2027_comes_from_myntras_own_calendar():
    sales = fc.upcoming_sales(date(2026, 12, 29))
    myntra = [s for s in sales if s["platform"] == "Myntra"]
    assert len(myntra) == 13 and all(s["status"] == "provisional" for s in myntra)
    bb = next(s for s in myntra if s["name"] == "Myntra Birthday Blast")
    assert (bb["start"], bb["end"], bb["days"]) == ("2027-02-27", "2027-03-08", 10)
    assert sum(s["days"] for s in myntra) == 122          # the sheet's total sale days
    assert not any(s["name"] == "Myntra Big Fashion Festival" and s["start"] == "2027-09-18" for s in sales)  # old CSV estimate gone
    assert [s["start"] for s in sales] == sorted(s["start"] for s in sales)


def test_wedding_days_per_month():
    w = fc.wedding_days(date(2026, 12, 29))
    assert w[0] == {"month": "2027-01", "days": 9, "festivals": 2, "festivalNames": ["Sankranti 14 Jan", "Pongal 15 Jan"]}
    assert all(len(x["festivalNames"]) == x["festivals"] for x in w)
    assert sum(x["days"] for x in w) == 96 and len(w) == 12
    assert sum(x["festivals"] for x in w) == 22
    assert [x["month"] for x in fc.wedding_days(date(2026, 12, 29), days_ahead=40)] == ["2027-01", "2027-02"]


def test_upcoming_festivals_next_12_months():
    fests = fc.upcoming_festivals(date(2026, 12, 29))
    assert fests and all(f["platform"] == "" and not f["name"].endswith(")") for f in fests)
    assert [f["start"] for f in fests] == sorted(f["start"] for f in fests)
    assert all("2026-12-29" <= f["end"] and f["start"] <= "2027-12-29" for f in fests)
    assert any(f["name"] == "Holi" and f["start"] == "2027-03-22" for f in fests)
