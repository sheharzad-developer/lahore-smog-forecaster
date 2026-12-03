"""The smog assistant: facts, grounding checks, template answers, endpoint.

No Ollama is needed: the model call is replaced by fakes. Facts are built
by hand so every case (stale data, missing forecast, unknown place) is
tested independently of the real database.
"""

import copy
import json

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import main
from services import assistant, assistant_tools as tools, la_forecast_service as la


def reading(area, sensor, pm25, freshness="fresh", age=2.0, proxy=None):
    return {"area": area, "sensor": sensor, "sensor_id": hash(sensor) % 1000, "proxy": proxy,
            "pm25": pm25, "category": tools.category(pm25),
            "measured_at": None if pm25 is None else "2026-12-03 12:00 Lahore time",
            "age_hours": age if pm25 is not None else None,
            "freshness": freshness if pm25 is not None else "no_data"}


FORECAST_OK = {
    "sensor": "Learning Alliance Intl. DHA", "available": True,
    "based_on_reading": {"pm25": 280.0, "measured_at": "2026-12-03 12:00 Lahore time"},
    "horizons": [
        {"hours_ahead": 24, "predicted_pm25": 277.2, "for_time": "2026-12-04 12:00 Lahore time",
         "available": True, "reason_unavailable": None},
        {"hours_ahead": 48, "predicted_pm25": None, "for_time": "2026-12-05 12:00 Lahore time",
         "available": False, "reason_unavailable": la.UNAVAILABLE_REASON},
        {"hours_ahead": 72, "predicted_pm25": None, "for_time": "2026-12-06 12:00 Lahore time",
         "available": False, "reason_unavailable": la.UNAVAILABLE_REASON},
    ],
}


def make_facts(readings=None, forecast=None):
    readings = readings if readings is not None else [
        reading("Gulberg III", "CERP Office", 568.0, proxy="nearest sensor"),
        reading("DHA Phase 5", "Learning Alliance Intl. DHA", 280.0),
        reading("Model Town", "Model Town", 300.0),
    ]
    trend = [{"area": r["area"], "sensor": r["sensor"], "days": [], "first_day_average": 160.0,
              "last_day_average": 272.8, "change_first_to_last_day_pct": 70.5,
              "last_day_is_partial": True, "week_average": 195.5, "week_max_hourly": 400.0}
             for r in readings]
    return {
        "gathered_at": "2026-12-03 15:00 Lahore time",
        "measurements": {"current_by_sensor": readings,
                         "highest_current": tools.highest_current(readings),
                         "last_7_days": trend},
        "predictions": {"forecast_24h": forecast or copy.deepcopy(FORECAST_OK)},
        "model": tools.model_facts(),
        "background": {**tools.BACKGROUND, "pm25_categories": tools.PM25_CATEGORIES},
    }


# ---------- facts ----------

@pytest.mark.parametrize("pm25, expected", [
    (None, None), (0, "Good"), (9.0, "Good"), (9.1, "Moderate"), (35.4, "Moderate"),
    (35.5, "Unhealthy for sensitive groups"), (55.5, "Unhealthy"), (125.4, "Unhealthy"),
    (125.5, "Very unhealthy"), (225.4, "Very unhealthy"), (225.5, "Hazardous"), (900, "Hazardous"),
])
def test_categories_follow_the_epa_breakpoints(pm25, expected):
    assert tools.category(pm25) == expected


def test_highest_current_ignores_stale_sensors():
    readings = [reading("A", "a", 900.0, freshness="stale", age=30),
                reading("B", "b", 200.0)]
    top = tools.highest_current(readings)
    assert top["result"]["area"] == "B" and top["compared"] == 1 and top["of"] == 2


def test_no_fresh_sensor_means_no_highest_and_a_reason():
    top = tools.highest_current([reading("A", "a", 900.0, freshness="stale", age=30),
                                 reading("B", "b", None)])
    assert top["result"] is None and "No sensor has a fresh reading" in top["reason"]


def test_forecast_facts_without_readings(monkeypatch):
    monkeypatch.setattr(la, "load_readings", lambda conn: pd.DataFrame(columns=["timestamp", "pm25"]))
    facts = tools.forecast_facts(None)
    assert facts["available"] is False and "No stored readings" in facts["reason"]


@pytest.mark.parametrize("error, reason", [
    (ValueError("Latest data is 9.0 hours old."), "9.0 hours old"),
    (la.ModelFilesMissing("gone"), "missing or failed its checksum"),
])
def test_forecast_facts_report_why_the_forecast_is_unavailable(monkeypatch, error, reason):
    monkeypatch.setattr(la, "load_readings", lambda conn: pd.DataFrame({"timestamp": [1], "pm25": [1]}))

    def fail(readings):
        raise error

    monkeypatch.setattr(la, "forecast", fail)
    facts = tools.forecast_facts(None)
    assert facts["available"] is False and reason in facts["reason"]


def test_model_facts_match_the_metadata_and_keep_48_72_unavailable():
    facts = tools.model_facts()
    test = la.METADATA["horizons"]["24"]["test"]
    assert facts["held_out_test"]["mae"] == test["mae"]
    assert facts["held_out_test"]["persistence_mae"] == test["persistence_mae"]
    assert set(facts["unavailable_horizons"]) == {"48h", "72h"}
    assert any("not a citywide" in item for item in facts["limitations"])


# ---------- grounding checks ----------

def test_invented_numbers_are_caught():
    facts = make_facts()
    assert assistant.ungrounded_numbers("Gulberg is at 612 µg/m³.", facts) == [612.0]


def test_real_and_rounded_numbers_pass():
    facts = make_facts()
    assert assistant.ungrounded_numbers("Gulberg is at 568 and the forecast is 277 (or 277.2).", facts) == []


def test_numbers_from_the_question_and_small_counts_pass():
    facts = make_facts()
    assert assistant.ungrounded_numbers("Over 7 days, 2 of 3 months; you asked about 2027.",
                                        facts, question="what about 2027?") == []


def test_a_category_the_readings_do_not_have_is_caught():
    facts = make_facts()  # every reading is Hazardous
    assert assistant.wrong_categories("280 µg/m³ is Moderate.", facts) == ["moderate"]
    assert assistant.wrong_categories("All readings are Hazardous.", facts) == []


def test_unhealthy_for_sensitive_groups_is_not_also_read_as_unhealthy():
    facts = make_facts([reading("A", "a", 40.0)])
    assert assistant.wrong_categories("A is Unhealthy for sensitive groups.", facts) == []


# ---------- answer(): model, checks and fallback ----------

def fake_model(text):
    calls = []

    def ask(question, facts):
        calls.append(question)
        return text
    return ask, calls


def test_a_grounded_model_answer_is_returned():
    ask, _ = fake_model("The current PM2.5 in Gulberg III is 568.0 µg/m³, measured 2026-12-03 12:00 Lahore time.")
    result = assistant.answer("What is the reading in Gulberg?", make_facts(), ask=ask)
    assert result["method"] == "local_model" and result["note"] is None
    assert "568.0" in result["answer"]
    assert result["disclaimer"] == assistant.DISCLAIMER


def test_an_answer_with_an_invented_number_is_replaced_by_the_data():
    ask, _ = fake_model("Gulberg is at 612 µg/m³.")
    result = assistant.answer("What is the reading in Gulberg?", make_facts(), ask=ask)
    assert result["method"] == "template"
    assert "568.0" in result["answer"] and "612" not in result["answer"]
    assert "numbers not found in the data" in result["note"]


def test_an_answer_with_a_wrong_category_is_replaced():
    ask, _ = fake_model("Model Town at 300.0 µg/m³ is Moderate.")
    result = assistant.answer("What is the air like in Model Town?", make_facts(), ask=ask)
    assert result["method"] == "template" and "category" in result["note"]


def test_ollama_not_running_falls_back_to_the_data():
    def unavailable(question, facts):
        raise assistant.AssistantUnavailable("Ollama is not running (start it with: ollama serve)")

    result = assistant.answer("Which station has the highest reading?", make_facts(), ask=unavailable)
    assert result["method"] == "template" and "Ollama is not running" in result["note"]
    assert "Gulberg III" in result["answer"] and "568.0" in result["answer"]


def test_health_questions_never_reach_the_model():
    ask, calls = fake_model("Yes, go jogging.")
    result = assistant.answer("Is it safe to go jogging?", make_facts(), ask=ask)
    assert calls == []
    assert result["answer"].startswith("I can't give health advice")
    assert "Hazardous" in result["answer"]


def test_trend_questions_are_listed_from_the_data():
    ask, calls = fake_model("unused")
    result = assistant.answer("How has pollution changed over the last seven days?", make_facts(), ask=ask)
    assert calls == [] and "+70.5%" in result["answer"] and "still in progress" in result["answer"]


# ---------- template answers never invent data ----------

def test_stale_readings_are_flagged_as_not_current():
    facts = make_facts([reading("Model Town", "Model Town", 300.0, freshness="stale", age=30.0)])
    text = assistant.template_answer("What is the reading in Model Town?", facts)
    assert "stale: 30.0 h old, not current" in text


def test_missing_readings_are_said_to_be_missing():
    facts = make_facts([reading("Model Town", "Model Town", None)])
    assert "no readings stored" in assistant.template_answer("Model Town reading?", facts)


def test_unavailable_horizons_get_a_reason_not_a_number():
    text = assistant.template_answer("What does the forecast say?", make_facts())
    assert "24 h ahead: 277.2" in text
    assert "48 h ahead: unavailable" in text and "72 h ahead: unavailable" in text
    assert "a prediction, not a measurement" in text


def test_no_forecast_at_all_gives_the_reason():
    facts = make_facts(forecast={"sensor": "LA", "available": False,
                                 "reason": "Latest data is 9.0 hours old."})
    text = assistant.template_answer("What is tomorrow's forecast?", facts)
    assert text == "No forecast is available right now: Latest data is 9.0 hours old."


def test_unknown_places_list_the_monitored_areas():
    text = assistant.template_answer("PM2.5 at the airport?", make_facts())
    assert "Gulberg III, DHA Phase 5, Model Town" in text


def test_limitations_answer_uses_the_evaluation_figures():
    text = assistant.template_answer("How reliable is the forecast?", make_facts())
    assert "38.32" in text and "39.22" in text and "not a citywide" in text


def test_every_template_answer_is_grounded():
    facts = make_facts()
    for question in ["Gulberg?", "highest?", "trend this week?", "what is PM2.5?", "why smog?",
                     "forecast?", "limitations?", "airport?", "is it safe outside?"]:
        text = assistant.template_answer(question, facts)
        assert assistant.ungrounded_numbers(text, facts, question) == [], question


# ---------- the Ollama client ----------

def ollama(handler):
    return httpx.Client(base_url="http://ollama", transport=httpx.MockTransport(handler))


def test_ollama_reply_is_read():
    client = ollama(lambda request: httpx.Response(200, json={"message": {"content": " Hello. "}}))
    assert assistant.ask_ollama("q", make_facts(), client) == "Hello."


def test_ollama_sends_the_facts_and_rules():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "ok"}})

    assistant.ask_ollama("Gulberg?", make_facts(), ollama(handler))
    assert seen["messages"][0]["content"] == assistant.SYSTEM_PROMPT
    assert "568.0" in seen["messages"][1]["content"] and "Gulberg?" in seen["messages"][1]["content"]
    assert seen["stream"] is False


def test_ollama_not_running_is_reported():
    def refuse(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(assistant.AssistantUnavailable, match="not running"):
        assistant.ask_ollama("q", make_facts(), ollama(refuse))


def test_missing_model_says_how_to_install_it():
    with pytest.raises(assistant.AssistantUnavailable, match="ollama pull"):
        assistant.ask_ollama("q", make_facts(), ollama(lambda request: httpx.Response(404)))


# ---------- the endpoint ----------

client = TestClient(main.app)


@pytest.fixture
def no_database(monkeypatch):
    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(main, "get_db_connection", Conn)
    monkeypatch.setattr(main.assistant_tools, "gather_facts", lambda conn: make_facts())


def test_endpoint_answers_with_sources_and_disclaimer(no_database, monkeypatch):
    def unavailable(question, facts):
        raise assistant.AssistantUnavailable("Ollama is not running")

    monkeypatch.setattr(assistant, "ask_ollama", unavailable)
    response = client.post("/api/assistant", json={"question": "Which station has the highest reading?"})

    assert response.status_code == 200
    body = response.json()
    assert body["method"] == "template" and "568.0" in body["answer"]
    assert body["disclaimer"] and len(body["sources"]) == 3
    assert body["sources"][0]["as_of"] == "2026-12-03 12:00 Lahore time"


@pytest.mark.parametrize("payload", [{}, {"question": ""}, {"question": "x" * 501}])
def test_endpoint_rejects_bad_questions(no_database, payload):
    assert client.post("/api/assistant", json=payload).status_code == 422


def test_endpoint_only_accepts_post():
    assert client.get("/api/assistant").status_code == 405
