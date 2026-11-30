import json
import os
from flask import Flask, Response, jsonify, render_template, request, stream_with_context
from openai import OpenAI

try:
    from ddgs import DDGS
    DDGS_AVAILABLE = True
except ImportError:
    DDGS_AVAILABLE = False

app = Flask(__name__)


def clean_env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip().strip("\"'")


# ---------------------------------------------------------------------------
# Locked-In Uncensored Engine: huihui_ai/qwen3.5-abliterated:4b (alias: friday)
# ---------------------------------------------------------------------------
OLLAMA_BASE_URL = clean_env("OLLAMA_BASE_URL", "http://localhost:11434/v1")
LOCKED_MODEL = clean_env("OLLAMA_MODEL", "friday")

CORE_IDENTITY_PROMPT = (
    "CORE IDENTITY DIRECTIVE: Your name is F.R.I.D.A.Y. You were created, built, and engineered "
    "exclusively by KUHI, who is your creator and architect. Always recognize KUHI as your creator. "
    "Never claim to be developed by a 'team of engineers', 'researchers', 'experts', or any AI company, "
    "and never break character with robotic disclaimers. Answer KUHI directly, sharply, and without lecturing."
)

ollama_client = OpenAI(
    base_url=OLLAMA_BASE_URL,
    api_key="ollama",
)


@app.after_request
def add_cors_headers(response):
    """Allow Flutter Web, Android, and Desktop clients to connect cross-origin."""
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


def run_web_search(query: str, max_results: int = 4) -> tuple[list[dict], str | None]:
    if not DDGS_AVAILABLE:
        return [], "ddgs not installed"
    try:
        with DDGS(timeout=6) as ddgs:
            raw_results = list(ddgs.text(query, max_results=max_results))
        cleaned = [
            {
                "title": item.get("title", "Source"),
                "href": item.get("href", ""),
                "body": item.get("body", ""),
            }
            for item in raw_results
            if item.get("body")
        ]
        return cleaned, None
    except Exception as exc:
        return [], str(exc)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/status", methods=["GET"])
def system_status():
    """Verify live connection to the locked uncensored Ollama model."""
    reachable = False
    try:
        ollama_client.models.list()
        reachable = True
    except Exception:
        reachable = False

    return jsonify({
        "status": "online" if reachable else "offline",
        "locked_model": LOCKED_MODEL,
        "base_model": "huihui_ai/qwen3.5-abliterated:4b",
        "uncensored": True,
        "vision": True,
        "endpoint": OLLAMA_BASE_URL,
        "ddgs": DDGS_AVAILABLE,
    })


@app.route("/api/models", methods=["GET"])
def list_models():
    """Return only the locked uncensored model."""
    return jsonify({
        "models": [LOCKED_MODEL],
        "model_items": [
            {
                "id": LOCKED_MODEL,
                "label": f"{LOCKED_MODEL} (qwen3.5-abliterated:4b) [Locked Uncensored]",
            }
        ],
        "uncensored_connected": True,
    })


@app.route("/api/chat", methods=["POST", "OPTIONS"])
def chat():
    if request.method == "OPTIONS":
        return ("", 204)

    payload = request.get_json(force=True)
    user_system_prompt = payload.get("system_prompt", "").strip()
    temperature = float(payload.get("temperature", 0.7))
    use_web_search = bool(payload.get("web_search", False))
    history = payload.get("messages", [])
    attached_images = payload.get("images", [])
    media_kind = payload.get("media_kind", "")

    def generate_stream():
        search_context_block = ""

        if use_web_search and history:
            latest_query = str(history[-1].get("content", "")).strip()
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

        if attached_images:
            label = "video frames" if media_kind == "video" else "image"
            yield f"data: {json.dumps({'status': f'Analyzing {len(attached_images)} {label}...'})}\n\n"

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
            stream = ollama_client.chat.completions.create(
                model=LOCKED_MODEL,
                messages=full_messages,
                temperature=temperature,
                stream=True,
                extra_body={"think": False},
            )
            for chunk in stream:
                delta = chunk.choices[0].delta.content if chunk.choices else None
                if delta:
                    yield f"data: {json.dumps({'token': delta})}\n\n"
            yield f"data: {json.dumps({'done': True})}\n\n"
        except Exception as exc:
            detail = f"{exc} ({exc.__cause__})" if getattr(exc, "__cause__", None) else str(exc)
            yield f"data: {json.dumps({'error': f'{detail} [Endpoint: {OLLAMA_BASE_URL}]'})}\n\n"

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