"""
Real Indian festival + e-commerce sale calendar (2025-2028), from
Indian_Festivals_Ecommerce_Sales_2025_2028.csv (repo root) - 2026-09-13,
user-requested replacement for festival.py's hand-curated/partly-estimated
windows as the source for the Weekly Sales Report's "Upcoming Festival" /
"Upcoming Sale" outlook card (and the festival-aware production boost that
reads from it, see data.py's _event_boost_windows()).

Also the date source for festival.py's per-day demand MULTIPLIERS
(2026-09-28, user-requested: one calendar for both) - festival.py re-fits
each event's multiplier against real sales, see festival.calibrate().

Each CSV row is (name, start, end); the name always ends in a parenthetical
tag - "(Festival)" for a religious/cultural event, or the platform name
("(Amazon)", "(Flipkart)", "(Myntra)", "(Meesho)", "(Shopify)") for a
promotional sale - which is exactly the "festival" vs "sale" split
data.get_festival_outlook() needs.
"""
from __future__ import annotations

import csv
import sys
import threading
from datetime import date, datetime
from pathlib import Path

_CSV_PATH = Path(__file__).resolve().parent.parent / "Indian_Festivals_Ecommerce_Sales_2025_2028.csv"
_NAME_COL = "Festival_Name/Sale_Name(platform)"

_LOCK = threading.RLock()
_EVENTS: list[tuple[str, date, date, str]] = []  # (name, start, end, category), sorted by start
# (name, start) -> Status column (2026-11-24): "confirmed" | "estimated" | ""
_STATUS: dict[tuple[str, date], str] = {}
_LOADED = False


def _load() -> None:
    global _EVENTS, _LOADED
    if not _CSV_PATH.exists():
        print(f"[festival_calendar] {_CSV_PATH} not found - skipping", file=sys.stderr)
        with _LOCK:
            _LOADED = True
        return
    events: list[tuple[str, date, date, str]] = []
    try:
        with _CSV_PATH.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                name = (row.get(_NAME_COL) or "").strip()
                start_raw = (row.get("Start_date") or "").strip()
                end_raw = (row.get("End_date") or "").strip()
                if not name or not start_raw or not end_raw:
                    continue
                start = datetime.strptime(start_raw, "%d-%m-%Y").date()
                end = datetime.strptime(end_raw, "%d-%m-%Y").date()
                category = "festival" if name.endswith("(Festival)") else "sale"
                events.append((name, start, end, category))
                _STATUS[(name, start)] = (row.get("Status") or "").strip().lower()
    except Exception as exc:  # noqa: BLE001
        print(f"[festival_calendar] failed to read {_CSV_PATH}: {exc!r}", file=sys.stderr)
        with _LOCK:
            _LOADED = True
        return

    events.sort(key=lambda e: e[1])
    with _LOCK:
        _EVENTS = events
        _LOADED = True
    print(f"[festival_calendar] loaded {len(events)} events from {_CSV_PATH.name} "
          f"({sum(1 for e in events if e[3] == 'festival')} festival, "
          f"{sum(1 for e in events if e[3] == 'sale')} sale)", file=sys.stderr)


def _ensure_loaded() -> None:
    if not _LOADED:
        with _LOCK:
            if not _LOADED:
                _load()


def upcoming(category: str, as_of: date) -> tuple[str, date, date] | None:
    """The earliest-starting event of ``category`` ("festival" or "sale")
    whose END hasn't passed as of ``as_of``. A currently-in-progress event
    counts as "upcoming" too - matches how a user reads it on the day of.
    ``None`` if the sheet has no matching event (shouldn't normally happen
    inside 2025-2028) or failed to load."""
    _ensure_loaded()
    with _LOCK:
        events = _EVENTS
    candidates = [e for e in events if e[3] == category and e[2] >= as_of]
    if not candidates:
        return None
    name, start, end, _cat = candidates[0]  # `events` is pre-sorted by start
    return name, start, end


def overlapping_upcoming(category: str, as_of: date) -> list[tuple[str, date, date]]:
    """Every upcoming/in-progress event of ``category`` whose date range
    overlaps the PRIMARY upcoming event's own range (see ``upcoming()``) -
    i.e. genuinely concurrent events, not just "also happens sometime in the
    future" (2026-09-15, user-requested: "what if there are multiple sales
    at once in the same date range" - ``upcoming()`` alone silently picks
    only the earliest-starting one and ignores any other sale/festival
    actually running at the same time). Always includes the primary event
    itself, sorted by start date. ``[]`` if there's no upcoming event of
    this category at all."""
    _ensure_loaded()
    with _LOCK:
        events = _EVENTS
    primary = upcoming(category, as_of)
    if primary is None:
        return []
    _p_name, p_start, p_end = primary
    group = [
        (n, s, e) for n, s, e, c in events
        if c == category and s <= p_end and e >= p_start
    ]
    group.sort(key=lambda t: t[1])
    return group


def most_recent_past(name: str, before: date) -> tuple[date, date] | None:
    """The most recent (start, end) occurrence of the EXACT SAME event name
    that ended before ``before`` - for comparing against real historical
    sales during that same event. ``None`` if the sheet has no earlier
    occurrence of this name."""
    _ensure_loaded()
    with _LOCK:
        events = _EVENTS
    past = [(s, e) for n, s, e, _c in events if n == name and e < before]
    if not past:
        return None
    return max(past, key=lambda p: p[0])


def events_overlapping(start: date, end: date) -> list[tuple[str, date, date, str]]:
    """Every event (any category) whose [start, end] range overlaps
    [``start``, ``end``], sorted by its own start date - for highlighting
    which weeks (past or upcoming) of the Weekly Sales Report fall inside a
    real festival/sale window (2026-09-24, user-requested), as distinct from
    upcoming()/overlapping_upcoming() above which only look forward from
    "today" for the outlook card."""
    _ensure_loaded()
    with _LOCK:
        events = _EVENTS
    matches = [(n, s, e, c) for n, s, e, c in events if s <= end and e >= start]
    matches.sort(key=lambda t: t[1])
    return matches


def is_event_day(d: date, exclude_name: str | None = None) -> bool:
    """True if ``d`` falls inside ANY event's [start, end] range (any
    category), other than ``exclude_name`` if given. Indian festivals/sales
    cluster densely, especially Aug-Oct, so a "normal, no-event" reference
    day for one event can easily land inside a DIFFERENT event's own real
    spike (e.g. Raksha Bandhan landing inside the pre-Ganesh-Chaturthi
    baseline window) - used to keep spike-lead-time detection's baseline
    genuinely quiet (see data._detect_spike_lead_days())."""
    _ensure_loaded()
    with _LOCK:
        events = _EVENTS
    return any(s <= d <= e for n, s, e, _c in events if n != exclude_name)


def all_events() -> list[tuple[str, date, date, str]]:
    """Every (name, start, end, category) row in the sheet, sorted by start."""
    _ensure_loaded()
    with _LOCK:
        return list(_EVENTS)


def unconfirmed(start: date, end: date) -> list[tuple[str, date, date, str]]:
    """Marketplace sales starting in [``start``, ``end``] whose dates are not
    marked confirmed in the sheet's Status column."""
    _ensure_loaded()
    with _LOCK:
        return [e for e in _EVENTS if e[3] == "sale" and start <= e[1] <= end
                and _STATUS.get((e[0], e[1])) == "estimated"]


PLATFORM_ORDER = ("Amazon", "Flipkart", "Myntra", "Meesho", "Shopify")

# Myntra's own provisional 2027 calendar and wedding days per month
# (2026-12-29, user-requested: from "Myntra-Target analysis-2027.xlsx", sheet
# "Sheet7" - calendar only, no targets). Used for the Upcoming Sale list
# ONLY: for the years it covers it replaces the main CSV's estimated Myntra
# rows there. The forecast's festival / sale boosts still read the main CSV.
_MYNTRA_PATH = _CSV_PATH.parent / "Myntra_Sale_Calendar_2027.csv"
_WEDDING_PATH = _CSV_PATH.parent / "Wedding_Days_2027.csv"


def _myntra_calendar() -> list[tuple[str, date, date, str]]:
    """[(name, start, end, status)] from Myntra_Sale_Calendar_2027.csv; [] if missing."""
    if not _MYNTRA_PATH.exists():
        return []
    out = []
    try:
        with _MYNTRA_PATH.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                name = (row.get("Sale_Name") or "").strip()
                if not name:
                    continue
                out.append((name, datetime.strptime(row["Start_date"].strip(), "%d-%m-%Y").date(),
                            datetime.strptime(row["End_date"].strip(), "%d-%m-%Y").date(),
                            (row.get("Status") or "").strip().lower()))
    except Exception as exc:  # noqa: BLE001
        print(f"[festival_calendar] failed to read {_MYNTRA_PATH.name}: {exc!r}", file=sys.stderr)
        return []
    return out


def wedding_days(as_of: date, days_ahead: int = 365) -> list[dict]:
    """[{"month": "2027-01", "days": 9, "festivals": 2, "festivalNames": ["Sankranti 14 Jan", ...]}]
    - wedding days, festival dates and the festivals per month
    (Wedding_Days_2027.csv, from the stock-planning sheet) for the months from
    ``as_of``'s month to ``days_ahead`` days ahead."""
    from datetime import timedelta
    if not _WEDDING_PATH.exists():
        return []
    first, last = as_of.strftime("%Y-%m"), (as_of + timedelta(days=days_ahead)).strftime("%Y-%m")
    try:
        with _WEDDING_PATH.open(encoding="utf-8-sig", newline="") as f:
            rows = [(r["Month"].strip(), int(float(r["Wedding_days"] or 0)), int(float(r.get("Festival_dates") or 0)),
                     [n.strip() for n in (r.get("Festivals") or "").split(";") if n.strip()])
                    for r in csv.DictReader(f) if r.get("Month")]
    except Exception as exc:  # noqa: BLE001
        print(f"[festival_calendar] failed to read {_WEDDING_PATH.name}: {exc!r}", file=sys.stderr)
        return []
    return [{"month": m, "days": n, "festivals": fz, "festivalNames": names}
            for m, n, fz, names in sorted(rows) if first <= m <= last]


def split_name(name: str) -> tuple[str, str]:
    """("Amazon Republic Day Sale", "Amazon") from "Amazon Republic Day Sale (Amazon)"."""
    if name.endswith(")") and "(" in name:
        i = name.rfind("(")
        return name[:i].strip(), name[i + 1:-1].strip()
    return name.strip(), ""


def upcoming_festivals(as_of: date, days_ahead: int = 365) -> list[dict]:
    """Every festival still running on ``as_of`` or starting within ``days_ahead``
    days (2026-12-29, user-requested: the Upcoming Festival card opens this list),
    sorted by start. Same shape as upcoming_sales(), with platform "" ."""
    from datetime import timedelta
    _ensure_loaded()
    until = as_of + timedelta(days=days_ahead)
    with _LOCK:
        events = list(_EVENTS)
    out = [{
        "name": split_name(name)[0], "platform": "", "start": start.isoformat(), "end": end.isoformat(),
        "days": (end - start).days + 1, "status": _STATUS.get((name, start), ""), "running": start <= as_of,
    } for name, start, end, cat in events if cat == "festival" and end >= as_of and start <= until]
    out.sort(key=lambda e: (e["start"], e["name"]))
    return out


def upcoming_sales(as_of: date, days_ahead: int = 365) -> list[dict]:
    """Every platform sale still running on ``as_of`` or starting within
    ``days_ahead`` days (2026-12-29, user-requested: the Upcoming section by
    platform and by month), sorted by start. Each: name (without the platform
    tag), platform, start / end (ISO), days, status ("estimated" = dates not
    announced yet, from past years; "provisional" = Myntra's own provisional
    calendar), running (already on as of ``as_of``). Myntra rows for the years
    in Myntra_Sale_Calendar_2027.csv come from that file instead of the CSV."""
    from datetime import timedelta
    _ensure_loaded()
    until = as_of + timedelta(days=days_ahead)
    with _LOCK:
        events = list(_EVENTS)
    myntra = _myntra_calendar()
    myntra_years = {st.year for _n, st, _e, _s in myntra}
    out = []
    for name, start, end, cat in events:
        if cat != "sale" or end < as_of or start > until:
            continue
        title, platform = split_name(name)
        if platform == "Myntra" and start.year in myntra_years:
            continue   # replaced by Myntra's own calendar below
        out.append({
            "name": title, "platform": platform or "Other", "start": start.isoformat(), "end": end.isoformat(),
            "days": (end - start).days + 1, "status": _STATUS.get((name, start), ""), "running": start <= as_of,
        })
    for name, start, end, status in myntra:
        if end < as_of or start > until:
            continue
        out.append({"name": name, "platform": "Myntra", "start": start.isoformat(), "end": end.isoformat(),
                    "days": (end - start).days + 1, "status": status, "running": start <= as_of})
    out.sort(key=lambda e: (e["start"], PLATFORM_ORDER.index(e["platform"]) if e["platform"] in PLATFORM_ORDER else 99))
    return out
