"""Simple data chatbot (2026-12-29, user-requested): answers questions about
the Weekly Sales table and the Design Suggestion table with Google Gemini.

How it works: every question is sent to Gemini together with a compact text
snapshot of the data the dashboard shows (sub category weekly sales and
forecast, the top styles, and the design suggestions for the running and next
season). Gemini is told to answer only from that snapshot. Nothing is stored:
the browser keeps the conversation and sends the last few turns back.

Config (api/.env, never committed):
    GEMINI_API_KEY   required - a Google AI Studio key
    GEMINI_MODEL     optional - default ``gemini-3.8-flash`` (stable)
    GEMINI_FALLBACK_MODEL  optional - default ``gemini-3.5-flash-lite``, used when the
                     main model is busy (Google answers 503 "high demand" at peak times)

Note: the snapshot (sales figures, style codes) is sent to Google's API.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

DEFAULT_MODEL = "gemini-3.8-flash"
DEFAULT_FALLBACK_MODEL = "gemini-3.5-flash-lite"
BUSY_STATUSES = {429, 500, 503, 504}  # retry once, then try the fallback model
RETRY_WAIT_S = 2
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
CONTEXT_TTL_S = 600          # rebuild the data snapshot at most every 10 minutes
SALES_WEEKS_BACK = 12        # completed / running weeks of actuals in the snapshot
FORECAST_WEEKS = 4           # forward forecast weeks in the snapshot
TOP_STYLES = 150             # style rows in the snapshot
MAX_HISTORY = 10             # earlier turns sent back with a question
MAX_QUESTION_CHARS = 1000
TIMEOUT_S = 90

SYSTEM_PROMPT = """You are the assistant inside a demand-forecasting dashboard for a women's ethnic and western apparel brand in India.
Answer questions about the two tables in the DATA section: the Weekly Sales table and the Design Suggestion table.

Rules:
- Use only the DATA section. If the answer is not there, say you don't have that data. Never invent numbers, styles or colours.
- Units are pieces sold (gross sales). Report weeks are W1 = days 1-7, W2 = 8-15, W3 = 16-23, W4 = 24 to month end (not Monday-Sunday).
- "actual" = real pieces sold; "forecast" = the model's forecast. A week marked (running) is still in progress.
- Keep answers short and plain: a sentence or two, then a small table or bullets if it helps. Name the week, season or table each number comes from.
- Shares are % of all pieces sold in the last 4 weeks. "vs avg" = a sub category's sales per design compared with the average design.
- Trend stages: trending (share jumped), in trend (steady), fading (dropping), out of trend (far below its best).
"""

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "text": ""}


class ChatError(Exception):
    """A problem the user should see (missing key, data not ready, Gemini error)."""

    def __init__(self, message: str, status: int = 503):
        super().__init__(message)
        self.status = status


def _model() -> str:
    return (os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL).strip()


def _fallback_model() -> str:
    return (os.environ.get("GEMINI_FALLBACK_MODEL") or DEFAULT_FALLBACK_MODEL).strip()


# ---------------------------------------------------------------- snapshot
def _n(v) -> str:
    return "" if v is None else f"{v:,}" if isinstance(v, int) else str(v)


def _sales_section() -> str:
    import data

    lines: list[str] = []
    grid = data.get_weekly_grid("subCategory", FORECAST_WEEKS, 2000, 0, "", "", "")
    weeks = [(m.label, w) for m in grid.months for w in m.weeks]
    tot = grid.weeklyTotals.cells
    past = [(ml, w) for ml, w in weeks if tot.get(w.weekStart) and tot[w.weekStart].actual is not None]
    future = [(ml, w) for ml, w in weeks if not (tot.get(w.weekStart) and tot[w.weekStart].actual is not None)]
    cols = past[-SALES_WEEKS_BACK:] + future[:FORECAST_WEEKS]

    def wl(ml: str, w) -> str:
        running = tot.get(w.weekStart) is not None and tot[w.weekStart].partial
        ev = f" [{w.eventName}]" if w.eventName else ""
        return f"{ml.split()[0][:3]} {ml.split()[-1]} {w.label}{' (running)' if running else ''}{ev}"

    lines.append("## WEEKLY SALES TABLE - by Sub Category")
    lines.append("Each week cell = actual/forecast pieces (future weeks: forecast only).")
    lines.append("Columns: Sub Category | Category | Styles | " + " | ".join(wl(ml, w) for ml, w in cols)
                 + " | Stock+WIP | Suggested production")

    def cell(c) -> str:
        if c is None:
            return "-"
        return f"{_n(c.actual)}/{_n(c.forecast)}" if c.actual is not None else f"f {_n(c.forecast)}"

    lines.append("ALL | | | " + " | ".join(cell(tot.get(w.weekStart)) for _, w in cols)
                 + f" | | {_n(grid.totalSuggestedProduction)}")
    for r in grid.rows:
        lines.append(" | ".join([r.key, r.category, str(r.styleCount)]
                                + [cell(r.cells.get(w.weekStart)) for _, w in cols]
                                + [_n(r.availableQty), _n(r.suggestedProduction)]))

    sg = data.get_weekly_grid("style", FORECAST_WEEKS, TOP_STYLES, 0, "", "", "")
    last4 = [w.weekStart for _, w in past[-4:]]
    nxt = [w.weekStart for _, w in future[:FORECAST_WEEKS]]
    lines.append("")
    lines.append(f"## WEEKLY SALES TABLE - top {len(sg.rows)} styles (of {sg.total}) by volume")
    lines.append("Columns: Style | Sub Category | Launch date | Actual last 4 weeks | Forecast next 4 weeks | Stock+WIP | Suggested production")
    for r in sg.rows:
        a4 = sum((r.cells[k].actual or 0) for k in last4 if k in r.cells)
        f4 = sum(r.cells[k].forecast for k in nxt if k in r.cells)
        lines.append(" | ".join([r.key, r.subCategory, r.launchDate or "-", _n(a4), _n(f4),
                                 _n(r.availableQty), _n(r.suggestedProduction)]))
    return "\n".join(lines)


def _vals(items: list[dict]) -> str:
    return ", ".join(i.get("value", "") for i in items) or "-"


def _suggestion_section() -> str:
    import design_suggest

    d = design_suggest.get_design_suggestions()
    if d.get("building"):
        return "## DESIGN SUGGESTION TABLE\n(still being prepared - not available yet)"
    if not d.get("available"):
        return "## DESIGN SUGGESTION TABLE\n(not available: " + str(d.get("error", "")) + ")"
    lines = [f"## DESIGN SUGGESTION TABLE (sales data through {d.get('dataThrough', '?')})"]
    for s in d.get("seasons", []):
        role = "This season (running)" if s.get("role") == "running" else "Next season"
        lines.append("")
        lines.append(f"### {role}: {s.get('label')} ({s.get('months')}) - {s.get('occasion', '')}")
        if s.get("note"):
            lines.append(s["note"])
            continue
        lines.append("Columns: Rank | Sub Category | Category | Strength | Score | Share now % | Designs selling | vs avg | Trend stage | Trend % | Colours to use | Fabrics | Details | Best mix | Make more | Cut back")
        for i, p in enumerate(s.get("products", []), 1):
            det = "; ".join(f"{k} {v}" for k, v in (p.get("use", {}).get("details") or {}).items() if v and v != "Unknown")
            mix = p.get("mixes") or []
            best = f"{mix[0]['colour']} + {mix[0]['fabric']} ({mix[0]['level']}, {mix[0]['vsAveragePct']:+.0f}%)" if mix else "-"
            more = ", ".join(f"{m['attribute']} {m['value']}" for m in p.get("makeMore", [])) or "-"
            cut = ", ".join(f"{m['attribute']} {m['value']} ({m.get('reason', '')})" for m in p.get("cutBack", [])) or "-"
            va = p.get("vsAverage")
            lines.append(" | ".join([
                str(i), p.get("subCategory", ""), p.get("category", ""), p.get("level", ""), _n(p.get("score")),
                _n(p.get("nowShare")), _n(p.get("activeStyles")), f"{va:.1f}x" if isinstance(va, (int, float)) else "-",
                p.get("stage", ""), _n(p.get("trend")), _vals(p.get("use", {}).get("colour", [])),
                _vals(p.get("use", {}).get("fabric", [])), det or "-", best, more, cut,
            ]))
        nd = s.get("newDesign")
        if nd:
            guide = ", ".join(f"{g['attribute']} ({g['strength']})" for g in nd.get("featureGuide", []))
            lines.append(f"New-design guide - what matters most for sales: {guide}")
        off = s.get("offSeason") or []
        if off:
            lines.append("Avoid (sold poorly in this season last year): " + ", ".join(f"{o['attribute']} {o['value']}" for o in off))
        ideas = s.get("designIdeas") or []
        if ideas:
            lines.append("New design ideas (from new designs' first 8 weeks): # | Sub Category | Fabric | Embroidery | Colours | "
                         "Neck / Sleeve | New designs | Pieces each | vs average new design | Confidence | Why")
            for k, i in enumerate(ideas, 1):
                lines.append(f"{k} | {i['subCategory']} | {i['fabric']} | {i['embroidery'] or '-'} | {', '.join(i['colours']) or '-'} | "
                             f"{i['neck'] or '-'} / {i['sleeve'] or '-'} | {i['launches']} | {_n(i['avgLaunchUnits'])} | "
                             f"{i['vsAverage']:.2f}x | {i['confidence']} | {i['reasons']}")
        pat = s.get("seasonPattern") or {}
        if pat and s.get("reference"):
            lines.append(f"Last year's seasonal pattern ({s['reference']}): value x its usual share (season move from the season before)")
            for attr, v in pat.items():
                def fmt(items):
                    return ", ".join(f"{x['value']} {x['lift']:.2f}x" + (f" (moved {x['seasonMove']['ratio']}x)"
                                     if x.get("seasonMove") and x["seasonMove"].get("ratio") is not None else "")
                                     for x in items) or "-"
                lines.append(f"{attr}: stronger {fmt(v.get('stronger', []))} | weaker {fmt(v.get('weaker', []))}")
        rec = s.get("recommendedStyles") or []
        if rec:
            lines.append(f"Styles to push (top {min(40, len(rec))}): Style | Sub Category | Colour | Expected sale | Features matched")
            for r in rec[:40]:
                lines.append(f"{r.get('style')} | {r.get('subCategory')} | {r.get('colour')} | {_n(r.get('expectedSale'))} | "
                             f"{r.get('featureMatchCount')}/{r.get('suggestedFeatureCount')}")

    lc = d.get("lifecycle") or {}
    for key, title in (("subCategory", "Sub Category"), ("colour", "Colour"), ("fabric", "Fabric"), ("neck", "Neck")):
        items = [i for i in (lc.get(key) or []) if i.get("nowShare", 0) > 0]
        if not items:
            continue
        items.sort(key=lambda i: -i.get("nowShare", 0))
        lines.append("")
        lines.append(f"## TREND STATUS - {title} (last 4 weeks): value | stage | share now % | change vs 4 weeks before % | pieces | designs selling")
        for i in items[:60]:
            lines.append(f"{i['value']} | {i['stage']} | {i.get('nowShare', 0):.2f} | {_n(i.get('change'))} | "
                         f"{_n(i.get('realNowUnits', i.get('nowUnits')))} | {_n(i.get('activeStyles'))}")

    tn = d.get("trendingNow") or {}
    ts = tn.get("styles") or []
    if ts:
        lines.append("")
        lines.append(f"## TRENDING DESIGNS ({tn.get('nowWeeks', 'last 4 weeks')} vs {tn.get('beforeWeeks', 'the 4 weeks before')}), top 40 by growth")
        lines.append("Style | Sub Category | Colour | Fabric | Sold now | Before | Growth % | New launch")
        for t in ts[:40]:
            lines.append(f"{t['style']} | {t.get('subCategory') or '-'} | {t.get('colour') or '-'} | {t.get('fabric') or '-'} | "
                         f"{_n(t.get('nowUnits'))} | {_n(t.get('beforeUnits'))} | {_n(t.get('growthPct'))} | {'yes' if t.get('newLaunch') else 'no'}")
    return "\n".join(lines)


def build_context(force: bool = False) -> str:
    """The data snapshot Gemini answers from (cached for CONTEXT_TTL_S)."""
    import data

    if not data.DATA_READY:
        raise ChatError("The data is still loading. Try again in a few minutes.")
    with _lock:
        if not force and _cache["text"] and time.time() - _cache["at"] < CONTEXT_TTL_S:
            return _cache["text"]
        text = f"# DATA (as of {time.strftime('%d %b %Y')})\n\n{_sales_section()}\n\n{_suggestion_section()}"
        _cache.update(at=time.time(), text=text)
        return text


# ---------------------------------------------------------------- Gemini
def _contents(question: str, history: list[dict]) -> list[dict]:
    out = []
    for h in history[-MAX_HISTORY:]:
        role = "model" if h.get("role") in ("model", "assistant") else "user"
        text = str(h.get("text", "")).strip()[:4000]
        if text:
            out.append({"role": role, "parts": [{"text": text}]})
    out.append({"role": "user", "parts": [{"text": question}]})
    return out


def ask(question: str, history: list[dict] | None = None) -> dict:
    question = (question or "").strip()
    if not question:
        raise ChatError("Type a question first.", 400)
    if len(question) > MAX_QUESTION_CHARS:
        raise ChatError(f"Please keep the question under {MAX_QUESTION_CHARS} characters.", 400)
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise ChatError("The chatbot is not set up: add GEMINI_API_KEY to api/.env and restart the API.")

    context = build_context()
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT + "\n\n" + context}]},
        "contents": _contents(question, history or []),
        "generationConfig": {"maxOutputTokens": 2048},
    }
    models = [_model()]
    if _fallback_model() and _fallback_model() != models[0]:
        models.append(_fallback_model())
    res, model, last = None, models[0], ""
    for model in models:
        for attempt in range(2):  # one retry on the same model when it is busy
            try:
                res = httpx.post(GEMINI_URL.format(model=model), json=body, timeout=TIMEOUT_S,
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json"})
            except httpx.HTTPError as e:
                res, last = None, f"couldn't reach Gemini ({type(e).__name__})"
            else:
                if res.status_code == 200:
                    break
                if res.status_code not in BUSY_STATUSES:
                    try:
                        msg = res.json().get("error", {}).get("message", "")
                    except ValueError:
                        msg = ""
                    raise ChatError(f"Gemini error {res.status_code}: {msg[:300] or res.reason_phrase}", 502)
                last = f"Gemini is busy ({res.status_code})"
            if attempt == 0:
                time.sleep(RETRY_WAIT_S)
        if res is not None and res.status_code == 200:
            break
    if res is None or res.status_code != 200:
        raise ChatError(f"{last.capitalize()}. Please try again in a minute.", 503)

    out = res.json()
    cands = out.get("candidates") or []
    parts = (cands[0].get("content") or {}).get("parts") or [] if cands else []
    answer = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    if not answer:
        reason = (cands[0].get("finishReason") if cands else None) or (out.get("promptFeedback") or {}).get("blockReason") or "empty reply"
        raise ChatError(f"Gemini gave no answer ({reason}). Try rephrasing.", 502)
    return {"answer": answer, "model": model}
