const h = React.createElement;

function SearchApp() {
  const [query, setQuery] = React.useState("");
  const [search, setSearch] = React.useState(null);
  const [loading, setLoading] = React.useState(false);
  const [error, setError] = React.useState("");
  const [failedImages, setFailedImages] = React.useState({});

  async function submitSearch(event) {
    event.preventDefault();
    const trimmedQuery = query.trim();
    if (!trimmedQuery || loading) return;

    setLoading(true);
    setError("");
    setSearch(null);
    setFailedImages({});

    try {
      const response = await fetch("/api/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: trimmedQuery }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Search failed.");
      setSearch(data);
    } catch (requestError) {
      setError(requestError.message || "Could not reach the research server.");
    } finally {
      setLoading(false);
    }
  }

  function sourceCard(source, index) {
    const imageFailed = failedImages[index];
    let hostname = "";
    if (source.url) {
      try {
        hostname = new URL(source.url).hostname;
      } catch {
        hostname = "";
      }
    }
    return h(
      "article",
      { className: "source-card", key: `${source.url || source.title}-${index}` },
      source.imageUrl && !imageFailed
        ? h("img", {
            className: "source-image",
            src: source.imageUrl,
            alt: `PixelRAG screenshot from ${source.title}`,
            loading: "lazy",
            onError: () => setFailedImages((current) => ({ ...current, [index]: true })),
          })
        : h(
            "div",
            { className: "image-placeholder", role: "img", "aria-label": "Screenshot unavailable" },
            h("span", { className: "placeholder-mark", "aria-hidden": true }, "▧"),
            h("span", null, "Screenshot unavailable"),
          ),
      h(
        "div",
        { className: "source-copy" },
        h("div", { className: "source-label" }, "SOURCE"),
        h(
          "h3",
          null,
          source.url
            ? h("a", { href: source.url, target: "_blank", rel: "noreferrer" }, source.title)
            : source.title,
        ),
        source.snippet ? h("p", null, source.snippet) : null,
        hostname ? h("div", { className: "source-url" }, hostname) : null,
      ),
    );
  }

  return h(
    "main",
    { className: "page-shell" },
    h(
      "header",
      { className: "topbar" },
      h(
        "a",
        { className: "brand", href: "/", "aria-label": "PixelRAG Research home" },
        h("span", { className: "brand-mark", "aria-hidden": true }, "P"),
        h("span", null, "pixelrag"),
        h("span", { className: "brand-divider" }),
        h("span", { className: "brand-caption" }, "RESEARCH"),
      ),
      h("div", { className: "status-pill" }, h("span", { className: "status-dot" }), "Visual web research"),
    ),
    h(
      "section",
      { className: "hero" },
      h("p", { className: "eyebrow" }, "SEARCH THE WEB. SEE THE SOURCE."),
      h("h1", null, "Answers you can ", h("span", null, "see.")),
      h(
        "p",
        { className: "hero-description" },
        "Ask a question. PixelRAG researches the web and brings back screenshots of the pages behind the answer.",
      ),
      h(
        "form",
        { className: "search-form", onSubmit: submitSearch },
        h(
          "label",
          { className: "search-box" },
          h("span", { className: "search-icon", "aria-hidden": true }, "⌕"),
          h("input", {
            type: "search",
            value: query,
            onChange: (event) => setQuery(event.target.value),
            placeholder: "Ask anything you want to research...",
            "aria-label": "Search question",
            maxLength: 2000,
          }),
          h(
            "button",
            { type: "submit", disabled: loading || !query.trim() },
            loading ? "Searching..." : "Research",
            h("span", { "aria-hidden": true }, " →"),
          ),
        ),
      ),
      !search && !loading && !error
        ? h(
            "div",
            { className: "suggestions" },
            h("span", null, "TRY"),
            ...["How do solar panels work?", "Latest space discoveries", "History of the Silk Road"].map(
              (suggestion) =>
                h(
                  "button",
                  {
                    key: suggestion,
                    type: "button",
                    onClick: () => {
                      setQuery(suggestion);
                    },
                  },
                  suggestion,
                ),
            ),
          )
        : null,
    ),
    loading
      ? h(
          "section",
          { className: "loading-state", "aria-live": "polite" },
          h("div", { className: "loader" }),
          h("h2", null, "Looking across the web"),
          h("p", null, "Finding useful sources and capturing PixelRAG screenshots..."),
        )
      : null,
    error
      ? h(
          "div",
          { className: "error-message", role: "alert" },
          h("strong", null, "Research couldn't finish"),
          h("span", null, error),
        )
      : null,
    search && !loading
      ? h(
          "section",
          { className: "results", "aria-live": "polite" },
          h(
            "div",
            { className: "results-heading" },
            h(
              "div",
              null,
              h("p", { className: "eyebrow" }, "YOUR RESEARCH"),
              h("h2", null, "What we found"),
            ),
            h(
              "button",
              {
                type: "button",
                className: "new-search",
                onClick: () => {
                  setSearch(null);
                  setError("");
                },
              },
              "New search",
            ),
          ),
          h(
            "div",
            { className: "results-layout" },
            h(
              "section",
              { className: "answer-column", "aria-label": "Research answer" },
              h("h2", { className: "column-heading" }, "Answer"),
              search.answer
                ? h(
                    "div",
                    { className: "answer-card" },
                    h("div", { className: "answer-label" }, "RESEARCH SUMMARY"),
                    h("p", null, search.answer),
                  )
                : h(
                    "div",
                    { className: "error-message", role: "status" },
                    "No answer was returned. Try rephrasing your question.",
                  ),
            ),
            h(
              "aside",
              { className: "visual-sources", "aria-label": "Visual source cards" },
              h(
                "div",
                { className: "sources-heading" },
                h("h2", null, "Visual sources"),
                h("span", null, `${search.sources.length} ${search.sources.length === 1 ? "source" : "sources"}`),
              ),
              search.sources.length
                ? h("div", { className: "sources-grid" }, ...search.sources.map(sourceCard))
                : h(
                    "p",
                    { className: "empty-sources" },
                    "No source screenshots were captured for this search.",
                  ),
            ),
          ),
        )
      : null,
    h(
      "footer",
      { className: "footer" },
      h("span", null, "PixelRAG Research"),
      h("span", null, "Answers grounded in visible sources."),
    ),
  );
}

ReactDOM.createRoot(document.getElementById("root")).render(h(SearchApp));
