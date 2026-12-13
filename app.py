"""Flask API and single-page application entry point."""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, send_file

from assistant import respond
from simulation import ProducerConsumerSimulation

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
simulation = ProducerConsumerSimulation()
command_lock = threading.Lock()


def _execute_command(command: Any) -> str | None:
    if command is None:
        return None
    if not isinstance(command, dict):
        raise ValueError("That command could not be validated.")
    action = command.get("action")
    if action == "start":
        simulation.start()
    elif action == "pause":
        simulation.pause()
    elif action == "stop":
        simulation.stop()
    elif action == "step":
        simulation.step_forward()
    elif action == "reset":
        simulation.reset()
    elif action == "set_config":
        values = command.get("values", command.get("parameters", {}))
        if not isinstance(values, dict) or not values:
            raise ValueError("No configuration values were supplied.")
        simulation.configure(values)
    else:
        raise ValueError("Unsupported assistant command.")
    return action


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/favicon.svg")
def favicon():
    svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="16" fill="#101a2b"/><circle cx="8" cy="32" r="5" fill="none" stroke="#62d6bd" stroke-width="2"/><path d="M6 32h4m-2-2v4" stroke="#e7b968" stroke-width="2" stroke-linecap="round"/><path d="M14 32h6m0 0-2-2m2 2-2 2m24 0h7m0 0-2-2m2 2-2 2" stroke="#62d6bd" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/><rect x="21" y="23" width="18" height="18" rx="3" fill="none" stroke="#62d6bd" stroke-width="2"/><path d="M25 28h10m-10 7h10" stroke="#e7b968" stroke-width="2" stroke-linecap="round"/><circle cx="56" cy="32" r="5" fill="none" stroke="#62d6bd" stroke-width="2"/><path d="M54 32h4" stroke="#e7b968" stroke-width="2" stroke-linecap="round"/></svg>'''
    return app.response_class(svg, mimetype="image/svg+xml")


@app.get("/api/state")
def get_state():
    return jsonify(simulation.snapshot())


@app.get("/manus-routes.json")
def routes_manifest():
    return jsonify({"routes": [{"path": "/", "title": "Producer–Consumer Simulation"}]})


@app.post("/api/configure")
def configure():
    data = request.get_json(silent=True) or {}
    with command_lock:
        try:
            simulation.configure(data)
            return jsonify({"ok": True, "state": simulation.snapshot()})
        except (ValueError, RuntimeError) as exc:
            return jsonify({"ok": False, "error": str(exc), "state": simulation.snapshot()}), 400


@app.post("/api/control/<action>")
def control(action: str):
    actions = {"start": simulation.start, "pause": simulation.pause,
               "stop": simulation.stop, "step": simulation.step_forward,
               "reset": simulation.reset}
    if action not in actions:
        return jsonify({"ok": False, "error": "Unknown control."}), 404
    with command_lock:
        try:
            actions[action]()
            return jsonify({"ok": True, "state": simulation.snapshot()})
        except (ValueError, RuntimeError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/api/chat")
def chat():
    data = request.get_json(silent=True) or {}
    message = data.get("message", "")
    if not isinstance(message, str) or not message.strip():
        return jsonify({"ok": False, "error": "Write a message first."}), 400
    if len(message) > 1000:
        return jsonify({"ok": False, "error": "Keep messages under 1,000 characters."}), 400
    with command_lock:
        result = respond(message.strip(), simulation.snapshot())
        action_text = None
        try:
            action_text = _execute_command(result.get("command"))
            if action_text:
                result["state"] = simulation.snapshot()
        except ValueError as exc:
            result["reply"] = f"I couldn't apply that change: {exc}"
            result["command"] = None
        result.pop("command", None)
    result["ok"] = True
    return jsonify(result)


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "3000"))
    app.run(host="0.0.0.0", port=port, threaded=True, debug=False)
