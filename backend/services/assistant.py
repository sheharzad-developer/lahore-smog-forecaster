"""The smog assistant: answers questions from the project's own data.

1. assistant_tools.gather_facts() collects the facts (readings, trend,
   forecast, model limitations) with code.
2. A local model served by Ollama words a short answer from those facts only.
3. Every number in the answer must appear in the facts (allowing rounding);
   otherwise, or if Ollama is not running, a template answer built directly
   from the facts is returned instead. Nothing is sent to an external service.
"""

import json
import logging
import os
import re

import httpx

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")
OLLAMA_TIMEOUT_SECONDS = 90

DISCLAIMER = ("Informational only, based on low-cost sensor data and an experimental model. "
              "Not medical or public-health advice; follow official advisories.")

SYSTEM_PROMPT = """You are the assistant inside the Lahore Smog Forecaster dashboard.
Answer ONLY from the JSON facts provided. Rules:
- Use only numbers that appear in the facts. Never calculate, estimate or invent a reading,
  forecast, percentage or time. If the facts do not contain the answer, say you don't have
  that data.
- Clearly separate measurements (past readings) from predictions (the forecast).
- When you give a reading, say when it was measured (the measured_at time).
- If a reading's freshness is "delayed", "stale" or "no_data", say so.
- If a forecast horizon is unavailable, say it is unavailable and give the reason. Never give
  a number for it.
- Areas marked as proxies use the nearest sensor; mention that when relevant.
- When you describe the forecast, call it an experimental prediction for one sensor, and give
  the time it is for. Never describe it as reliable or citywide.
- For general questions (what PM2.5 means, what causes smog, what a level means), answer from
  the "background" section and say it is general background, not this project's measurements.
- If asked about a place that is not in the facts, say it is not monitored here and list the
  monitored areas.
- Keep answers under 120 words, plain language, no headings.
"""

logger = logging.getLogger("lahore_api")

NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")
MAX_ANSWER_WORDS = 160
HEALTH_WORDS = ("safe", "health", "jog", "run ", "exercise", "outside", "outdoor", "mask",
                "children", "kids", "asthma", "school", "walk", "breathe", "should i")
CATEGORY_NAMES = ("good", "moderate", "unhealthy for sensitive groups", "unhealthy",
                  "very unhealthy", "hazardous")


class AssistantUnavailable(RuntimeError):
    """The local model could not be used (not running, missing, or timed out)."""


# ---------- grounding check ----------

def numbers_in(text: str) -> list[float]:
    return [float(n) for n in NUMBER.findall(text.replace(",", ""))]


def ungrounded_numbers(answer: str, facts: dict, question: str = "") -> list[float]:
    """Numbers in the answer that the facts (or the question) don't contain.

    A number counts as grounded if it equals a fact, or a fact rounded to 0,
    1 or 2 decimals (so 277.2 may be written as 277).
    """
    allowed = set(range(11))  # small counts ("7 days", "2 of 3", "5 sensors")
    for value in numbers_in(json.dumps(facts, ensure_ascii=False)) + numbers_in(question):
        allowed.update({value, round(value), round(value, 1), round(value, 2)})
    return [n for n in numbers_in(answer) if n not in allowed]


def wrong_categories(answer: str, facts: dict) -> list[str]:
    """Air quality categories named in the answer that no current reading has.

    The categories of current readings are computed by code; a small model
    can attach the wrong one to a number, so any other category is refused.
    """
    text = answer.lower()
    named = set()
    for name in sorted(CATEGORY_NAMES, key=len, reverse=True):  # longest first
        if name in text:
            named.add(name)
            text = text.replace(name, " ")
    actual = {r["category"].lower() for r in facts["measurements"]["current_by_sensor"] if r["category"]}
    return sorted(named - actual)


TREND_WORDS = ("trend", "week", "7 days", "seven days", "changed", "last days")


def is_trend_question(question: str) -> bool:
    q = question.lower()
    return any(word in q for word in TREND_WORDS)


def is_health_question(question: str) -> bool:
    q = question.lower() + " "
    return any(word in q for word in HEALTH_WORDS)


# ---------- the local model ----------

def ask_ollama(question: str, facts: dict, client: httpx.Client | None = None) -> str:
    payload = {
        "model": OLLAMA_MODEL,
        "stream": False,
        "options": {"temperature": 0.1, "num_ctx": 8192},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "FACTS:\n" + json.dumps(facts, ensure_ascii=False)
                                        + "\n\nQUESTION: " + question},
        ],
    }
    own = client is None
    client = client or httpx.Client(base_url=OLLAMA_URL, timeout=OLLAMA_TIMEOUT_SECONDS)
    try:
        response = client.post("/api/chat", json=payload)
        if response.status_code == 404:
            raise AssistantUnavailable(f"model '{OLLAMA_MODEL}' is not installed (run: ollama pull {OLLAMA_MODEL})")
        response.raise_for_status()
        return response.json()["message"]["content"].strip()
    except httpx.TimeoutException as exc:
        raise AssistantUnavailable("the local model took too long to answer") from exc
    except httpx.TransportError as exc:
        raise AssistantUnavailable("Ollama is not running (start it with: ollama serve)") from exc
    except (httpx.HTTPStatusError, KeyError, ValueError) as exc:
        raise AssistantUnavailable(f"unexpected reply from Ollama: {exc}") from exc
    finally:
        if own:
            client.close()


# ---------- template answers straight from the facts ----------

def _reading_text(r: dict) -> str:
    if r["pm25"] is None:
        return f"{r['area']} ({r['sensor']}): no readings stored."
    text = f"{r['area']} ({r['sensor']}): {r['pm25']} µg/m³, measured {r['measured_at']}"
    if r["freshness"] != "fresh":
        text += f" ({r['freshness']}: {r['age_hours']} h old, not current)"
    return text + "."


def _forecast_text(forecast: dict) -> str:
    if not forecast["available"]:
        return f"No forecast is available right now: {forecast['reason']}"
    base = forecast["based_on_reading"]
    parts = [f"Forecast for {forecast['sensor']} (a prediction, not a measurement), from the "
             f"{base['pm25']} µg/m³ reading measured {base['measured_at']}:"]
    for h in forecast["horizons"]:
        if h["available"]:
            parts.append(f"{h['hours_ahead']} h ahead: {h['predicted_pm25']} µg/m³ for {h['for_time']}.")
        else:
            parts.append(f"{h['hours_ahead']} h ahead: unavailable. {h['reason_unavailable']}")
    return " ".join(parts)


def _matching_areas(question: str, facts: dict) -> list[dict]:
    q = question.lower()
    found = []
    for r in facts["measurements"]["current_by_sensor"]:
        names = {r["area"].lower(), r["sensor"].lower(), r["area"].lower().split(" phase")[0]}
        if r["area"].lower().startswith("gulberg"):
            names.add("gulberg")
        if any(name in q for name in names):
            found.append(r)
    return found


def template_answer(question: str, facts: dict) -> str:
    """A plain answer built only from the facts, picked by keywords."""
    q = question.lower()
    m, model, bg = facts["measurements"], facts["model"], facts["background"]
    readings = m["current_by_sensor"]

    if is_health_question(question):
        current = " ".join(
            _reading_text(r)[:-1] + (f", category {r['category']} (US EPA, for 24-hour averages)."
                                     if r["category"] else ".")
            for r in readings)
        return ("I can't give health advice; please follow official advisories. What the data shows: "
                + current + " " + bg["pm25"])
    if any(w in q for w in ("limitation", "accurate", "accuracy", "reliable", "trust", "interpret")):
        t = model["held_out_test"]
        return (f"On held-out data ({t['period']}) the 24-hour model's average error was {t['mae']} µg/m³ "
                f"against {t['persistence_mae']} for persistence ({model['persistence_means']}), about "
                f"{t['improvement_over_persistence_pct']}% better; it beat persistence in "
                f"{t['months_beating_persistence']} test months. " + " ".join(model["limitations"]))
    if any(w in q for w in ("forecast", "predict", "tomorrow", "next day", "48", "72", "unavailable")):
        return _forecast_text(facts["predictions"]["forecast_24h"])
    if is_trend_question(question):
        lines = []
        for t in m["last_7_days"]:
            if t["change_first_to_last_day_pct"] is None:
                lines.append(f"{t['area']}: not enough readings this week.")
            else:
                lines.append(f"{t['area']}: daily average {t['first_day_average']} → {t['last_day_average']} µg/m³ "
                             f"({t['change_first_to_last_day_pct']:+}%), week average {t['week_average']}.")
        partial = " The latest day is still in progress." if any(t["last_day_is_partial"] for t in m["last_7_days"]) else ""
        return "Daily averages over the last 7 days (measurements): " + " ".join(lines) + partial
    if any(w in q for w in ("highest", "worst", "most polluted", "maximum", "which station")):
        top = m["highest_current"]
        if top["result"] is None:
            return top["reason"]
        r = top["result"]
        return (f"The highest current reading is in {r['area']} ({r['sensor']}): {r['pm25']} µg/m³, "
                f"measured {r['measured_at']}, among {top['compared']} sensors with fresh data.")
    if any(w in q for w in ("cause", "factor", "why", "contribut")):
        return bg["smog_factors"]
    areas = _matching_areas(question, facts)
    if areas:
        return " ".join(_reading_text(r) for r in areas)
    asks_meaning = any(w in q for w in ("what is", "what's", "mean", "what does", "explain"))
    if asks_meaning and any(w in q for w in ("pm2.5", "pm 2.5", "pm25", "particulate")):
        return bg["pm25"]
    covered = ", ".join(r["area"] for r in readings)
    return ("I can answer about current readings, the last 7 days, the 24-hour forecast and the model's "
            f"limitations for these areas: {covered}. Current readings: "
            + " ".join(_reading_text(r) for r in readings))


# ---------- putting it together ----------

def sources(facts: dict) -> list[dict]:
    newest = max((r["measured_at"] for r in facts["measurements"]["current_by_sensor"] if r["measured_at"]),
                 default=None)
    forecast = facts["predictions"]["forecast_24h"]
    return [
        {"label": "Sensor readings (OpenAQ, stored hourly)", "as_of": newest},
        {"label": f"24-hour forecast ({forecast['sensor']})",
         "as_of": forecast["based_on_reading"]["measured_at"] if forecast["available"] else None},
        {"label": "Model evaluation (held-out test, Sept–Nov 2026)", "as_of": None},
    ]


def answer(question: str, facts: dict, ask=None) -> dict:
    """Answer with the local model if possible and grounded, else from the template."""
    ask = ask or ask_ollama
    result = {"question": question, "disclaimer": DISCLAIMER, "sources": sources(facts),
              "facts_gathered_at": facts["gathered_at"], "model": OLLAMA_MODEL}
    if is_health_question(question):
        return {**result, "answer": template_answer(question, facts), "method": "template",
                "note": "Health questions are answered directly from the data, without the language model."}
    if is_trend_question(question):
        # 35 daily figures: a small model writes them out at length, so list them directly
        return {**result, "answer": template_answer(question, facts), "method": "template",
                "note": "Weekly trends are listed directly from the data."}
    try:
        text = ask(question, facts)
        unknown = ungrounded_numbers(text, facts, question)
        if not text:
            note = "the local model returned an empty answer"
        elif unknown:
            note = "the local model's answer contained numbers not found in the data"
            logger.warning("Assistant answer rejected; ungrounded numbers: %s", unknown[:5])
        elif wrong_categories(text, facts):
            note = "the local model's answer named an air quality category the data does not support"
            logger.warning("Assistant answer rejected; categories: %s", wrong_categories(text, facts))
        elif len(text.split()) > MAX_ANSWER_WORDS:
            note = "the local model's answer was too long"
        else:
            return {**result, "answer": text, "method": "local_model", "note": None}
    except AssistantUnavailable as exc:
        note = str(exc)
        logger.warning("Assistant using template answer: %s", note)

    return {**result, "answer": template_answer(question, facts), "method": "template",
            "note": f"Answered directly from the data because {note}."}
