import json
import logging
import mimetypes
import re
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from langchain_core.messages import HumanMessage

import agent11


BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR / "frontend"
TILES_DIR = (BASE_DIR / "pixelrag_tiles").resolve()
MAX_REQUEST_BYTES = 16_384
MAX_SCREENSHOTS = 5

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def _web_search_sources(messages: list) -> list[dict[str, str]]:
    sources = []
    for message in messages:
        if getattr(message, "type", "") != "tool" or getattr(message, "name", "") != "web_search":
            continue

        for block in str(message.content).split("\n\n---\n\n"):
            lines = block.splitlines()
            title = lines[0].removeprefix("[") if lines else "Web result"
            title = re.sub(r"^\d+\]\s*", "", title).strip() or "Web result"
            url = next((line[5:].strip() for line in lines if line.startswith("URL: ")), "")
            snippet = next((line[9:].strip() for line in lines if line.startswith("Snippet: ")), "")
            if url.startswith(("http://", "https://")):
                sources.append({"title": title, "url": url, "snippet": snippet})

    return sources


def _tool_calls_by_id(messages: list) -> dict:
    calls = {}
    for message in messages:
        for call in getattr(message, "tool_calls", []):
            calls[call.get("id")] = call
    return calls


def _saved_tile_paths(content: str) -> list[Path]:
    if "SAVED_TILES:" not in content:
        return []

    paths = []
    for raw_path in content.split("SAVED_TILES:", 1)[1].split("|"):
        path = Path(raw_path.strip()).resolve()
        try:
            path.relative_to(TILES_DIR)
        except ValueError:
            logger.warning("Ignoring a screenshot path outside the PixelRAG tile directory")
            continue
        if path.is_file():
            paths.append(path)
    return paths


def _image_url(path: Path) -> str:
    return "/api/image?path=" + quote(path.relative_to(TILES_DIR).as_posix(), safe="/")


def _collect_screenshots(messages: list) -> tuple[dict[str, str], list[dict[str, str]]]:
    calls = _tool_calls_by_id(messages)
    by_source: dict[str, str] = {}
    extra_images = []

    for message in messages:
        if getattr(message, "type", "") != "tool":
            continue

        call = calls.get(getattr(message, "tool_call_id", ""), {})
        call_name = call.get("name", "")
        source_url = call.get("args", {}).get("url", "")
        for path in _saved_tile_paths(str(message.content)):
            image = _image_url(path)
            if call_name == "visual_browse" and source_url:
                by_source.setdefault(source_url, image)
            else:
                extra_images.append({"title": "PixelRAG visual result", "imageUrl": image})

    return by_source, extra_images


def _answer_text(messages: list) -> str:
    for message in reversed(messages):
        if getattr(message, "type", "") == "ai":
            content = message.content
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                return "\n".join(
                    block.get("text", "")
                    for block in content
                    if isinstance(block, dict) and block.get("type") == "text"
                )
    return ""


def _search(query: str) -> dict:
    result = agent11.app.invoke({"messages": [HumanMessage(content=query)]})
    messages = result["messages"]
    sources = _web_search_sources(messages)
    screenshots, extra_images = _collect_screenshots(messages)

    for source in sources:
        if source["url"] in screenshots:
            source["imageUrl"] = screenshots[source["url"]]
            continue
        if len(screenshots) >= MAX_SCREENSHOTS:
            break
        tile_result = agent11.visual_browse.invoke({"url": source["url"], "max_tiles": 1})
        paths = _saved_tile_paths(str(tile_result))
        if paths:
            screenshots[source["url"]] = _image_url(paths[0])
            source["imageUrl"] = screenshots[source["url"]]

    sources.extend(
        {"title": image["title"], "url": "", "snippet": "", "imageUrl": image["imageUrl"]}
        for image in extra_images
    )
    return {"answer": _answer_text(messages), "sources": sources}


class ResearchHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(FRONTEND_DIR), **kwargs)

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        request = urlsplit(self.path)
        if request.path == "/api/health":
            self._send_json(200, {"ok": True})
            return
        if request.path == "/api/image":
            self._serve_image(parse_qs(request.query).get("path", [""])[0])
            return
        if request.path.startswith("/api/"):
            self._send_json(404, {"error": "API route not found."})
            return
        super().do_GET()

    def _serve_image(self, relative_path: str) -> None:
        if not relative_path:
            self._send_json(400, {"error": "An image path is required."})
            return

        path = (TILES_DIR / relative_path).resolve()
        try:
            path.relative_to(TILES_DIR)
        except ValueError:
            self._send_json(400, {"error": "Invalid image path."})
            return

        if not path.is_file():
            self._send_json(404, {"error": "PixelRAG screenshot not found."})
            return

        content = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "public, max-age=3600")
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self) -> None:
        if urlsplit(self.path).path != "/api/search":
            self._send_json(404, {"error": "API route not found."})
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "Invalid request length."})
            return
        if content_length <= 0 or content_length > MAX_REQUEST_BYTES:
            self._send_json(413, {"error": "Request must contain a query under 16 KB."})
            return

        try:
            payload = json.loads(self.rfile.read(content_length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(400, {"error": "Request body must be valid JSON."})
            return
        query = payload.get("query", "") if isinstance(payload, dict) else ""
        if not isinstance(query, str) or not query.strip():
            self._send_json(400, {"error": "Enter a search question."})
            return
        query = query.strip()
        if len(query) > 2_000:
            self._send_json(400, {"error": "Search questions must be 2,000 characters or fewer."})
            return

        try:
            self._send_json(200, _search(query))
        except Exception:
            logger.exception("Research request failed")
            self._send_json(500, {"error": "Research failed. Check the backend log for details."})

    def log_message(self, format: str, *args) -> None:
        logger.info("%s - %s", self.address_string(), format % args)


if __name__ == "__main__":
    host = "127.0.0.1"
    port = 8000
    server = ThreadingHTTPServer((host, port), ResearchHandler)
    logger.info("PixelRAG web app listening at http://%s:%s", host, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Stopping PixelRAG web app")
    finally:
        server.server_close()
