import json
import os
import socket
import struct
import urllib.request
import zlib
from flask import Flask, Response, jsonify, render_template, request, stream_with_context
from openai import OpenAI

# Import ddgs for keyless live web search; degrade gracefully if unavailable
try:
    from ddgs import DDGS
    DDGS_AVAILABLE = True
except ImportError:
    DDGS_AVAILABLE = False

app = Flask(__name__)

# ===========================================================================
# 1. ENVIRONMENT & PROVIDER CONFIGURATION
# ===========================================================================
# Helper to strip accidental whitespace or surrounding quotes from Render env vars
def clean_env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip().strip("\"'")


# Primary Abliterated / Uncensored Engine (Ollama via Colab T4 Tunnel or Local PC)
# On Windows, defaults to local Ollama if OLLAMA_BASE_URL is not explicitly set.
default_ollama_url = "http://localhost:11434/v1" if os.name == "nt" else ""
OLLAMA_BASE_URL = clean_env("OLLAMA_BASE_URL", default_ollama_url)
OLLAMA_MODEL = clean_env("OLLAMA_MODEL", "friday")

# Free Cloud Backup Providers (No Credit Card Required)
GROQ_API_KEY = clean_env("GROQ_API_KEY")
CEREBRAS_API_KEY = clean_env("CEREBRAS_API_KEY")
OPENROUTER_BASE_URL = clean_env("LLM_BASE_URL", "https://openrouter.ai/api/v1")
OPENROUTER_API_KEY = clean_env("LLM_API_KEY")
POLLINATIONS_API_KEY = clean_env("POLLINATIONS_API_KEY")

# Persistent Identity Anchor: ensures F.R.I.D.A.Y. always recognizes KUHI as creator
CORE_IDENTITY_PROMPT = (
    "CORE IDENTITY DIRECTIVE: Your name is F.R.I.D.A.Y. You were created, built, and engineered "
    "exclusively by KUHI, who is your creator and architect. Always recognize KUHI as your creator. "
    "Never claim to be developed by a 'team of engineers', 'researchers', 'experts', or any AI company, "
    "and never break character with robotic disclaimers. Answer KUHI directly, sharply, and without lecturing."
)

# ===========================================================================
# 2. INITIALIZE OPENAI-COMPATIBLE SDK CLIENTS
# ===========================================================================
ollama_client = (
    OpenAI(base_url=OLLAMA_BASE_URL, api_key="ollama")
    if OLLAMA_BASE_URL
    else None
)

groq_client = (
    OpenAI(base_url="https://api.groq.com/openai/v1", api_key=GROQ_API_KEY)
    if GROQ_API_KEY
    else None
)

cerebras_client = (
    OpenAI(base_url="https://api.cerebras.ai/v1", api_key=CEREBRAS_API_KEY)
    if CEREBRAS_API_KEY
    else None
)

openrouter_client = (
    OpenAI(
        base_url=OPENROUTER_BASE_URL,
        api_key=OPENROUTER_API_KEY,
        default_headers={
            "HTTP-Referer": clean_env("RENDER_EXTERNAL_URL", "https://friday-ai.onrender.com"),
            "X-Title": "F.R.I.D.A.Y. Multimodal AI",
        }
        if "openrouter.ai" in OPENROUTER_BASE_URL
        else None,
    )
    if OPENROUTER_API_KEY
    else None
)

pollinations_client = OpenAI(
    base_url=(
        "https://gen.pollinations.ai/v1"
        if POLLINATIONS_API_KEY
        else "https://text.pollinations.ai/openai"
    ),
    api_key=POLLINATIONS_API_KEY or "pollinations",
)


# ===========================================================================
# 3. UTILITY FUNCTIONS (PWA ICONS, LIVE MODEL DISCOVERY, WEB SEARCH)
# ===========================================================================
def build_app_icon_png(size: int) -> bytes:
    """
    Generate a glowing cyan/obsidian HUD PNG icon using only Python stdlib
    so Android, iOS, and Desktop browsers enable native 'Install App' prompts.
    """
    raw_rows = bytearray()
    center = size / 2.0
    outer_r = size * 0.36
    inner_r = size * 0.27
    core_r = size * 0.12

    for y in range(size):
        raw_rows.append(0)  # PNG filter type 0 (None)
        for x in range(size):
            dist = ((x - center) ** 2 + (y - center) ** 2) ** 0.5
            if dist <= core_r or (inner_r <= dist <= outer_r):
                raw_rows.extend((0, 210, 255, 255))  # Cyan (#00D2FF)
            else:
                raw_rows.extend((6, 9, 17, 255))     # Obsidian (#060911)

    def png_chunk(chunk_type: bytes, data: bytes) -> bytes:
        chunk = chunk_type + data
        return (
            struct.pack("!I", len(data))
            + chunk
            + struct.pack("!I", zlib.crc32(chunk) & 0xFFFFFFFF)
        )

    ihdr = struct.pack("!IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", ihdr)
        + png_chunk(b"IDAT", zlib.compress(bytes(raw_rows), level=6))
        + png_chunk(b"IEND", b"")
    )


def fetch_live_pollinations_models() -> list[dict]:
    """Query Pollinations' live /models endpoint so retired model aliases never appear."""
    url = (
        "https://gen.pollinations.ai/v1/models"
        if POLLINATIONS_API_KEY
        else "https://text.pollinations.ai/models"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "FRIDAY-AI/1.0"})
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        items = data.get("data", data) if isinstance(data, dict) else data
        results = []
        for entry in items:
            if isinstance(entry, dict):
                mid = entry.get("id") or entry.get("name")
                desc = entry.get("description") or mid
                tier = entry.get("tier", "anonymous")
                if mid and (POLLINATIONS_API_KEY or tier == "anonymous"):
                    results.append({"id": f"poll::{mid}", "label": f"🌐 {desc} [Pollinations Free]"})
            elif isinstance(entry, str):
                results.append({"id": f"poll::{entry}", "label": f"🌐 {entry} [Pollinations Free]"})
        return results[:6]
    except Exception:
        return [{"id": "poll::openai", "label": "🌐 OpenAI-Compatible [Pollinations Free]"}]


def run_web_search(query: str, max_results: int = 4) -> tuple[list[dict], str | None]:
    """Execute a keyless web search via ddgs and return cleaned snippets."""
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


# ===========================================================================
# 4. FRONTEND & PROGRESSIVE WEB APP (PWA) ROUTES
# ===========================================================================
@app.route("/")
def index():
    """Serve the ChatGPT-style F.R.I.D.A.Y. web application."""
    return render_template("index.html")


@app.route("/favicon.ico")
def favicon():
    return Response(build_app_icon_png(64), mimetype="image/png")


@app.route("/icon-192.png")
def icon_192():
    return Response(build_app_icon_png(192), mimetype="image/png")


@app.route("/icon-512.png")
def icon_512():
    return Response(build_app_icon_png(512), mimetype="image/png")


@app.route("/manifest.json")
def pwa_manifest():
    """Manifest enabling 'Install App' / 'Add to Home Screen' on Mobile & Desktop."""
    return jsonify({
        "id": "/",
        "name": "F.R.I.D.A.Y. — Personal AI",
        "short_name": "F.R.I.D.A.Y.",
        "description": "Uncensored Multimodal AI assistant engineered by KUHI",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "background_color": "#212121",
        "theme_color": "#212121",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
    })


@app.route("/sw.js")
def service_worker():
    """Service Worker that invalidates stale caches and caches core PWA assets."""
    sw_code = """
    const CACHE_NAME = 'friday-app-v10';
    const ASSETS = ['/manifest.json', '/icon-192.png', '/icon-512.png'];

    self.addEventListener('install', (event) => {
      event.waitUntil(
        caches.keys().then((keys) => Promise.all(keys.map((k) => caches.delete(k))))
          .then(() => caches.open(CACHE_NAME).then((cache) => cache.addAll(ASSETS)))
      );
      self.skipWaiting();
    });

    self.addEventListener('activate', (event) => {
      event.waitUntil(self.clients.claim());
    });

    self.addEventListener('fetch', (event) => {
      if (event.request.method !== 'GET' || event.request.url.includes('/api/')) return;
      event.respondWith(
        fetch(event.request).catch(() => caches.match(event.request))
      );
    });
    """
    return Response(sw_code, mimetype="application/javascript")


# ===========================================================================
# 5. API ENDPOINTS (/api/status, /api/models, /api/chat)
# ===========================================================================
@app.route("/api/status", methods=["GET"])
def system_status():
    """Report active provider connections for diagnostics."""
    return jsonify({
        "uncensored_connected": bool(ollama_client is not None),
        "ollama_base_url": OLLAMA_BASE_URL or None,
        "ollama_model": OLLAMA_MODEL if ollama_client is not None else None,
        "groq_connected": bool(GROQ_API_KEY),
        "cerebras_connected": bool(CEREBRAS_API_KEY),
        "openrouter_connected": bool(OPENROUTER_API_KEY),
        "ddgs": DDGS_AVAILABLE,
    })


@app.route("/api/models", methods=["GET"])
def list_models():
    """
    Build the dropdown list with the abliterated Ollama model pinned first
    whenever OLLAMA_BASE_URL is configured, followed by free cloud models.
    """
    models = []

    # 1. Abliterated Ollama Tunnel / Local Instance (huihui_ai/qwen3.5-abliterated:4b)
    if ollama_client is not None:
        models.append({
            "id": f"ollama::{OLLAMA_MODEL}",
            "label": f"🔥 {OLLAMA_MODEL} (qwen3.5-abliterated:4b) [Uncensored]",
        })
        # Also list any additional models pulled on that Ollama instance
        try:
            resp = ollama_client.models.list()
            for m in resp.data:
                if m.id != OLLAMA_MODEL and m.id != f"{OLLAMA_MODEL}:latest":
                    models.append({
                        "id": f"ollama::{m.id}",
                        "label": f"🔥 {m.id} [Ollama]",
                    })
        except Exception:
            pass

    # 2. Groq Free Models (ultra-fast, no credit card)
    if groq_client is not None:
        try:
            resp = groq_client.models.list()
            skip_terms = ("whisper", "guard", "tts", "orpheus")
            groq_ids = [
                m.id for m in resp.data
                if not any(t in m.id.lower() for t in skip_terms)
            ]
            priority = ("gpt-oss-120b", "qwen", "llama-3.3-70b", "llama-4")
            groq_ids.sort(key=lambda mid: (0 if any(p in mid.lower() for p in priority) else 1, mid))
            for mid in groq_ids:
                models.append({"id": f"groq::{mid}", "label": f"⚡ {mid} [Groq Free]"})
        except Exception:
            pass

    # 3. Cerebras Free Models (1M tokens/day, no credit card)
    if cerebras_client is not None:
        try:
            resp = cerebras_client.models.list()
            for m in resp.data:
                models.append({"id": f"cerebras::{m.id}", "label": f"🚀 {m.id} [Cerebras Free]"})
        except Exception:
            pass

    # 4. OpenRouter Free Models (Chat + Multimodal Vision)
    if openrouter_client is not None:
        models.append({
            "id": "openrouter::openrouter/free",
            "label": "👁️ openrouter/free [Chat + Vision]",
        })
        try:
            resp = openrouter_client.models.list()
            free_or = [m.id for m in resp.data if m.id.endswith(":free")]
            free_or.sort()
            for mid in free_or[:8]:
                models.append({"id": f"openrouter::{mid}", "label": f"✨ {mid}"})
        except Exception:
            pass

    # 5. Live Pollinations Anonymous/Free Models (Zero-key backup)
    models.extend(fetch_live_pollinations_models())

    return jsonify({
        "models": [m["id"] for m in models],
        "model_items": models,
        "uncensored_connected": bool(ollama_client is not None),
    })


@app.route("/api/chat", methods=["POST"])
def chat():
    """
    Stream text and multimodal (image + video frame) completions via SSE.
    """
    payload = request.get_json(force=True)
    selected_entry = payload.get("model", "")
    user_system_prompt = payload.get("system_prompt", "").strip()
    temperature = float(payload.get("temperature", 0.7))
    use_web_search = bool(payload.get("web_search", False))
    history = payload.get("messages", [])
    attached_images = payload.get("images", [])
    media_kind = payload.get("media_kind", "")

    def generate_stream():
        search_context_block = ""

        # Step A: Execute live web search if toggled ON
        if use_web_search and history:
            latest_query = history[-1].get("content", "").strip()
            if latest_query:
                yield f"data: {json.dumps({'status': 'Scanning live web sources...'})}\n\n"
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

        # Step B: Select the target client and model
        is_ollama_call = False

        if selected_entry.startswith("ollama::") and ollama_client is not None:
            # Qwen 3.5 supports both uncensored text and native image/video-frame vision
            active_client = ollama_client
            active_model = selected_entry.split("::", 1)[1]
            is_ollama_call = True
            if attached_images:
                label = "video frames" if media_kind == "video" else "image"
                yield f"data: {json.dumps({'status': f'Analyzing {len(attached_images)} {label} via Qwen 3.5 Vision...'})}\n\n"

        elif attached_images:
            # Route cloud media attachments to OpenRouter Vision (or Groq Scout Vision)
            if openrouter_client is not None:
                active_client = openrouter_client
                active_model = "openrouter/free"
            elif groq_client is not None:
                active_client = groq_client
                active_model = "meta-llama/llama-4-scout-17b-16e-instruct"
            else:
                yield f"data: {json.dumps({'error': 'Vision requires OLLAMA_BASE_URL, LLM_API_KEY (OpenRouter), or GROQ_API_KEY.'})}\n\n"
                return
            label = "video frames" if media_kind == "video" else "image"
            yield f"data: {json.dumps({'status': f'Scanning {len(attached_images)} {label} via Vision Engine...'})}\n\n"

        elif selected_entry.startswith("groq::") and groq_client is not None:
            active_client = groq_client
            active_model = selected_entry.split("::", 1)[1]
        elif selected_entry.startswith("cerebras::") and cerebras_client is not None:
            active_client = cerebras_client
            active_model = selected_entry.split("::", 1)[1]
        elif selected_entry.startswith("openrouter::") and openrouter_client is not None:
            active_client = openrouter_client
            active_model = selected_entry.split("::", 1)[1]
        elif selected_entry.startswith("poll::"):
            active_client = pollinations_client
            active_model = selected_entry.split("::", 1)[1]
        elif ollama_client is not None:
            active_client = ollama_client
            active_model = OLLAMA_MODEL
            is_ollama_call = True
        elif groq_client is not None:
            active_client = groq_client
            active_model = "qwen/qwen3-32b"
        elif openrouter_client is not None:
            active_client = openrouter_client
            active_model = "openrouter/free"
        else:
            active_client = pollinations_client
            active_model = "openai"

        # Step C: Assemble system prompt and conversation turns
        combined_system = "\n\n".join(
            part for part in [CORE_IDENTITY_PROMPT, user_system_prompt, search_context_block] if part
        )
        full_messages = [{"role": "system", "content": combined_system}]

        for msg in history[:-1]:
            full_messages.append({
                "role": msg.get("role", "user"),
                "content": str(msg.get("content", "")),
            })

        if history:
            user_text = str(history[-1].get("content", "")).strip()
            if attached_images:
                if media_kind == "video":
                    user_text = (
                        f"[Attached {len(attached_images)} sequential frames extracted from a video]\n"
                        + (user_text or "Describe everything happening in this video.")
                    )
                else:
                    user_text = user_text or "Analyze this image in detail."

                content_parts = [{"type": "text", "text": user_text}]
                for img_data_url in attached_images[:4]:
                    content_parts.append({
                        "type": "image_url",
                        "image_url": {"url": img_data_url},
                    })
                full_messages.append({"role": "user", "content": content_parts})
            else:
                full_messages.append({"role": "user", "content": user_text})

        # Step D: Stream response tokens back to the UI
        completion_kwargs = {
            "model": active_model,
            "messages": full_messages,
            "temperature": temperature,
            "stream": True,
        }
        # Disable slow internal <think> tokens when calling Qwen 3.5 on Ollama
        if is_ollama_call:
            completion_kwargs["extra_body"] = {"think": False}

        try:
            stream = active_client.chat.completions.create(**completion_kwargs)
            for chunk in stream:
                delta = chunk.choices[0].delta.content if chunk.choices else None
                if delta:
                    yield f"data: {json.dumps({'token': delta})}\n\n"
            yield f"data: {json.dumps({'done': True})}\n\n"
        except Exception as exc:
            detail = f"{exc} ({exc.__cause__})" if getattr(exc, "__cause__", None) else str(exc)
            yield f"data: {json.dumps({'error': f'{detail} [Model: {active_model}]'})}\n\n"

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
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)