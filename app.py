import json
import os
import socket
from flask import Flask, Response, jsonify, render_template, request, stream_with_context
from openai import OpenAI

# Import ddgs for keyless web search; gracefully degrade if unavailable
try:
    from ddgs import DDGS
    DDGS_AVAILABLE = True
except ImportError:
    DDGS_AVAILABLE = False

app = Flask(__name__)

# ---------------------------------------------------------------------------
# Environment Configuration (Local Ollama defaults vs. Render Cloud overrides)
# ---------------------------------------------------------------------------
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "http://localhost:11434/v1").strip()
LLM_API_KEY = os.environ.get("LLM_API_KEY", "ollama").strip()
DEFAULT_MODEL = os.environ.get("DEFAULT_MODEL", "").strip()

IS_LOCAL_OLLAMA = ("localhost" in LLM_BASE_URL) or ("127.0.0.1" in LLM_BASE_URL)
IS_OPENROUTER = "openrouter.ai" in LLM_BASE_URL

# Curated open-weight / uncensored models for OpenRouter cloud hosting
# (Prevents cluttering the UI dropdown with 300+ paid/restricted models)
CLOUD_UNCENSORED_MODELS = [
    "cognitivecomputations/dolphin-mistral-24b-venice-edition:free",
    "nousresearch/hermes-3-llama-3.1-405b:free",
    "nousresearch/hermes-3-llama-3.1-70b",
    "mistralai/mistral-small-3.1-24b-instruct:free",
    "qwen/qwen-2.5-72b-instruct",
]

# Optional identification headers recommended by OpenRouter
extra_headers = {}
if IS_OPENROUTER:
    extra_headers = {
        "HTTP-Referer": os.environ.get("RENDER_EXTERNAL_URL", "https://friday-local-ai.onrender.com"),
        "X-Title": "F.R.I.D.A.Y. AI Assistant",
    }

# Initialize the OpenAI-compatible client (works for both Ollama and OpenRouter)
llm_client = OpenAI(
    base_url=LLM_BASE_URL,
    api_key=LLM_API_KEY,
    default_headers=extra_headers or None,
)


def get_lan_ip() -> str:
    """
    Detect the local machine's Wi-Fi / Hotspot IPv4 address without sending packets.
    Returns 127.0.0.1 when running inside a cloud container.
    """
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
    """Check whether outbound internet access is available for live web search."""
    if not IS_LOCAL_OLLAMA:
        return True
    try:
        with socket.create_connection(("1.1.1.1", 53), timeout=timeout):
            return True
    except OSError:
        return False


def run_web_search(query: str, max_results: int = 4) -> tuple[list[dict], str | None]:
    """
    Query DuckDuckGo/metasearch via ddgs without requiring an API key.
    Returns (cleaned_results, error_message) and fails safely if offline or rate-limited.
    """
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
    """Return 204 No Content to avoid browser favicon 404 log noise."""
    return ("", 204)


@app.route("/manifest.json")
def pwa_manifest():
    """Progressive Web App manifest for 'Add to Home Screen' / 'Install App'."""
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
    """Service Worker that caches the UI shell so the interface loads offline."""
    sw_code = """
    const CACHE_NAME = 'friday-ui-v2';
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
    """Report backend engine health, network status, and LAN/Cloud URL."""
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
    Return installed Ollama models when running locally, or curated
    uncensored/open-weight models when connected to OpenRouter in the cloud.
    """
    try:
        if IS_OPENROUTER:
            models = list(CLOUD_UNCENSORED_MODELS)
            if DEFAULT_MODEL and DEFAULT_MODEL not in models:
                models.insert(0, DEFAULT_MODEL)
            return jsonify({"models": models})

        response = llm_client.models.list()
        model_ids = [model.id for model in response.data]
        if DEFAULT_MODEL and DEFAULT_MODEL not in model_ids:
            model_ids.insert(0, DEFAULT_MODEL)
        return jsonify({"models": model_ids})
    except Exception as exc:
        return jsonify({"error": f"LLM endpoint unreachable ({LLM_BASE_URL}): {exc}"}), 500


@app.route("/api/chat", methods=["POST"])
def chat():
    """
    Stream completions back to the browser via Server-Sent Events (SSE).
    Optionally augments the system prompt with live ddgs search snippets.
    """
    payload = request.get_json(force=True)
    fallback_model = (
        DEFAULT_MODEL
        or ("friday" if IS_LOCAL_OLLAMA else CLOUD_UNCENSORED_MODELS[0])
    )
    model_name = payload.get("model") or fallback_model
    system_prompt = payload.get("system_prompt", "").strip()
    temperature = float(payload.get("temperature", 0.7))
    use_web_search = bool(payload.get("web_search", False))
    history = payload.get("messages", [])

    def generate_stream():
        search_context_block = ""

        # Run live web search against the newest user prompt if toggled ON
        if use_web_search and history:
            latest_query = history[-1].get("content", "").strip()
            if latest_query:
                yield f"data: {json.dumps({'status': 'Scanning web sources...'})}\n\n"
                results, err = run_web_search(latest_query, max_results=4)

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
                    fallback_status = "Search unavailable — using model knowledge"
                    yield f"data: {json.dumps({'status': fallback_status})}\n\n"

        # Assemble message array with system directive at index 0
        full_messages = []
        combined_system = (system_prompt + search_context_block).strip()
        if combined_system:
            full_messages.append({"role": "system", "content": combined_system})
        full_messages.extend(history)

        # Build completion parameters; only pass Ollama-specific flags locally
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
            yield f"data: {json.dumps({'error': str(exc)})}\n\n"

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