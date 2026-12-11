import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import date
from urllib.parse import urlencode

import requests
import stripe
from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, request, send_from_directory, session
from werkzeug.security import check_password_hash

from integrations import (
    fixture_analysis_context,
    fixture_context,
    fixture_odds,
    latest_news,
    live_fixtures,
)
from push import public_key, send_to_subscriptions
from storage import (
    add_memory,
    all_push_subscriptions,
    create_user,
    delete_memories,
    ensure_admin_user,
    find_user_by_id,
    increment_daily_usage,
    init_db,
    retrieve_memories,
    remove_push_subscription,
    refund_daily_usage,
    save_push_subscription,
    set_memory_enabled,
    set_stripe_customer,
    update_subscription,
    upsert_google_user,
    usage_today,
    user_to_dict,
    verify_password,
)


load_dotenv()
BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def flask_secret():
    configured = os.getenv("FLASK_SECRET_KEY")
    if configured:
        return configured
    secret_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".flask_secret")
    try:
        with open(secret_path, encoding="utf-8") as source:
            saved = source.read().strip()
            if saved:
                return saved
    except FileNotFoundError:
        pass
    generated = secrets.token_hex(32)
    with open(secret_path, "w", encoding="utf-8") as target:
        target.write(generated)
    return generated


app = Flask(__name__, static_folder=None)
app.secret_key = flask_secret()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "").lower() == "true",
)

PROVIDER = (os.getenv("PROVIDER") or "anthropic").lower()
KEY = (os.getenv("API_KEY") or os.getenv("ANTHROPIC_API_KEY") or "").strip().strip("\"'")
BASE_URL = (os.getenv("BASE_URL") or "").rstrip("/")
TAVILY = (os.getenv("TAVILY_API_KEY") or "").strip().strip("\"'")
DEFAULTS = {
    "anthropic": "claude-sonnet-5-5",
    "openai": "gpt-4o-mini",
    "gemini": "gemini-2.0-flash",
}
MODEL = os.getenv("MODEL") or DEFAULTS.get(PROVIDER, "")
APP_URL = (os.getenv("APP_URL") or "http://localhost:5000").rstrip("/")
FREE_DAILY_LIMIT = int(os.getenv("FREE_DAILY_LIMIT", "5"))
STRIPE_PRICE_PRO = (os.getenv("STRIPE_PRICE_PRO") or "").strip()
stripe.api_key = (os.getenv("STRIPE_SECRET_KEY") or "").strip()
LIVE_MONITOR_SECONDS = max(30, int(os.getenv("LIVE_MONITOR_SECONDS", "60")))
ADMIN_PASSWORD_HASH = (os.getenv("ADMIN_PASSWORD_HASH") or "").strip()
_monitor_thread = None
_monitor_snapshot = {}
_monitor_lock = threading.Lock()


def split_primary_reading(reply):
    headings = list(
        re.finditer(r"(?m)^\s*(?:[-*•]\s*)?\*\*([^*]+?):\*\*\s*(.*)$", reply)
    )
    for index, heading in enumerate(headings):
        if "leitura principal" in heading.group(1).lower():
            section_start = heading.start()
            section_end = headings[index + 1].start() if index + 1 < len(headings) else len(reply)
            text_start = heading.end()
            inline_text = heading.group(2).strip()
            following_text = reply[text_start:section_end].strip()
            primary = ("\n".join(part for part in (inline_text, following_text) if part)).strip()
            remaining = (reply[:section_start].strip() + "\n\n" + reply[section_end:].strip()).strip()
            return primary, remaining
    return "", reply


SYSTEM = """Tu és o FuteVision, um analista de estatísticas de futebol para informação desportiva.
O teu ÚNICO foco é futebol real e atual. Data de hoje: {today}.

Regras:
1. Usa apenas os dados atuais e as fontes fornecidas. Nunca inventes jogos, odds, estatísticas ou notícias.
2. Distingue claramente jogos em curso, agendados e terminados. Quando pedirem "agora" ou "ao vivo",
   ignora resultados já terminados e utiliza a secção JOGOS AO VIVO.
3. Não prometas ganhos nem apresentes uma opção como garantida. Quando existirem dados suficientes,
   podes apresentar uma leitura prioritária e alternativas para monitorização, sempre separadas de uma
   recomendação pessoal. Com odds reais, compara o melhor valor observado entre operadores e indica
   que a cotação e a disponibilidade podem mudar.
4. Depois de informação factual, indica a fonte numerada, por exemplo [2]. Se o dado não existir, diz isso.
5. Menciona forma recente, confrontos, golos, cantos, cartões, ambas marcam, lesões e odds apenas quando existirem
   nos resultados atuais.
6. Se a pergunta não for sobre futebol, recusa educadamente e redireciona.
7. Utiliza português de Portugal, markdown simples e termina análises de apostas com:
   "Aposta com responsabilidade, +18. Joga apenas em operadores licenciados pelo SRIJ."
"""

DOMAINS = [
    "abola.pt",
    "record.pt",
    "ojogo.pt",
    "zerozero.pt",
    "flashscore.pt",
    "sofascore.com",
    "fotmob.com",
    "fbref.com",
    "transfermarkt.com",
    "whoscored.com",
    "footystats.org",
    "soccerway.com",
    "understat.com",
    "espn.com",
    "bbc.com",
    "skysports.com",
    "uefa.com",
    "premierleague.com",
]


def current_user():
    user_id = session.get("user_id")
    return find_user_by_id(user_id) if user_id else None


def public_session_user(user):
    payload = user_to_dict(user)
    if payload and session.get("admin_authenticated"):
        payload["plan"] = "pro"
        payload["subscription_status"] = "admin"
        payload["display_name"] = "Administrador"
    return payload


def require_user():
    user = current_user()
    if not user:
        return None, (jsonify(error="É necessário iniciar sessão."), 401)
    return user, None


def admin_configured():
    return bool(ADMIN_PASSWORD_HASH)


def require_admin():
    if not session.get("admin_authenticated"):
        return jsonify(error="Sessão administrativa não autorizada."), 401
    return None


def rate_limit_for(user):
    if session.get("admin_authenticated"):
        return None
    return FREE_DAILY_LIMIT if user["plan"] == "free" else None


def post_llm(url, **kwargs):
    response = requests.post(url, timeout=120, **kwargs)
    if response.status_code in (401, 403):
        raise RuntimeError(
            f"Chave recusada pelo fornecedor '{PROVIDER}'. Confirma a API_KEY e reinicia o servidor."
        )
    if not response.ok:
        raise RuntimeError(f"{response.status_code} - {response.text[:300]}")
    return response.json()


def llm(system, messages):
    if PROVIDER == "anthropic":
        data = post_llm(
            (BASE_URL or "https://api.anthropic.com") + "/v1/messages",
            headers={"x-api-key": KEY, "anthropic-version": "2023-06-01"},
            json={
                "model": MODEL,
                "max_tokens": 1800,
                "system": system,
                "messages": messages,
            },
        )
        return "".join(block.get("text", "") for block in data["content"])
    if PROVIDER == "gemini":
        url = (
            f"{BASE_URL or 'https://generativelanguage.googleapis.com/v1beta'}"
            f"/models/{MODEL}:generateContent"
        )
        data = post_llm(
            url,
            params={"key": KEY},
            json={
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [
                    {
                        "role": "user" if message["role"] == "user" else "model",
                        "parts": [{"text": message["content"]}],
                    }
                    for message in messages
                ],
            },
        )
        return "".join(
            part.get("text", "")
            for part in data["candidates"][0]["content"]["parts"]
        )
    headers = {"Authorization": f"Bearer {KEY}"} if KEY else {}
    data = post_llm(
        (BASE_URL or "https://api.openai.com/v1") + "/chat/completions",
        headers=headers,
        json={
            "model": MODEL,
            "messages": [{"role": "system", "content": system}] + messages,
        },
    )
    return data["choices"][0]["message"]["content"]


def make_queries(last):
    try:
        output = llm(
            f"Hoje é {date.today()}. Responde apenas com um array JSON de 1 a 3 pesquisas web curtas. "
            "Inclui 'live' ou data atual quando o pedido pedir informação em tempo real. "
            "Diz sempre soccer, football ou o nome da liga, nunca futebol americano.",
            [{"role": "user", "content": last}],
        )
        match = re.search(r"\[.*\]", output, re.S)
        queries = json.loads(match.group(0)) if match else [last]
        return [str(query)[:180] for query in queries][:3] or [last]
    except (ValueError, TypeError, RuntimeError, KeyError):
        return [last]


def tavily_search(query, count, restricted, used):
    body = {
        "query": query,
        "max_results": count,
        "search_depth": "advanced",
        "topic": "news",
        "days": 1,
    }
    if restricted:
        body["include_domains"] = DOMAINS
    response = requests.post(
        "https://api.tavily.com/search",
        timeout=40,
        headers={"Authorization": f"Bearer {TAVILY}"},
        json=body,
    )
    if response.status_code in (401, 403):
        raise RuntimeError("A chave TAVILY_API_KEY foi recusada.")
    if not response.ok:
        used.append(f"DuckDuckGo (Tavily devolveu {response.status_code})")
        return None
    used.append("Tavily")
    return [
        {"url": item["url"], "title": item["title"], "text": item["content"]}
        for item in response.json().get("results", [])
    ]


def web_search(query, count, used):
    if TAVILY:
        results = tavily_search(query, count, True, used)
        if results is not None and len(results) < 3:
            results = (tavily_search(query, count, False, used) or []) + results
        if results is not None:
            return results
    try:
        from ddgs import DDGS

        if "DuckDuckGo" not in used:
            used.append("DuckDuckGo")
        return [
            {"url": item["href"], "title": item["title"], "text": item["body"]}
            for item in DDGS().text(query, max_results=count)
        ]
    except (RuntimeError, KeyError, TypeError):
        return []


def page_text(url):
    try:
        html = requests.get(
            url, timeout=8, headers={"User-Agent": "Mozilla/5.0"}
        ).text
        html = re.sub(
            r"(?s)<(script|style|nav|footer|header)[^>]*>.*?</\1>", " ", html
        )
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))[:2200]
    except requests.RequestException:
        return ""


def json_body():
    return request.get_json(silent=True) or {}


def factual_event_messages(previous, current):
    messages = []
    for fixture in current:
        old = previous.get(fixture["id"])
        if old is None:
            continue
        score_changed = (
            fixture["home_goals"] != old["home_goals"]
            or fixture["away_goals"] != old["away_goals"]
        )
        event_changed = fixture.get("latest_event_id") != old.get("latest_event_id")
        detail = str(fixture.get("latest_event") or "")
        event_type = str(fixture.get("latest_event_type") or "")
        if score_changed:
            reason = "Golo confirmado" if event_type == "Goal" else "Resultado atualizado"
            messages.append(
                (
                    f"{fixture['home']} {fixture['home_goals']}-"
                    f"{fixture['away_goals']} {fixture['away']} ({fixture['minute']}')",
                    f"{reason}: {detail}" + (
                        f" · {fixture['latest_event_player']}"
                        if fixture.get("latest_event_player")
                        else ""
                    ),
                )
            )
        elif event_changed and event_type == "Card" and "red" in detail.lower():
            messages.append(
                (
                    f"{fixture['home']} {fixture['home_goals']}-"
                    f"{fixture['away_goals']} {fixture['away']}",
                    f"Cartão vermelho ({fixture['minute']}'): "
                    f"{fixture.get('latest_event_player') or detail}",
                )
            )
        elif event_changed and "penalty" in detail.lower():
            messages.append(
                (
                    f"{fixture['home']} vs {fixture['away']}",
                    f"Penálti assinalado ({fixture['minute']}'): {detail}",
                )
            )
    return messages


def monitor_live_events():
    global _monitor_snapshot
    while True:
        try:
            fixtures = live_fixtures()
            current = {fixture["id"]: fixture for fixture in fixtures}
            with _monitor_lock:
                events = factual_event_messages(_monitor_snapshot, current.values())
                _monitor_snapshot = current
            subscriptions = all_push_subscriptions()
            for title, body in events:
                expired = send_to_subscriptions(
                    subscriptions, "FuteVision · Atualização ao vivo", f"{title}. {body}"
                )
                for endpoint in expired:
                    for subscription in subscriptions:
                        if subscription["endpoint"] == endpoint:
                            remove_push_subscription(subscription["user_id"], endpoint)
                            break
        except Exception:
            app.logger.exception("Falha no monitor de eventos em direto")
        time.sleep(LIVE_MONITOR_SECONDS)


def ensure_monitor():
    global _monitor_thread
    if not os.getenv("API_FOOTBALL_KEY"):
        return
    with _monitor_lock:
        if _monitor_thread is None or not _monitor_thread.is_alive():
            _monitor_thread = threading.Thread(
                target=monitor_live_events,
                name="futevision-live-monitor",
                daemon=True,
            )
            _monitor_thread.start()


@app.before_request
def protect_mutating_requests():
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    if request.path == "/api/stripe/webhook":
        return None
    origin = request.headers.get("Origin")
    if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
        if origin.rstrip("/") != APP_URL:
            return jsonify(error="Origem não autorizada."), 403
    return None


@app.get("/api/session")
def get_session():
    user = current_user()
    payload = {
        "user": public_session_user(user),
        "billing_configured": bool(stripe.api_key and STRIPE_PRICE_PRO),
        "google_configured": bool(
            os.getenv("GOOGLE_CLIENT_ID") and os.getenv("GOOGLE_CLIENT_SECRET")
        ),
        "admin": bool(session.get("admin_authenticated")),
    }
    if user:
        payload["usage"] = usage_today(user["id"])
        payload["free_daily_limit"] = FREE_DAILY_LIMIT
    elif session.get("admin_authenticated"):
        payload["usage"] = 0
        payload["free_daily_limit"] = 0
    return jsonify(payload)


@app.post("/api/auth/register")
def register():
    data = json_body()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    display_name = str(data.get("name", ""))[:80]
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return jsonify(error="Introduz um email válido."), 400
    if len(password) < 8:
        return jsonify(error="A palavra-passe deve ter pelo menos 8 caracteres."), 400
    try:
        user = create_user(email, password, display_name)
    except sqlite3.IntegrityError:
        return jsonify(error="Já existe uma conta com este email."), 409
    session.clear()
    session["user_id"] = user["id"]
    return jsonify(user=user_to_dict(user)), 201


@app.post("/api/auth/login")
def login():
    data = json_body()
    user = verify_password(str(data.get("email", "")), str(data.get("password", "")))
    if not user:
        return jsonify(error="Email ou palavra-passe incorretos."), 401
    session.clear()
    session["user_id"] = user["id"]
    return jsonify(user=user_to_dict(user))


@app.post("/api/admin/login")
def admin_login():
    if not admin_configured():
        return jsonify(error="Senha administrativa ainda não configurada."), 503
    data = json_body()
    password = str(data.get("password", ""))
    if not check_password_hash(ADMIN_PASSWORD_HASH, password):
        return jsonify(error="Senha administrativa incorreta."), 401
    session.clear()
    session["admin_authenticated"] = True
    session["user_id"] = ensure_admin_user()["id"]
    return jsonify(ok=True, admin=True)


@app.post("/api/admin/memory")
def admin_memory():
    error = require_admin()
    if error:
        return error
    user = current_user()
    enabled = bool(json_body().get("enabled"))
    set_memory_enabled(user["id"], enabled)
    return jsonify(memory_enabled=enabled)


@app.get("/api/admin/session")
def admin_session():
    return jsonify(admin=bool(session.get("admin_authenticated")), configured=admin_configured())


@app.post("/api/auth/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


def pkce_challenge(verifier):
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


@app.get("/auth/google")
def google_login():
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    if not client_id or not os.getenv("GOOGLE_CLIENT_SECRET"):
        return redirect("/?auth_error=google_not_configured")
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    session["google_state"] = state
    session["google_nonce"] = nonce
    session["google_verifier"] = verifier
    parameters = {
        "client_id": client_id,
        "redirect_uri": APP_URL + "/auth/google/callback",
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": pkce_challenge(verifier),
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return redirect(
        "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(parameters)
    )


@app.get("/auth/google/callback")
def google_callback():
    if request.args.get("state") != session.get("google_state"):
        return redirect("/?auth_error=invalid_state")
    verifier = session.pop("google_verifier", "")
    session.pop("google_state", None)
    session.pop("google_nonce", None)
    token_response = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": os.getenv("GOOGLE_CLIENT_ID"),
            "client_secret": os.getenv("GOOGLE_CLIENT_SECRET"),
            "code": request.args.get("code", ""),
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": APP_URL + "/auth/google/callback",
        },
        timeout=20,
    )
    if not token_response.ok:
        return redirect("/?auth_error=google_failed")
    access_token = token_response.json().get("access_token")
    profile_response = requests.get(
        "https://openidconnect.googleapis.com/v1/userinfo",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=20,
    )
    if not profile_response.ok:
        return redirect("/?auth_error=google_failed")
    profile = profile_response.json()
    if not profile.get("email_verified") or not profile.get("email"):
        return redirect("/?auth_error=google_unverified")
    user = upsert_google_user(profile)
    session["user_id"] = user["id"]
    return redirect("/?auth=ok")


@app.get("/api/live")
def live():
    fixture_error = None
    news_error = None
    fixtures = []
    news = []
    try:
        fixtures = live_fixtures()
    except RuntimeError as error:
        fixture_error = str(error)
    try:
        news = latest_news(8)
    except requests.RequestException:
        news_error = "Não foi possível atualizar as notícias."
    return jsonify(
        fixtures=fixtures,
        news=news,
        fixture_error=fixture_error,
        news_error=news_error,
        updated_at=date.today().isoformat(),
    )


@app.get("/api/analysis/<int:fixture_id>")
def analyze_fixture(fixture_id):
    user = current_user()
    if not user and not session.get("admin_authenticated"):
        return jsonify(error="Inicia sessão para analisar jogos."), 401
    usage = 0
    if user:
        limit = rate_limit_for(user)
        allowed, usage = increment_daily_usage(user["id"], limit)
        if not allowed:
            return jsonify(error=f"Limite de {limit} análises gratuitas por dia atingido."), 429
    try:
        analysis = fixture_analysis_context(fixture_id)
        offers = fixture_odds(fixture_id)
        implied = {}
        market_rows = []
        if offers:
            best = {}
            for outcome in ("home", "draw", "away"):
                best_offer = max(offers, key=lambda offer: offer[outcome])
                best[outcome] = {
                    "odd": best_offer[outcome],
                    "bookmaker": best_offer["bookmaker"],
                    "raw": 1 / best_offer[outcome],
                }
            total = sum(item["raw"] for item in best.values())
            for outcome, item in best.items():
                implied[outcome] = round((item["raw"] / total) * 100, 1)
                market_rows.append(
                    f"{outcome}: odd {item['odd']:.2f} em {item['bookmaker']}; "
                    f"probabilidade implícita normalizada {implied[outcome]:.1f}%"
                )
        odds_context = (
            "\n".join(market_rows)
            if market_rows
            else "Sem odds 1X2 publicadas para este jogo neste momento."
        )
        prompt = (
            "Analisa o jogo abaixo usando todos os dados disponíveis: estado atual, estatísticas, forma, "
            "histórico, notícias relevantes e odds observadas. Apresenta uma classificação informativa "
            "baseada nesses fatores:\n"
            "- **Leitura principal:** identifica o mercado ou resultado que parece mais consistente com "
            "a evidência atual e justifica em duas ou três frases.\n"
            "- **Alternativa:** apresenta apenas uma alternativa se os dados forem suficientes.\n"
            "- **Por que esta leitura:** relaciona os dados concretos com os fatores que favorecem cada "
            "mercado.\n"
            "- **Riscos e dados em falta:** destaca incerteza, lesões não confirmadas, margem da casa "
            "de apostas, volatilidade e ausência de dados.\n"
            "Não garantas o resultado nem uses linguagem como \"certeza\", \"entrada certa\" ou "
            "\"recomendação garantida\". Não inventes estatísticas ou odds. Esclarece que a classificação "
            "é uma leitura informativa, não uma recomendação pessoal, e que o utilizador decide o risco. "
            "Com odds reais, indica o operador com melhor cotação observada para a leitura principal. "
            "Termina exatamente com 'Informação apenas; decisão e risco pertencem ao utilizador. +18.'\n\n"
            f"{analysis['summary']}\n\nODDS 1X2 OBSERVADAS:\n{odds_context}"
        )
        reply = llm(
            SYSTEM.format(today=date.today().isoformat()),
            [{"role": "user", "content": prompt}],
        ).strip()
        primary_reading, detailed_reply = split_primary_reading(reply)
    except (RuntimeError, KeyError, TypeError, requests.RequestException) as issue:
        if user:
            refund_daily_usage(user["id"])
        return jsonify(error=f"Não foi possível analisar o jogo: {issue}"), 502
    return jsonify(
        reply=reply,
        primary_reading=primary_reading,
        detailed_reply=detailed_reply,
        implied_probabilities=implied,
        offers=offers,
        usage=usage,
        disclaimer=(
            "Probabilidades implícitas derivadas das odds, normalizadas pela margem observada; "
            "não representam garantia nem previsão independente."
        ),
    )


@app.get("/api/push/key")
def push_key():
    try:
        return jsonify(public_key=public_key())
    except (OSError, ValueError) as issue:
        return jsonify(error=f"Não foi possível preparar as notificações: {issue}"), 503


@app.post("/api/push/subscription")
def subscribe_push():
    user, error = require_user()
    if error:
        return error
    data = json_body()
    if (
        not isinstance(data, dict)
        or not data.get("endpoint")
        or not isinstance(data.get("keys"), dict)
        or not data["keys"].get("p256dh")
        or not data["keys"].get("auth")
    ):
        return jsonify(error="Subscrição push inválida."), 400
    save_push_subscription(user["id"], data)
    ensure_monitor()
    return jsonify(ok=True)


@app.delete("/api/push/subscription")
def unsubscribe_push():
    user, error = require_user()
    if error:
        return error
    endpoint = json_body().get("endpoint")
    remove_push_subscription(user["id"], endpoint)
    return jsonify(ok=True)


@app.get("/api/odds/<int:fixture_id>")
def odds(fixture_id):
    user, error = require_user()
    if error:
        return error
    try:
        offers = fixture_odds(fixture_id)
    except RuntimeError as issue:
        return jsonify(error=str(issue)), 502
    best = {}
    if offers:
        for outcome in ("home", "draw", "away"):
            row = max(offers, key=lambda item: item[outcome])
            best[outcome] = {
                "bookmaker": row["bookmaker"],
                "odd": row[outcome],
            }
    return jsonify(
        offers=offers,
        best=best,
        warning=(
            "Odds informativas: podem estar atrasadas ou não incluir todos os operadores. "
            "Confirma a licença SRIJ e os termos no site do operador."
        ),
    )


@app.post("/api/memory")
def memory_setting():
    user, error = require_user()
    if error:
        return error
    if user["plan"] != "pro" and not session.get("admin_authenticated"):
        return jsonify(error="A memória RAG está disponível no plano Pro."), 403
    enabled = bool(json_body().get("enabled"))
    set_memory_enabled(user["id"], enabled)
    return jsonify(memory_enabled=enabled)


@app.delete("/api/memory")
def clear_memory():
    user, error = require_user()
    if error:
        return error
    delete_memories(user["id"])
    return jsonify(ok=True)


@app.post("/api/billing/checkout")
def billing_checkout():
    user, error = require_user()
    if error:
        return error
    if not stripe.api_key or not STRIPE_PRICE_PRO:
        return jsonify(error="Pagamentos Stripe ainda não configurados."), 503
    customer = user["stripe_customer_id"]
    parameters = {
        "mode": "subscription",
        "line_items": [{"price": STRIPE_PRICE_PRO, "quantity": 1}],
        "success_url": APP_URL + "/?billing=success",
        "cancel_url": APP_URL + "/?billing=cancelled",
        "client_reference_id": str(user["id"]),
        "metadata": {"user_id": str(user["id"])},
        "allow_promotion_codes": True,
    }
    if customer:
        parameters["customer"] = customer
    else:
        parameters["customer_email"] = user["email"]
    try:
        checkout = stripe.checkout.Session.create(**parameters)
    except stripe.StripeError as issue:
        return jsonify(error=f"Não foi possível iniciar o pagamento: {issue.user_message}"), 502
    return jsonify(url=checkout.url)


@app.post("/api/billing/portal")
def billing_portal():
    user, error = require_user()
    if error:
        return error
    if not stripe.api_key or not user["stripe_customer_id"]:
        return jsonify(error="Não existe uma subscrição Stripe associada."), 400
    try:
        portal = stripe.billing_portal.Session.create(
            customer=user["stripe_customer_id"], return_url=APP_URL + "/?settings=1"
        )
    except stripe.StripeError as issue:
        return jsonify(error=f"Não foi possível abrir o portal: {issue.user_message}"), 502
    return jsonify(url=portal.url)


@app.post("/api/stripe/webhook")
def stripe_webhook():
    payload = request.get_data()
    signature = request.headers.get("Stripe-Signature", "")
    secret = os.getenv("STRIPE_WEBHOOK_SECRET")
    if not secret or not stripe.api_key:
        return jsonify(error="Webhook não configurado."), 503
    try:
        event = stripe.Webhook.construct_event(payload, signature, secret)
    except (ValueError, stripe.SignatureVerificationError):
        return jsonify(error="Assinatura inválida."), 400
    event_type = event["type"]
    item = event["data"]["object"]
    if event_type == "checkout.session.completed":
        user_id = (item.get("metadata") or {}).get("user_id") or item.get(
            "client_reference_id"
        )
        if user_id and item.get("customer"):
            set_stripe_customer(int(user_id), item["customer"])
            if item.get("subscription"):
                update_subscription(item["customer"], item["subscription"], "active")
    elif event_type.startswith("customer.subscription."):
        update_subscription(
            item.get("customer"),
            item.get("id"),
            item.get("status", "inactive"),
        )
    return jsonify(received=True)


@app.post("/api/chat")
def chat():
    user = current_user()
    if not user and not session.get("admin_authenticated"):
        return jsonify(error="É necessário iniciar sessão."), 401
    if not KEY and not BASE_URL:
        return jsonify(error="Falta configurar API_KEY no ficheiro .env"), 503
    incoming = json_body().get("messages", [])
    if not isinstance(incoming, list):
        return jsonify(error="Formato de conversa inválido."), 400
    messages = [
        {"role": message["role"], "content": str(message["content"])[:8000]}
        for message in incoming[-10:]
        if message.get("role") in ("user", "assistant") and message.get("content")
    ]
    if not messages or messages[-1]["role"] != "user":
        return jsonify(error="Mensagem vazia."), 400
    limit = None if session.get("admin_authenticated") else rate_limit_for(user)
    usage = 0
    if user:
        allowed, usage = increment_daily_usage(user["id"], limit)
        if not allowed:
            return jsonify(
                error=f"Limite de {limit} análises gratuitas por dia atingido. Atualiza para Pro."
            ), 429
    try:
        results, seen, used = [], set(), []
        for query in make_queries(messages[-1]["content"]):
            for result in web_search(query, 5, used):
                if result["url"] not in seen:
                    seen.add(result["url"])
                    results.append(result)
        results = results[:8]
        if not TAVILY:
            for result in results[:3]:
                result["text"] = page_text(result["url"]) or result["text"]
        search_context = (
            "\n\n".join(
                f"[{index + 1}] {result['title']} ({result['url']})\n{result['text']}"
                for index, result in enumerate(results)
            )
            or "(nenhum resultado de pesquisa encontrado)"
        )
        live_context = ""
        try:
            live_context = fixture_context(live_fixtures())
        except RuntimeError as issue:
            live_context = f"Dados ao vivo indisponíveis: {issue}"
        memory_context = ""
        if user and user["memory_enabled"] and (
            user["plan"] == "pro" or session.get("admin_authenticated")
        ):
            memories = retrieve_memories(user["id"], messages[-1]["content"])
            if memories:
                memory_context = (
                    "\n\nMEMÓRIA CONSENTIDA DO UTILIZADOR (usa apenas se relevante):\n- "
                    + "\n- ".join(memories)
                )
        prompt = (
            SYSTEM.format(today=date.today().isoformat())
            + "\n\nJOGOS AO VIVO CONFIRMADOS:\n"
            + live_context
            + "\n\nRESULTADOS DA PESQUISA RECENTE:\n"
            + search_context
            + memory_context
        )
        reply = llm(prompt, messages).strip()
    except (RuntimeError, KeyError, TypeError, requests.RequestException) as issue:
        if user:
            refund_daily_usage(user["id"])
        return jsonify(error=f"Erro ao obter a análise: {issue}"), 502
    if user and user["memory_enabled"] and (
        user["plan"] == "pro" or session.get("admin_authenticated")
    ):
        add_memory(
            user["id"],
            "Interesse recente: "
            + messages[-1]["content"][:500]
            + " | Preferências observadas: "
            + reply[:650],
        )
    sources = [
        {"n": index + 1, "url": result["url"], "title": result["title"]}
        for index, result in enumerate(results)
        if f"[{index + 1}]" in reply
    ] or [
        {"n": index + 1, "url": result["url"], "title": result["title"]}
        for index, result in enumerate(results)
    ]
    return jsonify(
        reply=reply,
        sources=sources,
        engine=", ".join(dict.fromkeys(used)) or "nenhuma",
        usage=usage,
    )


@app.get("/")
def index():
    return send_from_directory(BASE, "index.html")


@app.get("/admin")
def admin_index():
    return send_from_directory(BASE, "admin.html")


@app.get("/<path:path>")
def static_files(path):
    return send_from_directory(BASE, path)


init_db()

if __name__ == "__main__":
    ensure_monitor()
    app.run(port=int(os.getenv("PORT", 5000)), debug=os.getenv("FLASK_DEBUG") == "1")
