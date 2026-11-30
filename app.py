import json
import os
import socket
import struct
import zlib
from flask import Flask, Response, jsonify, render_template, request, stream_with_context
from openai import OpenAI

try:
    from ddgs import DDGS
    DDGS_AVAILABLE = True
except ImportError:
    DDGS_AVAILABLE = False

app = Flask(__name__)

# ---------------------------------------------------------------------------
# Environment Configuration (Cloud OpenRouter Free Tier vs. Local Ollama)
# ---------------------------------------------------------------------------
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://openrouter.ai/api/v1").strip().strip("\"'")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "ollama").strip().strip("\"'")
DEFAULT_MODEL = os.environ.get("DEFAULT_MODEL", "openrouter/free").strip().strip("\"'")

IS_LOCAL_OLLAMA = (
    ("localhost" in LLM_BASE_URL)
    or ("127.0.0.1" in LLM_BASE_URL)
    or ("trycloudflare.com" in LLM_BASE_URL)
)
IS_OPENROUTER = "openrouter.ai" in LLM_BASE_URL

# Persistent creator identity anchor
CORE_IDENTITY_PROMPT = (
    "CORE IDENTITY DIRECTIVE: Your name is F.R.I.D.A.Y. You were created, built, and engineered "
    "exclusively by KUHI, who is your creator and architect. Always recognize KUHI as your creator. "
    "Never claim to be developed by a 'team of engineers', 'researchers', 'experts', or any AI company, "
    "and never break character with robotic disclaimers. When images or sequential video frames are "
    "attached, analyze visual details, text, actions, and temporal progression directly and thoroughly."
)

extra_headers = {}
if IS_OPENROUTER:
    extra_headers = {
        "HTTP-Referer": os.environ.get("RENDER_EXTERNAL_URL", "https://friday-ai.onrender.com"),
        "X-Title": "F.R.I.D.A.Y. Multimodal AI",
    }

llm_client = OpenAI(
    base_url=LLM_BASE_URL,
    api_key=LLM_API_KEY,
    default_headers=extra_headers or None,
)


def build_app_icon_png(size: int) -> bytes:
    """
    Generate a crisp glowing cyan/obsidian HUD PNG icon using only Python stdlib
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
                # Glowing Cyan (#00D2FF)
                raw_rows.extend((0, 210, 255, 255))
            else:
                # Deep Obsidian (#060911)
                raw_rows.extend((6, 9, 17, 255))

    def png_chunk(chunk_type: bytes, data: bytes) -> bytes:
        chunk = chunk_type + data
        return struct.pack("!I", len(data)) + chunk + struct.pack("!I", zlib.crc32(chunk) & 0xFFFFFFFF)

    ihdr = struct.pack("!IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", ihdr)
        + png_chunk(b"IDAT", zlib.compress(bytes(raw_rows), level=6))
        + png_chunk(b"IEND", b"")
    )


def get_lan_ip() -> str:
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
    if not IS_LOCAL_OLLAMA:
        return True
    try:
        with socket.create_connection(("1.1.1.1", 53), timeout=timeout):
            return True
    except OSError:
        return False


def run_web_search(query: str, max_results: int = 4) -> tuple[list[dict], str | None]:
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
    """Full PWA manifest enabling standalone Mobile & Desktop App installation."""
    return jsonify({
        "id": "/",
        "name": "F.R.I.D.A.Y. — Personal AI",
        "short_name": "F.R.I.D.A.Y.",
        "description": "Multimodal AI assistant engineered by KUHI",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "background_color": "#060911",
        "theme_color": "#060911",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
    })


@app.route("/sw.js")
def service_worker():
    sw_code = """
    const CACHE_NAME = 'friday-app-v5';
    const ASSETS = ['/', '/manifest.json', '/icon-192.png', '/icon-512.png'];

    self.addEventListener('install', (event) => {
      event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(ASSETS)));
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
    Return free multimodal & chat models on OpenRouter, pinning openrouter/free
    (which auto-routes vision/image requests to active free vision models) first.
    """
    try:
        response = llm_client.models.list()
        all_ids = [model.id for model in response.data]

        if IS_OPENROUTER:
            free_models = [
                mid for mid in all_ids
                if mid.endswith(":free") or mid == "openrouter/free"
            ]
            # Prioritize multimodal vision models (VL / Gemma 4 / Omni) at the top
            vision_keywords = ("vl", "gemma-4", "omni", "vision", "pixtral", "qwen")
            free_models.sort(
                key=lambda mid: (
                    0 if any(k in mid.lower() for k in vision_keywords) else 1,
                    mid,
                )
            )
            if "openrouter/free" in free_models:
                free_models.remove("openrouter/free")
            free_models.insert(0, "openrouter/free")

            if DEFAULT_MODEL and DEFAULT_MODEL not in free_models:
                free_models.insert(0, DEFAULT_MODEL)

            return jsonify({"models": free_models})

        if DEFAULT_MODEL and DEFAULT_MODEL not in all_ids:
            all_ids.insert(0, DEFAULT_MODEL)
        return jsonify({"models": all_ids})

    except Exception as exc:
        return jsonify({"error": f"LLM endpoint unreachable ({LLM_BASE_URL}): {exc}"}), 500


@app.route("/api/chat", methods=["POST"])
def chat():
    """
    Stream text and multimodal (image + video frame) completions via SSE.
    """
    payload = request.get_json(force=True)
    fallback_model = DEFAULT_MODEL or ("friday" if IS_LOCAL_OLLAMA else "openrouter/free")
    model_name = payload.get("model") or fallback_model
    user_system_prompt = payload.get("system_prompt", "").strip()
    temperature = float(payload.get("temperature", 0.7))
    use_web_search = bool(payload.get("web_search", False))
    history = payload.get("messages", [])
    attached_images = payload.get("images", [])  # List of data:image/jpeg;base64,... URLs
    media_kind = payload.get("media_kind", "")   # "image" or "video"

    def generate_stream():
        nonlocal model_name
        search_context_block = ""

        # Optional live web search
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
                else:
                    yield f"data: {json.dumps({'status': 'Web search unavailable — using neural memory'})}\n\n"

        # If visual media is attached on OpenRouter, route via openrouter/free if the chosen
        # model is text-only so OpenRouter automatically picks an active free Vision model.
        if attached_images and IS_OPENROUTER:
            vision_capable_hints = ("free", "vl", "gemma-4", "omni", "vision", "gpt", "claude", "gemini")
            if not any(h in model_name.lower() for h in vision_capable_hints):
                model_name = "openrouter/free"
            label = "video frames" if media_kind == "video" else "image"
            yield f"data: {json.dumps({'status': f'Analyzing {len(attached_images)} {label} via Vision Engine...'})}\n\n"

        combined_system = "\n\n".join(
            part for part in [CORE_IDENTITY_PROMPT, user_system_prompt, search_context_block] if part
        )

        full_messages = [{"role": "system", "content": combined_system}]

        # Append prior turns as plain text to stay well within free-tier token windows
        for msg in history[:-1]:
            full_messages.append({
                "role": msg.get("role", "user"),
                "content": str(msg.get("content", "")),
            })

        # Format the latest user turn (multimodal array if images/video frames exist)
        if history:
            latest_msg = history[-1]
            user_text = str(latest_msg.get("content", "")).strip()
            if attached_images:
                if media_kind == "video":
                    user_text = (
                        f"[Attached {len(attached_images)} sequential frames extracted from a user video]\n"
                        + (user_text or "Describe what happens across these video frames in detail.")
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
            yield f"data: {json.dumps({'error': f'{detail}'})}\n\n"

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
    app.run(host="0.0.0.0", port=port, debug=IS_LOCAL_OLLAMA, threaded=True)