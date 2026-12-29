"""Data chatbot (chat.py): snapshot building and the Gemini call, with no network."""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

os.environ.setdefault("DEFER_INITIAL_LOAD", "1")  # don't start the real data load on import
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import chat  # noqa: E402
import data  # noqa: E402
import design_suggest  # noqa: E402


def _cell(actual, forecast, partial=False):
    return NS(actual=actual, forecast=forecast, partial=partial)


def _grid(group_by):
    weeks = [NS(weekStart=f"2026-12-{d:02d}", label=lab, eventName=ev) for d, lab, ev in
             [(1, "W1", ""), (8, "W2", ""), (16, "W3", "Christmas"), (24, "W4", "")]]
    months = [NS(label="December 2026", weeks=weeks)]
    tot = {"2026-12-01": _cell(100, 90), "2026-12-08": _cell(120, 110), "2026-12-16": _cell(30, 115, True),
           "2026-12-24": _cell(None, 130)}
    row = NS(key="Anarkali KPD Set" if group_by == "subCategory" else "081-01", subCategory="Anarkali KPD Set",
             category="Ethnic", styleCount=3, launchDate="2026-10-01", cells=tot, availableQty=40,
             suggestedProduction=95)
    return NS(months=months, weeklyTotals=NS(cells=tot), rows=[row], total=1, totalSuggestedProduction=95)


@pytest.fixture
def fake_data(monkeypatch):
    monkeypatch.setattr(data, "DATA_READY", True, raising=False)
    monkeypatch.setattr(data, "get_weekly_grid", lambda g, *a, **k: _grid(g))
    cache = Path(__file__).resolve().parents[1] / ".cache" / "design_suggestions.json"
    if cache.exists():
        sugg = json.loads(cache.read_text(encoding="utf-8"))["value"]
    else:
        sugg = {"available": True, "dataThrough": "2026-12-10", "seasons": [], "lifecycle": {}, "trendingNow": {}}
    monkeypatch.setattr(design_suggest, "get_design_suggestions", lambda: sugg)
    chat._cache.update(at=0.0, text="")
    return sugg


def test_context_has_both_tables(fake_data):
    text = chat.build_context(force=True)
    assert "WEEKLY SALES TABLE - by Sub Category" in text
    assert "Anarkali KPD Set | Ethnic | 3 | 100/90 | 120/110 | 30/115 | f 130 | 40 | 95" in text
    assert "(running)" in text and "[Christmas]" in text
    assert "081-01 | Anarkali KPD Set | 2026-10-01 | 250 | 130 | 40 | 95" in text  # last 3 real weeks, next 1 forecast
    assert "DESIGN SUGGESTION TABLE" in text
    if fake_data.get("seasons"):
        assert "Next season" in text and "Rank | Sub Category" in text
    assert len(text) < 400_000  # stays a reasonable prompt size


def test_context_waits_for_data(monkeypatch):
    monkeypatch.setattr(data, "DATA_READY", False, raising=False)
    chat._cache.update(at=0.0, text="")
    with pytest.raises(chat.ChatError, match="still loading"):
        chat.build_context(force=True)


def test_ask_needs_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(chat.ChatError, match="GEMINI_API_KEY"):
        chat.ask("Which sub category sells most?")


def test_ask_rejects_empty_and_long():
    with pytest.raises(chat.ChatError) as e:
        chat.ask("   ")
    assert e.value.status == 400
    with pytest.raises(chat.ChatError):
        chat.ask("x" * (chat.MAX_QUESTION_CHARS + 1))


class _Res:
    def __init__(self, status, body):
        self.status_code, self._body, self.reason_phrase = status, body, "x"

    def json(self):
        return self._body


def test_ask_calls_gemini(fake_data, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test")
    seen = {}

    def fake_post(url, json, timeout, headers):
        seen.update(url=url, body=json, headers=headers)
        return _Res(200, {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True},
                                                                 {"text": "Anarkali KPD Set sells most."}]}}]})

    monkeypatch.setattr(chat.httpx, "post", fake_post)
    out = chat.ask("Which sub category sells most?", [{"role": "user", "text": "hi"}, {"role": "model", "text": "Hello"}])
    assert out == {"answer": "Anarkali KPD Set sells most.", "model": "gemini-test"}
    assert seen["url"].endswith("/models/gemini-test:generateContent")
    assert seen["headers"]["x-goog-api-key"] == "test-key"
    assert [c["role"] for c in seen["body"]["contents"]] == ["user", "model", "user"]
    assert "WEEKLY SALES TABLE" in seen["body"]["systemInstruction"]["parts"][0]["text"]


def test_ask_reports_gemini_error(fake_data, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "bad")
    monkeypatch.setattr(chat.httpx, "post", lambda *a, **k: _Res(400, {"error": {"message": "API key not valid."}}))
    with pytest.raises(chat.ChatError, match="API key not valid"):
        chat.ask("hello")


def test_ask_falls_back_when_busy(fake_data, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("GEMINI_MODEL", "big")
    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "lite")
    monkeypatch.setattr(chat, "RETRY_WAIT_S", 0)
    calls = []

    def fake_post(url, **k):
        calls.append(url.split("/models/")[1].split(":")[0])
        if "big" in url:
            return _Res(503, {"error": {"message": "high demand"}})
        return _Res(200, {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})

    monkeypatch.setattr(chat.httpx, "post", fake_post)
    assert chat.ask("hi") == {"answer": "ok", "model": "lite"}
    assert calls == ["big", "big", "lite"]


def test_ask_all_busy(fake_data, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(chat, "RETRY_WAIT_S", 0)
    monkeypatch.setattr(chat.httpx, "post", lambda *a, **k: _Res(503, {}))
    with pytest.raises(chat.ChatError, match="try again"):
        chat.ask("hi")
