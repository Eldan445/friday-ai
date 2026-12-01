import base64
import io
import json
import os
import re
import urllib.request
from flask import Flask, Response, jsonify, render_template, request, stream_with_context

try:
    from ddgs import DDGS
    DDGS_AVAILABLE = True
except ImportError:
    DDGS_AVAILABLE = False

try:
    from pypdf import PdfReader
    PYPDF_AVAILABLE = True
except ImportError:
    PYPDF_AVAILABLE = False

app = Flask(__name__)


def clean_env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip().strip("\"'")


# ---------------------------------------------------------------------------
# Locked-In Uncensored Engine (Native Ollama Host, stripping any /v1 suffix)
# ---------------------------------------------------------------------------
RAW_OLLAMA_URL = clean_env("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OLLAMA_HOST = re.sub(r"/v1/?$", "", RAW_OLLAMA_URL).rstrip("/")
LOCKED_MODEL = clean_env("OLLAMA_MODEL", "friday")

CORE_IDENTITY_PROMPT = (
    "CORE IDENTITY DIRECTIVE: Your name is F.R.I.D.A.Y. You were created, built, and engineered "
    "exclusively by KUHI, who is your creator and architect. Always recognize KUHI as your creator. "
    "Never claim to be developed by a 'team of engineers', 'researchers', 'experts', or any AI company, "
    "and never break character with robotic disclaimers. Keep answers sharp, direct, and concise."
)


@app.after_request
def add_cors_headers(response):
    """Allow Flutter Mobile, Desktop, and Web clients to connect directly."""
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


def extract_uploaded_files(files_payload: list[dict], max_chars_per_file: int = 12000) -> str:
    """Decode base64-encoded PDFs, code files, CSVs, and documents into prompt text."""
    extracted_blocks = []

    for item in files_payload[:4]:
        filename = str(item.get("name", "uploaded_file")).strip()
        b64_content = str(item.get("content_b64", "")).strip()
        if not b64_content:
            continue

        # Strip optional data URL prefix if present
        b64_clean = re.sub(r"^data:[^;]+;base64,", "", b64_content)

        try:
            raw_bytes = base64.b64decode(b64_clean)
        except Exception as exc:
            extracted_blocks.append(f"[FILE: {filename} â€” Failed to decode base64: {exc}]")
            continue

        text_content = ""
        if filename.lower().endswith(".pdf"):
            if not PYPDF_AVAILABLE:
                text_content = "[PDF parser (pypdf) not installed on server]"
            else:
                try:
                    reader = PdfReader(io.BytesIO(raw_bytes))
                    pages = [page.extract_text() or "" for page in reader.pages[:25]]
                    text_content = "\n".join(pages).strip()
                except Exception as exc:
                    text_content = f"[Could not extract PDF text: {exc}]"
        else:
            text_content = raw_bytes.decode("utf-8", errors="replace").strip()

        if len(text_content) > max_chars_per_file:
            text_content = (
                text_content[:max_chars_per_file]
                + f"\n... [Truncated at {max_chars_per_file} characters]"
            )

        extracted_blocks.append(
            f"[ATTACHED FILE: {filename}]\n{text_content}\n[END FILE: {filename}]"
        )

    return "\n\n".join(extracted_blocks)


def run_web_search(query: str, max_results: int = 3) -> tuple[list[dict], str | None]:
    """Run a fast DuckDuckGo search when toggled on by the user."""
    if not DDGS_AVAILABLE:
        return [], "ddgs not installed"
    try:
        with DDGS(timeout=5) as ddgs:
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


@app.route("/api/status", methods=["GET", "OPTIONS"])
def system_status():
    """Fast health check against Ollama's /api/tags endpoint."""
    if request.method == "OPTIONS":
        return ("", 204)

    reachable = False
    try:
        req = urllib.request.Request(f"{OLLAMA_HOST}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=3) as resp:
            reachable = resp.status == 200
    except Exception:
        reachable = False

    return jsonify({
        "status": "online" if reachable else "offline",
        "locked_model": LOCKED_MODEL,
        "base_model": "huihui_ai/qwen3.5-abliterated:4b",
        "uncensored": True,
        "vision": True,
        "files_supported": True,
        "endpoint": OLLAMA_HOST,
        "ddgs": DDGS_AVAILABLE,
    })


@app.route("/api/models", methods=["GET"])
def list_models():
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
    """
    Stream completions directly from Ollama's native /api/chat endpoint with
    file extraction, vision support, 'think': False, and 'keep_alive': -1.
    """
    if request.method == "OPTIONS":
        return ("", 204)

    payload = request.get_json(force=True)
    user_system_prompt = payload.get("system_prompt", "").strip()
    temperature = float(payload.get("temperature", 0.7))
    use_web_search = bool(payload.get("web_search", False))
    history = payload.get("messages", [])
    attached_images = payload.get("images", [])
    attached_files = payload.get("files", [])
    media_kind = payload.get("media_kind", "")

    def generate_stream():
        search_context_block = ""
        file_context_block = ""

        # 1. Extract text from any uploaded documents or code files
        if attached_files:
            yield f"data: {json.dumps({'status': f'Reading {len(attached_files)} attached file(s)...'})}\n\n"
            file_context_block = extract_uploaded_files(attached_files)

        # 2. Optional live web search
        if use_web_search and history:
            latest_query = str(history[-1].get("content", "")).strip()
            if latest_query:
                yield f"data: {json.dumps({'status': 'Scanning live web sources...'})}\n\n"
                results, _ = run_web_search(latest_query, max_results=3)
                if results:
                    yield f"data: {json.dumps({'sources': results})}\n\n"
                    formatted_snippets = "\n".join(
                        f"[{idx + 1}] {r['title']} ({r['href']}): {r['body']}"
                        for idx, r in enumerate(results)
                    )
                    search_context_block = (
                        "\n\n[LIVE WEB SEARCH RESULTS]\n"
                        "Ground your answer with these retrieved snippets:\n"
                        f"{formatted_snippets}\n"
                        "[END WEB SEARCH RESULTS]"
                    )

        if attached_images:
            label = "video frames" if media_kind == "video" else "image"
            yield f"data: {json.dumps({'status': f'Analyzing {len(attached_images)} {label}...'})}\n\n"

        # 3. Keep only the last 6 messages for fast prompt evaluation
        recent_history = history[-6:]

        combined_system = "\n\n".join(
            part for part in [CORE_IDENTITY_PROMPT, user_system_prompt, search_context_block] if part
        )
        ollama_messages = [{"role": "system", "content": combined_system}]

        for msg in recent_history[:-1]:
            ollama_messages.append({
                "role": msg.get("role", "user"),
                "content": str(msg.get("content", "")),
            })

        if recent_history:
            user_text = str(recent_history[-1].get("content", "")).strip()
            if not user_text:
                user_text = (
                    "Analyze the attached file(s) in detail."
                    if file_context_block
                    else "Analyze this image in detail."
                )

            if file_context_block:
                user_text = f"{file_context_block}\n\nUser Request: {user_text}"

            last_turn: dict = {
                "role": "user",
                "content": user_text,
            }
            if attached_images:
                clean_b64_images = [
                    re.sub(r"^data:image/[^;]+;base64,", "", img)
                    for img in attached_images[:4]
                ]
                last_turn["images"] = clean_b64_images
            ollama_messages.append(last_turn)

        # 4. Call Ollama native /api/chat with thinking disabled and 4096 context
        ollama_payload = {
            "model": LOCKED_MODEL,
            "messages": ollama_messages,
            "stream": True,
            "think": False,
            "keep_alive": -1,
            "options": {
                "temperature": temperature,
                "num_ctx": 8192,
                "num_predict": 2048,
            },
        }

        try:
            req = urllib.request.Request(
                f"{OLLAMA_HOST}/api/chat",
                data=json.dumps(ollama_payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=180) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8").strip()
                    if not line:
                        continue
                    chunk = json.loads(line)
                    delta = chunk.get("message", {}).get("content", "")
                    if delta:
                        yield f"data: {json.dumps({'token': delta})}\n\n"
                    if chunk.get("done"):
                        break

            yield f"data: {json.dumps({'done': True})}\n\n"

        except Exception as exc:
            detail = f"{exc} ({exc.__cause__})" if getattr(exc, "__cause__", None) else str(exc)
            yield f"data: {json.dumps({'error': f'{detail} [Ollama Host: {OLLAMA_HOST}]'})}\n\n"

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
