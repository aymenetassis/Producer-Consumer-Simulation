# Producer–Consumer Simulation

**Interactive Concurrency Visualizer** · Operating System II · University of Yahia Fares of Médéa · 2026–2027  
**Students:** TASSIS AYMENE and HAISSAM IBRAHIM · **Assistant Name:** AI Assistant

A small Flask application demonstrating bounded-buffer synchronization with multiple producer and consumer threads. The browser displays the state returned by the Python backend; animations never stand in for synchronization.

## Run in GitHub Codespaces

1. Open this repository in a GitHub Codespace.
2. In the terminal, install the dependencies and start Flask:

   ```bash
   python -m pip install -r requirements.txt
   python app.py
   ```

3. Open forwarded port **3000** in the Codespaces Ports tab. Flask binds to `0.0.0.0`; it also accepts a `PORT` environment variable.

The `.env` file is intentionally a placeholder. For the optional AI service, set `GROQ_API_KEY` in your Codespace environment/secrets (or locally in `.env`) and restart the app. Never put an API key in `static/` or `templates/`. The simulation and local command explanations keep working when Groq is not configured or unreachable.

## Controls

- **Start** runs the producer and consumer worker threads.
- **Pause** freezes new operations without discarding the buffer; **Start** resumes it.
- **Stop** stops worker activity while keeping buffered items and configuration.
- **Step** allows one synchronized producer/consumer operation.
- **Reset** clears the buffer and counters.
- Change producer/consumer counts (1–8), capacity (1–12), or speed (0.3–8 seconds) in the compact controls. Configuration is applied on change and the simulation pauses; buffered items are retained. A capacity below current occupancy is rejected.

## Synchronization

Each producer acquires `empty`, then the binary `mutex`, inserts into the shared FIFO, releases `mutex`, and signals `full`. Each consumer acquires `full`, then `mutex`, removes from the FIFO, releases `mutex`, and signals `empty`. Resource waits are cancellable, and configuration changes stop and join old workers before rebuilding semaphore counts from the retained buffer.

The code is intentionally split into a Flask/API entry point (`app.py`), the concurrent simulation (`simulation.py`), an optional Groq/local-fallback assistant (`assistant.py`), and static/template files.

## AI Assistant

The backend calls Groq's OpenAI-compatible chat endpoint using `openai/gpt-oss-120b`. Its response is treated as untrusted: only a small allowlist of control actions and configuration keys is accepted, with range checks enforced by the simulation. Common commands and explanations work locally if the API is unavailable. The API key is read only from the backend environment.

## Main project files

The project contains eight main files: `app.py`, `simulation.py`, `assistant.py`, `templates/index.html`, `static/style.css`, `static/app.js`, `requirements.txt`, and this `README.md`, plus the required `.env` placeholder. The simple inline SVG mark and `/favicon.svg` route provide the logo and favicon without extra asset files.
