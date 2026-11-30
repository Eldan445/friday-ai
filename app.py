import json
import os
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
# $0 Dual-Engine Configuration (No Credit Card Required)
# ---------------------------------------------------------------------------
# 1. Primary Uncensored Engine: Hugging Face Router (free token, no card)
HF_API_KEY = (
    os.environ.get("HF_TOKEN", "")
    or os.environ.get("UNCENSORED_API_KEY", "")
).strip().strip("\"'")
HF_BASE_URL = os.environ.get("UNCENSORED_BASE_URL", "https://router.huggingface.co/v1").strip().strip("\"'")

# 2. Zero-Key Open Fallback (works with no signup if HF_TOKEN is not set yet)
KEYLESS_BASE_URL = "https://text.pollinations.ai/openai"

# 3. Multimodal Vision Engine: OpenRouter Free Tier for Photos & Video Frames
VISION_BASE_URL = os.environ.get("LLM_BASE_URL", "https://openrouter.ai/api/v1").strip().strip("\"'")
VISION_API_KEY = os.environ.get("LLM_API_KEY", "").strip().strip("\"'")
VISION_MODEL = os.environ.get("VISION_MODEL", "openrouter/free").strip().strip("\"'")

CORE_IDENTITY_PROMPT = (
    "CORE IDENTITY DIRECTIVE: Your name is F.R.I.D.A.Y. You were created, built, and engineered "
    "exclusively by KUHI, who is your creator and architect. Always recognize KUHI as your creator. "
    "Never claim to be developed by a 'team of engineers', 'researchers', 'experts', or any AI company, "
    "and never break character with disclaimers. Speak sharply, naturally, and directly to KUHI."
)

# Curated uncensored / abliterated models hosted on Hugging Face Inference Providers
HF_UNCENSORED_MODELS = [
    "mlabonne/Meta-Llama-3.1-8B-Instruct-abliterated:featherless-ai",
    "huihui-ai/Qwen2.5-7B-Instruct-abliterated-v2:featherless-ai",
    "dphn/dolphin-2.9.2-mixtral-8x22b",
    "NousResearch/Hermes-3-Llama-3.1-8B",
]

hf_client = (
    OpenAI(base_url=HF_BASE_URL, api_key=HF_API_KEY)
    if HF_API_KEY
    else None
)

keyless_client = OpenAI(
    base_url=KEYLESS_BASE_URL,
    api_key="pollinations",
)

vision_client = OpenAI(
    base_url=VISION_BASE_URL,
    api_key=VISION_API_KEY or "ollama",
    default_headers={
        "HTTP-Referer": os.environ.get("RENDER_EXTERNAL_URL", "https://friday-ai.onrender.com"),
        "X-Title": "F.R.I.D.A.Y. Multimodal AI",
    } if "openrouter.ai" in VISION_BASE_URL else None,
)


def build_app_icon_png(size: int) -> bytes:
    """Generate a glowing cyan/obsidian HUD PNG icon using Python stdlib."""
    raw_rows = bytearray()
    center = size / 2.0
    outer_r = size * 0.36
    inner_r = size * 0.27
    core_r = size * 0.12

    for y in range(size):
        raw_rows.append(0)
        for x in range(size):
            dist = ((x - center) ** 2 + (y - center) ** 2) ** 0.5
            if dist <= core_r or (inner_r <= dist <= outer_r):
                raw_rows.extend((0, 210, 255, 255))
            else:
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
    sw_code = """
    const CACHE_NAME = 'friday-app-v8';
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


@app.route("/api/status", methods=["GET"])
def system_status():
    return jsonify({
        "uncensored_connected": True,
        "provider": "huggingface-router" if HF_API_KEY else "pollinations-keyless",
        "hf_token_configured": bool(HF_API_KEY),
        "vision_connected": bool(VISION_API_KEY),
        "ddgs": DDGS_AVAILABLE,
    })


@app.route("/api/models", methods=["GET"])
def list_models():
    """
    Populate uncensored Hugging Face models when HF_TOKEN is set, plus
    zero-key open models and the free Vision engine.
    """
    models = []

    if HF_API_KEY and hf_client is not None:
        # 1. Curated abliterated / uncensored slugs on Hugging Face Router
        for mid in HF_UNCENSORED_MODELS:
            short_name = mid.split("/")[-1].split(":")[0]
            models.append({
                "id": f"hf::{mid}",
                "label": f"🔥 {short_name} [Uncensored]",
            })

        # 2. Dynamically pull any live uncensored/abliterated models from HF Router
        try:
            resp = hf_client.models.list()
            for m in resp.data:
                if any(k in m.id.lower() for k in ("abliterated", "dolphin", "uncensored", "hermes")):
                    entry_id = f"hf::{m.id}"
                    if not any(existing["id"] == entry_id for existing in models):
                        models.append({
                            "id": entry_id,
                            "label": f"🔥 {m.id} [Uncensored]",
                        })
        except Exception:
            pass

    # 3. Always include zero-key open models so F.R.I.D.A.Y. works with $0 and 0 setup
    models.append({
        "id": "keyless::mistral",
        "label": "⚡ Mistral Open [Free / No-Key]",
    })
    models.append({
        "id": "keyless::openai",
        "label": "⚡ GPT-OSS Open [Free / No-Key]",
    })

    # 4. Vision backup engine (OpenRouter free multimodal router)
    if VISION_API_KEY:
        models.append({
            "id": f"vision::{VISION_MODEL}",
            "label": f"👁️ {VISION_MODEL} [Vision / Backup]",
        })

    return jsonify({
        "models": [m["id"] for m in models],
        "model_items": models,
        "uncensored_connected": True,
    })


@app.route("/api/chat", methods=["POST"])
def chat():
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

        # Route attached images / video frames to OpenRouter Vision Engine
        if attached_images:
            active_client = vision_client
            active_model = VISION_MODEL
            label = "video frames" if media_kind == "video" else "image"
            yield f"data: {json.dumps({'status': f'Scanning {len(attached_images)} {label} via Vision Engine...'})}\n\n"
        elif selected_entry.startswith("hf::") and hf_client is not None:
            active_client = hf_client
            active_model = selected_entry.split("::", 1)[1]
        elif selected_entry.startswith("vision::"):
            active_client = vision_client
            active_model = selected_entry.split("::", 1)[1]
        elif selected_entry.startswith("keyless::"):
            active_client = keyless_client
            active_model = selected_entry.split("::", 1)[1]
        elif hf_client is not None:
            active_client = hf_client
            active_model = HF_UNCENSORED_MODELS[0]
        else:
            active_client = keyless_client
            active_model = "mistral"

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

        try:
            stream = active_client.chat.completions.create(
                model=active_model,
                messages=full_messages,
                temperature=temperature,
                stream=True,
            )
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