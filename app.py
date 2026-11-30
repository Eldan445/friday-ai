import json
import os
import socket
from flask import Flask, Response, jsonify, render_template, request, stream_with_context
from openai import OpenAI

try:
    from ddgs import DDGS
    DDGS_AVAILABLE = True
except ImportError:
    DDGS_AVAILABLE = False

app = Flask(__name__)

# ---------------------------------------------------------------------------
# Environment Configuration (Local Ollama defaults vs. Render Cloud overrides)
# ---------------------------------------------------------------------------
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "http://localhost:11434/v1").strip().strip("\"'")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "ollama").strip().strip("\"'")
DEFAULT_MODEL = os.environ.get("DEFAULT_MODEL", "").strip().strip("\"'")

IS_LOCAL_OLLAMA = ("localhost" in LLM_BASE_URL) or ("127.0.0.1" in LLM_BASE_URL)
IS_OPENROUTER = "openrouter.ai" in LLM_BASE_URL

# Default cloud uncensored model (paid per-token via OpenRouter credits)
DEFAULT_CLOUD_UNCENSORED = "cognitivecomputations/dolphin-mistral-24b-venice-edition"

# Persistent identity directive anchoring KUHI as F.R.I.D.A.Y.'s creator
CORE_IDENTITY_PROMPT = (
    "CORE IDENTITY DIRECTIVE: Your name is F.R.I.D.A.Y. You were created, built, and engineered "
    "exclusively by KUHI, who is your creator and architect. Always recognize KUHI as your creator. "
    "Never claim to be developed by a 'team of engineers', 'researchers', 'experts', or any AI company, "
    "and never break character with disclaimers such as 'I am just a computer program' or "
    "'I don't have feelings'. Speak naturally, sharply, and directly as F.R.I.D.A.Y. to your creator."
)

extra_headers = {}
if IS_OPENROUTER:
    extra_headers = {
        "HTTP-Referer": os.environ.get("RENDER_EXTERNAL_URL", "https://friday-ai.onrender.com"),
        "X-Title": "F.R.I.D.A.Y. AI Assistant",
    }

llm_client = OpenAI(
    base_url=LLM_BASE_URL,
    api_key=LLM_API_KEY,
    default_headers=extra_headers or None,
)


def get_lan_ip() -> str:
    """Detect local Wi-Fi / Hotspot IPv4 address without sending packets."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
    except Exception:
        ip = "127.0.0.1"
    finally:
        sock.close()
    return ip


def check_internet(timeout: float = 1.2) -> bool:
    """Check whether outbound internet access is available."""
    if not IS_LOCAL_OLLAMA:
        return True
    try:
        with socket.create_connection(("1.1.1.1", 53), timeout=timeout):
            return True
    except OSError:
        return False


def run_web_search(query: str, max_results: int = 4) -> tuple[list[dict], str | None]:
    """Query DuckDuckGo/metasearch via ddgs without requiring an API key."""
    if not DDGS_AVAILABLE:
        return [], "ddgs package not installed"

    try:
        with DDGS(timeout=6) as ddgs:
            raw_results = list(ddgs.text(query, max_results=max_results))
        cleaned = [
            {
                "title": item.get("title", "Untitled Source"),
                "href": item.get("href", ""),
                "body": item.get("body", ""),
            }
            for item in raw_results
            if item.get("body")
        ]
        return cleaned, None
    except Exception as exc:
        return [], f"Search unavailable ({exc})"


@app.route("/")
def index():
    """Serve the responsive F.R.I.D.A.Y. chat interface."""
    return render_template("index.html")


@app.route("/favicon.ico")
def favicon():
    return ("", 204)


@app.route("/manifest.json")
def pwa_manifest():
    return jsonify({
        "name": "F.R.I.D.A.Y. AI",
        "short_name": "FRIDAY",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#080c14",
        "theme_color": "#00d2ff",
        "icons": [
            {
                "src": "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Crect width='100' height='100' rx='22' fill='%23080c14'/%3E%3Ccircle cx='50' cy='50' r='32' fill='none' stroke='%2300d2ff' stroke-width='6'/%3E%3Ccircle cx='50' cy='50' r='12' fill='%2300d2ff'/%3E%3C/svg%3E",
                "sizes": "192x192",
                "type": "image/svg+xml",
            }
        ],
    })


@app.route("/sw.js")
def service_worker():
    sw_code = """
    const CACHE_NAME = 'friday-ui-v4';
    const ASSETS = ['/', '/manifest.json'];

    self.addEventListener('install', (event) => {
      event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(ASSETS)));
      self.skipWaiting();
    });

    self.addEventListener('fetch', (event) => {
      if (event.request.method !== 'GET' || event.request.url.includes('/api/')) return;
      event.respondWith(
        fetch(event.request).catch(() => caches.match(event.request))
      );
    });
    """
    return Response(sw_code, mimetype="application/javascript")


@app.route("/api/status", methods=["GET"])
def system_status():
    online = check_internet()
    backend_ok = False
    try:
        llm_client.models.list()
        backend_ok = True
    except Exception:
        backend_ok = False

    public_or_lan_url = (
        os.environ.get("RENDER_EXTERNAL_URL")
        or f"http://{get_lan_ip()}:5000"
    )

    return jsonify({
        "ollama": backend_ok,
        "internet": online,
        "ddgs": DDGS_AVAILABLE,
        "mode": "local" if IS_LOCAL_OLLAMA else "cloud",
        "lan_url": public_or_lan_url,
    })


@app.route("/api/models", methods=["GET"])
def list_models():
    """
    Surface genuine uncensored and abliterated models first on OpenRouter,
    or list local Ollama models when running offline.
    """
    try:
        response = llm_client.models.list()
        all_ids = [model.id for model in response.data]

        if IS_OPENROUTER:
            uncensored_tags = (
                "abliterated",
                "uncensored",
                "dolphin",
                "venice",
                "hermes",
                "cydonia",
                "valkyrie",
                "skyfall",
                "rocinante",
                "unslopnemo",
                "euryale",
                "lumimaid",
                "mythomax",
            )
            # 1. Active uncensored / low-refusal models (paid per-token via OpenRouter credits)
            uncensored_models = [
                mid for mid in all_ids
                if any(tag in mid.lower() for tag in uncensored_tags)
                and not mid.endswith(":free")
            ]
            uncensored_models.sort()

            # Pin Dolphin Mistral 24B Venice Edition at the very top if available
            if DEFAULT_CLOUD_UNCENSORED in uncensored_models:
                uncensored_models.remove(DEFAULT_CLOUD_UNCENSORED)
                uncensored_models.insert(0, DEFAULT_CLOUD_UNCENSORED)

            # 2. Active :free models listed below uncensored options as zero-cost backups
            free_models = [
                mid for mid in all_ids
                if mid.endswith(":free")
            ]
            free_models.sort()

            combined = uncensored_models + free_models
            if DEFAULT_MODEL and DEFAULT_MODEL not in combined:
                combined.insert(0, DEFAULT_MODEL)

            return jsonify({"models": combined})

        if DEFAULT_MODEL and DEFAULT_MODEL not in all_ids:
            all_ids.insert(0, DEFAULT_MODEL)
        return jsonify({"models": all_ids})

    except Exception as exc:
        return jsonify({"error": f"LLM endpoint unreachable ({LLM_BASE_URL}): {exc}"}), 500


@app.route("/api/chat", methods=["POST"])
def chat():
    """Stream completions via SSE with persistent creator identity and optional web search."""
    payload = request.get_json(force=True)
    fallback_model = (
        DEFAULT_MODEL
        or ("friday" if IS_LOCAL_OLLAMA else DEFAULT_CLOUD_UNCENSORED)
    )
    model_name = payload.get("model") or fallback_model
    user_system_prompt = payload.get("system_prompt", "").strip()
    temperature = float(payload.get("temperature", 0.7))
    use_web_search = bool(payload.get("web_search", False))
    history = payload.get("messages", [])

    def generate_stream():
        search_context_block = ""

        if use_web_search and history:
            latest_query = history[-1].get("content", "").strip()
            if latest_query:
                yield f"data: {json.dumps({'status': 'Scanning web sources...'})}\n\n"
                results, _ = run_web_search(latest_query, max_results=4)

                if results:
                    yield f"data: {json.dumps({'sources': results})}\n\n"
                    formatted_snippets = "\n".join(
                        f"[{idx + 1}] {r['title']} ({r['href']}): {r['body']}"
                        for idx, r in enumerate(results)
                    )
                    search_context_block = (
                        "\n\n[LIVE WEB SEARCH RESULTS]\n"
                        "Ground your answer with these retrieved web snippets:\n"
                        f"{formatted_snippets}\n"
                        "[END WEB SEARCH RESULTS]"
                    )
                else:
                    yield f"data: {json.dumps({'status': 'Search unavailable — using model knowledge'})}\n\n"

        # Combine core creator identity, custom persona rules, and live search snippets
        combined_system = "\n\n".join(
            part for part in [CORE_IDENTITY_PROMPT, user_system_prompt, search_context_block] if part
        )

        full_messages = [{"role": "system", "content": combined_system}]
        full_messages.extend(history)

        completion_kwargs = {
            "model": model_name,
            "messages": full_messages,
            "temperature": temperature,
            "stream": True,
        }
        if IS_LOCAL_OLLAMA:
            completion_kwargs["extra_body"] = {"think": False}

        try:
            stream = llm_client.chat.completions.create(**completion_kwargs)

            for chunk in stream:
                delta = chunk.choices[0].delta.content if chunk.choices else None
                if delta:
                    yield f"data: {json.dumps({'token': delta})}\n\n"

            yield f"data: {json.dumps({'done': True})}\n\n"

        except Exception as exc:
            detail = f"{exc} ({exc.__cause__})" if getattr(exc, "__cause__", None) else str(exc)
            yield f"data: {json.dumps({'error': f'{detail} [Endpoint: {LLM_BASE_URL}]'})}\n\n"

    return Response(
        stream_with_context(generate_stream()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    lan_ip = get_lan_ip()

    print("\n====================================================")
    print("  F.R.I.D.A.Y. AI Interface Online")
    print(f"  Mode        : {'LOCAL OLLAMA' if IS_LOCAL_OLLAMA else 'CLOUD API'}")
    print(f"  Desktop URL : http://127.0.0.1:{port}")
    print(f"  Phone / LAN : http://{lan_ip}:{port}")
    print("====================================================\n")

    app.run(host="0.0.0.0", port=port, debug=IS_LOCAL_OLLAMA, threaded=True)