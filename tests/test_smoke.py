import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from werkzeug.security import generate_password_hash


temporary = tempfile.TemporaryDirectory()
os.environ["DATABASE_PATH"] = str(Path(temporary.name) / "test.db")
os.environ["FLASK_SECRET_KEY"] = "test-secret"

from server import app  # noqa: E402


class ApplicationSmokeTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.email = f"user-{os.urandom(4).hex()}@example.com"
        self.password = "password-123"

    def test_public_session_and_static_index(self):
        response = self.client.get("/api/session")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.get_json()["user"])
        with self.client.get("/") as page:
            self.assertIn(b"FuteVision", page.data)

    def test_register_login_logout_flow(self):
        registered = self.client.post(
            "/api/auth/register",
            json={"email": self.email, "password": self.password, "name": "Teste"},
        )
        self.assertEqual(registered.status_code, 201)
        self.assertEqual(registered.get_json()["user"]["plan"], "free")

        self.assertEqual(
            self.client.post(
                "/api/auth/register",
                json={"email": self.email, "password": self.password},
            ).status_code,
            409,
        )
        self.client.post("/api/auth/logout")
        self.assertEqual(
            self.client.post(
                "/api/auth/login",
                json={"email": self.email, "password": "incorrect-password"},
            ).status_code,
            401,
        )
        logged_in = self.client.post(
            "/api/auth/login",
            json={"email": self.email, "password": self.password},
        )
        self.assertEqual(logged_in.status_code, 200)
        self.assertEqual(self.client.get("/api/session").get_json()["user"]["email"], self.email)

    def test_admin_requires_password_and_has_unlimited_session(self):
        with patch("server.ADMIN_PASSWORD_HASH", generate_password_hash("admin-password-123")):
            self.assertEqual(
                self.client.post(
                    "/api/admin/login", json={"password": "wrong-password"}
                ).status_code,
                401,
            )
            login = self.client.post(
                "/api/admin/login", json={"password": "admin-password-123"}
            )
            self.assertEqual(login.status_code, 200)
            self.assertTrue(self.client.get("/api/admin/session").get_json()["admin"])
            self.assertTrue(self.client.get("/api/session").get_json()["admin"])
            public_session = self.client.get("/api/session").get_json()
            self.assertEqual(public_session["user"]["plan"], "pro")
            self.assertEqual(public_session["user"]["subscription_status"], "admin")
            self.assertEqual(public_session["usage"], 0)
            subscription = {
                "endpoint": "https://push.example/admin",
                "keys": {"p256dh": "test-p256dh", "auth": "test-auth"},
            }
            self.assertEqual(
                self.client.post("/api/push/subscription", json=subscription).status_code,
                200,
            )
            self.assertEqual(
                self.client.post("/api/memory", json={"enabled": True}).status_code,
                200,
            )
            self.client.post("/api/auth/logout")
            self.assertFalse(self.client.get("/api/admin/session").get_json()["admin"])

    def test_memory_is_restricted_to_pro(self):
        self.client.post(
            "/api/auth/register",
            json={"email": self.email, "password": self.password},
        )
        response = self.client.post("/api/memory", json={"enabled": True})
        self.assertEqual(response.status_code, 403)

    def test_chat_requires_session(self):
        response = self.client.post(
            "/api/chat", json={"messages": [{"role": "user", "content": "Jogos agora"}]}
        )
        self.assertEqual(response.status_code, 401)

    def test_push_assets_and_subscription_validation(self):
        key = self.client.get("/api/push/key")
        self.assertEqual(key.status_code, 200)
        self.assertTrue(key.get_json()["public_key"].startswith("B"))
        with self.client.get("/service-worker.js") as worker:
            self.assertIn(b'addEventListener("push"', worker.data)
        with self.client.get("/manifest.webmanifest") as manifest:
            self.assertIn("display", manifest.get_json())

        self.client.post(
            "/api/auth/register",
            json={"email": self.email, "password": self.password},
        )
        invalid = self.client.post("/api/push/subscription", json={"endpoint": "x"})
        self.assertEqual(invalid.status_code, 400)

    def test_game_analysis_uses_implied_probabilities_and_requests_informative_ranking(self):
        self.client.post(
            "/api/auth/register",
            json={"email": self.email, "password": self.password},
        )
        fixture = {
            "summary": "Liga | Casa 1-0 Fora | minuto 31",
            "fixture": {"id": 42},
        }
        odds = [
            {"bookmaker": "Operador A", "home": 2.0, "draw": 3.5, "away": 4.0},
            {"bookmaker": "Operador B", "home": 2.1, "draw": 3.4, "away": 3.8},
        ]
        llm_prompts = []
        def capture_llm(system, messages):
            llm_prompts.append((system, messages))
            return (
                "- **Leitura principal:** Vitória da Casa\n"
                "- **Alternativa:** Ambas marcam\n"
                "- **Riscos e dados em falta:** Lesões por confirmar"
            )
        with (
            patch("server.fixture_analysis_context", return_value=fixture),
            patch("server.fixture_odds", return_value=odds),
            patch("server.llm", side_effect=capture_llm),
        ):
            response = self.client.get("/api/analysis/42")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertAlmostEqual(sum(payload["implied_probabilities"].values()), 100, delta=.2)
        self.assertIn("não representam garantia", payload["disclaimer"])
        self.assertIn("Vitória da Casa", payload["primary_reading"])
        self.assertIn("Riscos e dados em falta", payload["detailed_reply"])
        prompt = llm_prompts[0][1][0]["content"]
        self.assertIn("Leitura principal", prompt)
        self.assertIn("Riscos e dados em falta", prompt)
        self.assertIn("não garantas", prompt.lower())

    def test_monitor_detects_only_factual_events(self):
        from server import factual_event_messages

        previous = {
            1: {
                "id": 1,
                "home_goals": 0,
                "away_goals": 0,
                "latest_event_id": "10:Card:Yellow:Jogador",
            }
        }
        current = [
            {
                "id": 1,
                "home": "Casa",
                "away": "Fora",
                "home_goals": 1,
                "away_goals": 0,
                "minute": 22,
                "latest_event_id": "22:Goal:Normal:Jogador",
                "latest_event_type": "Goal",
                "latest_event": "Normal Goal",
                "latest_event_player": "Jogador",
            }
        ]
        events = factual_event_messages(previous, current)
        self.assertEqual(len(events), 1)
        self.assertNotIn("aposta", events[0][1].lower())
        self.assertIn("Golo confirmado", events[0][1])


if __name__ == "__main__":
    unittest.main()
