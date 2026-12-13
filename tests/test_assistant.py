import io
import json
import os
import urllib.error
from email.message import Message
import unittest
from unittest.mock import patch

import assistant
from app import app, simulation
from simulation import ProducerConsumerSimulation


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self):
        return self.body


def groq_response(text):
    return FakeResponse(json.dumps({"choices": [{"message": {"content": text}}]}).encode())


def response_json(response):
    return json.loads(response.get_data(as_text=True))


class AssistantTests(unittest.TestCase):
    def setUp(self):
        self.state = ProducerConsumerSimulation().snapshot()

    def tearDown(self):
        simulation.stop()
        simulation.reset()

    def test_groq_answers_greeting_simple_technical_and_state_questions(self):
        answers = {
            "Hello": "Hello! How can I help you?",
            "What is a semaphore?": "A semaphore controls access to shared resources using wait and signal operations.",
            "What is the purpose of mutex?": "A mutex ensures only one process at a time enters the buffer's critical section.",
            "How many items are currently in the buffer?": "There are 0 items in the buffer.",
        }

        def fake_urlopen(request, timeout=0):
            payload = json.loads(request.data)
            self.assertEqual(payload["model"], "openai/gpt-oss-20b")
            self.assertNotIn("response_format", payload)
            self.assertEqual(request.get_header("Authorization"), "Bearer mock-key")
            prompt = payload["messages"][1]["content"]
            self.assertIn("Simulation snapshot:", prompt)
            self.assertIn("Answer only what the user asks", payload["messages"][0]["content"])
            user_message = prompt.split("User message: ", 1)[1]
            return groq_response(answers[user_message])

        with patch.dict(os.environ, {"GROQ_API_KEY": "mock-key", "GROQ_MODEL": "openai/gpt-oss-20b"}), \
             patch.object(assistant.urllib.request, "urlopen", fake_urlopen):
            for question, expected in answers.items():
                with self.subTest(question=question):
                    result = assistant.respond(question, self.state)
                    self.assertEqual(result["reply"], expected)
                    self.assertIsNone(result["command"])
                    self.assertFalse(result["fallback"])

    def test_questions_about_actions_do_not_execute_them(self):
        for question in ("How do I pause the simulation?", "Can you explain how to add a producer?"):
            with self.subTest(question=question):
                self.assertIsNone(assistant._parse_explicit_command(question, self.state))

    def test_explicit_commands_parse_supported_settings(self):
        cases = {
            "Please add one producer": ("producers", 3),
            "Increase number of consumers by 2": ("consumers", 4),
            "Set buffer capacity to 8": ("capacity", 8),
            "Increase capacity to 7": ("capacity", 7),
            "Set producer speed to 1.5": ("producer_speed", 1.5),
        }
        for phrase, (key, expected) in cases.items():
            with self.subTest(phrase=phrase):
                command = assistant._parse_explicit_command(phrase, self.state)
                if not isinstance(command, dict):
                    self.fail(f"Expected an explicit command for {phrase!r}")
                self.assertEqual(command["action"], "set_config")
                self.assertEqual(command["values"][key], expected)

    def test_missing_key_has_a_specific_setup_error(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": ""}):
            result = assistant.respond("What is a semaphore?", self.state)
        self.assertIn("Groq API key is not configured", result["reply"])
        self.assertIsNone(result["command"])
        self.assertTrue(result["fallback"])

    def test_groq_error_is_reported_without_affecting_simulation(self):
        simulation.stop()
        simulation.reset()
        before = simulation.snapshot()
        with patch.dict(os.environ, {"GROQ_API_KEY": "mock-key"}), \
             patch.object(assistant, "_call_groq", side_effect=ValueError("HTTP 401: invalid API key")):
            result = assistant.respond("What is a semaphore?", before)
        self.assertIn("HTTP 401: invalid API key", result["reply"])
        self.assertIn("simulation was not changed", result["reply"])
        self.assertEqual(simulation.snapshot()["status"], before["status"])

    def test_groq_403_includes_provider_code_and_message_without_key(self):
        api_key = "gsk_sensitive_secret_123456789"
        body = json.dumps({"error": {
            "message": "The model is blocked at the project level.",
            "type": "permissions_error",
            "code": "model_permission_blocked_project",
        }}).encode()

        def denied_urlopen(request, timeout=0):
            raise urllib.error.HTTPError(
                request.full_url, 403, "Forbidden", Message(), io.BytesIO(body)
            )

        with patch.dict(os.environ, {"GROQ_API_KEY": api_key, "GROQ_MODEL": "openai/gpt-oss-120b"}), \
             patch.object(assistant.urllib.request, "urlopen", denied_urlopen):
            result = assistant.respond("What is a semaphore?", self.state)

        self.assertIn("HTTP 403", result["reply"])
        self.assertIn("model_permission_blocked_project", result["reply"])
        self.assertIn("blocked at the project level", result["reply"])
        self.assertNotIn(api_key, result["reply"])
        self.assertNotIn("gsk_sensitive_secret_123456789", result["reply"])
        self.assertIn("simulation was not changed", result["reply"])

    def test_chat_route_answers_via_groq_and_executes_only_explicit_commands(self):
        simulation.stop()
        simulation.reset()
        client = app.test_client()
        with patch.dict(os.environ, {"GROQ_API_KEY": "mock-key"}), \
             patch.object(assistant, "_call_groq", return_value="A semaphore controls access to shared resources.") as groq:
            initial = response_json(client.get("/api/state"))
            answer = response_json(client.post("/api/chat", json={"message": "What is a semaphore?"}))
            self.assertEqual(answer["reply"], "A semaphore controls access to shared resources.")
            self.assertEqual(response_json(client.get("/api/state"))["status"], initial["status"])
            groq.assert_called_once()

        with patch.dict(os.environ, {"GROQ_API_KEY": ""}):
            response_json(client.post("/api/chat", json={"message": "Please add one producer"}))
        self.assertEqual(response_json(client.get("/api/state"))["config"]["producers"], initial["config"]["producers"] + 1)

        for phrase, status in (("Start simulation", "running"), ("Pause simulation", "paused"),
                               ("Resume simulation", "running"), ("Stop simulation", "stopped"),
                               ("Reset simulation", "stopped")):
            with self.subTest(phrase=phrase), patch.dict(os.environ, {"GROQ_API_KEY": ""}):
                response = client.post("/api/chat", json={"message": phrase})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response_json(client.get("/api/state"))["status"], status)


if __name__ == "__main__":
    unittest.main()
