import os
import time
from datetime import datetime, timezone

import requests


SPORTS_URL = "https://v3.football.api-sports.io"
_cache = {}
_cache_lock_until = {}


def cached(key, ttl):
    item = _cache.get(key)
    if item and item["expires"] > time.monotonic():
        return item["value"]
    return None


def cache(key, value, ttl):
    _cache[key] = {"value": value, "expires": time.monotonic() + ttl}
    return value


def api_football(path, **params):
    key = (os.getenv("API_FOOTBALL_KEY") or "").strip()
    if not key:
        raise RuntimeError("Jogos em direto ainda não configurados (API_FOOTBALL_KEY).")
    response = requests.get(
        SPORTS_URL + path,
        headers={"x-apisports-key": key},
        params=params,
        timeout=20,
    )
    if response.status_code == 429:
        raise RuntimeError("Limite temporário da API-Football atingido.")
    if not response.ok:
        raise RuntimeError(f"API-Football devolveu erro {response.status_code}.")
    data = response.json()
    errors = data.get("errors")
    if errors:
        detail = str(errors)
        raise RuntimeError(f"API-Football indisponível: {detail[:180]}")
    return data.get("response", [])


def live_fixtures():
    existing = cached("live-fixtures", 45)
    if existing is not None:
        return existing
    fixtures = api_football("/fixtures", live="all", timezone="Europe/Lisbon")
    simplified = []
    for item in fixtures:
        fixture = item["fixture"]
        league = item["league"]
        teams = item["teams"]
        goals = item["goals"]
        events = item.get("events") or []
        latest = events[-1] if events else {}
        simplified.append(
            {
                "id": fixture["id"],
                "status": fixture["status"]["short"],
                "minute": fixture["status"]["elapsed"],
                "date": fixture["date"],
                "league": league["name"],
                "country": league["country"],
                "home": teams["home"]["name"],
                "home_logo": teams["home"].get("logo"),
                "away": teams["away"]["name"],
                "away_logo": teams["away"].get("logo"),
                "home_goals": goals["home"] or 0,
                "away_goals": goals["away"] or 0,
                "latest_event": latest.get("detail"),
                "latest_event_type": latest.get("type"),
                "latest_event_player": (latest.get("player") or {}).get("name"),
                "latest_event_id": (
                    f"{latest.get('time', {}).get('elapsed')}:{latest.get('type')}:"
                    f"{latest.get('detail')}:{(latest.get('player') or {}).get('name')}"
                    if latest else None
                ),
            }
        )
    simplified.sort(
        key=lambda item: (
            item["country"] not in ("Portugal", "England", "Spain", "Germany", "Italy", "France"),
            item["league"],
        )
    )
    return cache("live-fixtures", simplified, 45)


def fixture_odds(fixture_id):
    key = f"odds-{fixture_id}"
    existing = cached(key, 60)
    if existing is not None:
        return existing
    response = api_football("/odds", fixture=fixture_id)
    offers = []
    for bookmaker in (response[0].get("bookmakers", []) if response else []):
        market = next(
            (
                bet
                for bet in bookmaker.get("bets", [])
                if bet.get("id") == 1 or bet.get("name") == "Match Winner"
            ),
            None,
        )
        if not market:
            continue
        values = {
            entry["value"]: float(entry["odd"])
            for entry in market.get("values", [])
            if entry.get("odd")
        }
        if {"Home", "Draw", "Away"} <= set(values):
            offers.append(
                {
                    "bookmaker": bookmaker["name"],
                    "home": values["Home"],
                    "draw": values["Draw"],
                    "away": values["Away"],
                }
            )
    return cache(key, offers, 60)


def latest_news(limit=10):
    existing = cached(f"news-{limit}", 180)
    if existing is not None:
        return existing
    query = "últimas notícias futebol hoje Portugal transferências jogos ao vivo"
    tavily_key = (os.getenv("TAVILY_API_KEY") or "").strip()
    results = []
    if tavily_key:
        response = requests.post(
            "https://api.tavily.com/search",
            headers={"Authorization": f"Bearer {tavily_key}"},
            json={
                "query": query,
                "topic": "news",
                "time_range": "day",
                "max_results": limit,
                "search_depth": "basic",
            },
            timeout=20,
        )
        if response.ok:
            results = [
                {
                    "title": item.get("title", ""),
                    "url": item.get("url", ""),
                    "summary": item.get("content", "")[:240],
                    "published": item.get("published_date"),
                }
                for item in response.json().get("results", [])
            ]
    if not results:
        try:
            from ddgs import DDGS

            results = [
                {
                    "title": item.get("title", ""),
                    "url": item.get("url", ""),
                    "summary": item.get("body", "")[:240],
                    "published": item.get("date"),
                }
                for item in DDGS().news(query, max_results=limit)
            ]
        except Exception:
            results = []
    results = [item for item in results if item["title"] and item["url"]][:limit]
    return cache(f"news-{limit}", results, 180)


def fixture_context(fixtures):
    if not fixtures:
        return "Sem jogos em curso confirmados pela API neste momento."
    return "\n".join(
        (
            f"- {item['league']}: {item['home']} {item['home_goals']}–"
            f"{item['away_goals']} {item['away']} ({item['minute'] or 0}', {item['status']})"
        )
        for item in fixtures[:20]
    )


def fixture_analysis_context(fixture_id):
    data = api_football("/fixtures", id=fixture_id, timezone="Europe/Lisbon")
    if not data:
        raise RuntimeError("O jogo deixou de estar disponível na API-Football.")
    item = data[0]
    fixture = item["fixture"]
    teams = item["teams"]
    goals = item["goals"]
    statistics = api_football("/fixtures/statistics", fixture=fixture_id)
    events = item.get("events") or []
    statistic_lines = []
    for team in statistics:
        values = {
            entry["type"]: entry["value"]
            for entry in team.get("statistics", [])
            if entry.get("value") is not None
        }
        statistic_lines.append(
            f"{team['team']['name']}: posse={values.get('Ball Possession')}, "
            f"remates={values.get('Total Shots')}, remates à baliza={values.get('Shots on Goal')}, "
            f"cantos={values.get('Corner Kicks')}, faltas={values.get('Fouls')}, "
            f"exp. golos={values.get('expected_goals')}"
        )
    event_lines = [
        f"{event.get('time', {}).get('elapsed')}': {event.get('type')} - "
        f"{event.get('detail')} - {(event.get('player') or {}).get('name') or ''}"
        for event in events[-12:]
    ]
    return {
        "fixture": fixture,
        "summary": (
            f"{item['league']['name']} | {teams['home']['name']} {goals['home'] or 0}-"
            f"{goals['away'] or 0} {teams['away']['name']} | "
            f"minuto {fixture['status']['elapsed']}, estado {fixture['status']['short']}\n"
            + "\n".join(statistic_lines)
            + "\nEventos recentes:\n"
            + "\n".join(event_lines)
        ),
    }
