import base64
from pathlib import Path
from typing import TypedDict, Annotated
import requests
from ddgs import DDGS
from ddgs.exceptions import DDGSException
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

from langchain_groq import ChatGroq
from langchain_core.tools import tool
from langchain_core.messages import AnyMessage, SystemMessage, HumanMessage
from langgraph.graph import StateGraph, START
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition

from pixelrag_render import render_url

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

TILES_DIR = BASE_DIR / "pixelrag_tiles"
TILES_DIR.mkdir(exist_ok=True)


def _encode_image(image_path: Path) -> str:
    return base64.b64encode(image_path.read_bytes()).decode("utf-8")


# 1. Research & PixelRAG Tools
@tool
def web_search(query: str, max_results: int = 5) -> str:
    """Search the web with short keyword queries (3-6 words) for URLs and snippets."""
    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=max_results))
    except DDGSException as e:
        return (
            f"Web search returned no results for '{query}' ({e}). "
            "Try shorter keywords or call `visual_browse` directly on a known URL."
        )
    except Exception as e:
        return f"Web search error: {e}"

    if not results:
        return f"No web results found for '{query}'. Try shorter keywords."

    return "\n\n---\n\n".join(
        f"[{i}] {r.get('title', '')}\nURL: {r.get('href', '')}\nSnippet: {r.get('body', '')}"
        for i, r in enumerate(results, 1)
    )


@tool
def pixelrag_wiki_search(query: str, top_k: int = 1) -> str:
    """Query PixelRAG's hosted visual Wikipedia index (8.28M pages) and save matching screenshot tiles."""
    try:
        resp = requests.post(
            "https://api.pixelrag.ai/search",
            json={"queries": [{"text": query}], "k": top_k},
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        return f"PixelRAG API error: {e}"

    saved_paths = []
    results = data.get("results", [[]])[0]
    for hit in results:
        art_id = hit["article_id"]
        tile_idx = hit["tile_index"]
        chunk_idx = hit["chunk_index"]
        tile_url = f"https://pixelrag.ai/api/tile/{art_id}/{tile_idx}/{chunk_idx}"
        img_bytes = requests.get(tile_url, timeout=15).content

        out_path = TILES_DIR / f"wiki_{art_id}_{tile_idx}_{chunk_idx}.png"
        out_path.write_bytes(img_bytes)
        saved_paths.append(str(out_path))

    if not saved_paths:
        return "No PixelRAG visual tiles matched."
    return "SAVED_TILES:" + "|".join(saved_paths)


@tool
def visual_browse(url: str, max_tiles: int = 1) -> str:
    """Render a live webpage into PixelRAG screenshot tiles so tables, charts, and layout can be read visually."""
    out_subdir = TILES_DIR / str(abs(hash(url)))
    out_subdir.mkdir(exist_ok=True)

    # 1. Try PixelRAG's render_url and resolve actual .png files (unpacking .tiles dirs if returned)
    try:
        raw_outputs = render_url(url, str(out_subdir)) or []
        png_files: list[Path] = []
        for item in raw_outputs:
            p = Path(item)
            if p.is_dir():
                png_files.extend(sorted(p.glob("*.png")))
            elif p.is_file() and p.suffix.lower() == ".png":
                png_files.append(p)

        if not png_files:
            png_files = sorted(out_subdir.rglob("*.png"))

        selected = [str(p) for p in png_files[:max_tiles] if p.is_file()]
        if selected:
            return "SAVED_TILES:" + "|".join(selected)
    except Exception:
        pass

    # 2. Fallback for SPA / client-side redirecting pages that cause CDP target-closed errors
    try:
        fallback_path = out_subdir / "tile_fallback.png"
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 875, "height": 1024})
            page.goto(url, wait_until="domcontentloaded", timeout=20000)
            page.wait_for_timeout(2500)
            page.screenshot(path=str(fallback_path))
            browser.close()
        if fallback_path.is_file():
            return f"SAVED_TILES:{fallback_path}"
    except Exception as e:
        return f"Visual browse error for {url}: {e}"

    return f"Failed to capture visual tiles for {url}"


tools = [web_search, pixelrag_wiki_search, visual_browse]

# Unbound VLM for reading screenshot tiles; bound LLM for tool-calling turns
vision_llm = ChatGroq(model="qwen/qwen3.8-27b", temperature=0)
llm_with_tools = vision_llm.bind_tools(tools)


# 2. Agent State & Vision-Aware Researcher Node
class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


def researcher_node(state: AgentState) -> dict:
    system_prompt = SystemMessage(
        content=(
            "You are a Visual Research Agent powered by PixelRAG.\n"
            "- When calling `web_search`, ALWAYS use short 3-5 word keyword queries (never full sentences).\n"
            "- Use `pixelrag_wiki_search` for encyclopedic/reference topics with tables or infoboxes.\n"
            "- Use `visual_browse(url)` when you have a URL (or find one via `web_search`) to inspect tables and charts visually.\n"
            "- For web searches, use `visual_browse` on each relevant result URL so the user can see PixelRAG screenshots of the sources.\n"
            "- Always end with a 'Sources' section listing the URLs or Wikipedia article IDs used."
        )
    )

    last_msg = state["messages"][-1]

    # If a tool just returned PixelRAG screenshot tiles, inspect them with the unbound vision_llm
    if getattr(last_msg, "type", "") == "tool" and "SAVED_TILES:" in str(last_msg.content):
        paths_str = str(last_msg.content).split("SAVED_TILES:", 1)[1]
        tile_paths = [Path(p) for p in paths_str.split("|") if Path(p).is_file()]

        user_question = next(
            (m.content for m in reversed(state["messages"]) if getattr(m, "type", "") == "human"),
            "Summarize the information shown in this image.",
        )

        if tile_paths:
            content_blocks = [
                {
                    "type": "text",
                    "text": (
                        f"Answer this user question using ONLY the attached PixelRAG screenshot tile(s):\n"
                        f"Question: {user_question}\n\n"
                        f"End with a 'Sources' section."
                    ),
                }
            ]
            for p in tile_paths:
                b64 = _encode_image(p)
                content_blocks.append(
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}
                )

            response = vision_llm.invoke([HumanMessage(content=content_blocks)])
            return {"messages": [response]}

    # Standard tool-calling turn (ensure a HumanMessage is always present for Qwen's Jinja template)
    recent_messages = state["messages"][-8:]
    if not any(getattr(m, "type", "") == "human" for m in recent_messages):
        first_human = next((m for m in state["messages"] if getattr(m, "type", "") == "human"), None)
        if first_human:
            recent_messages = [first_human, *recent_messages]

    response = llm_with_tools.invoke([system_prompt, *recent_messages])
    return {"messages": [response]}


builder = StateGraph(AgentState)
builder.add_node("researcher", researcher_node)
builder.add_node("tools", ToolNode(tools))

builder.add_edge(START, "researcher")
builder.add_conditional_edges("researcher", tools_condition)
builder.add_edge("tools", "researcher")

app = builder.compile()


# 3. CLI Runner
if __name__ == "__main__":
    messages: list[AnyMessage] = []
    print("PixelRAG Research Agent ready (type 'exit' to quit).")

    while True:
        user_input = input("\nYou: ").strip()
        if user_input.lower() in {"exit", "quit"}:
            break

        messages.append(HumanMessage(content=user_input))
        result = app.invoke({"messages": messages})
        messages = result["messages"]

        print("\nAI:\n", messages[-1].content)