"""Generate static GitHub Pages MCP server catalog at docs/index.html from registry/servers.json."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "registry" / "servers.json"
DOCS_DIR = ROOT / "docs"
OUTPUT_HTML = DOCS_DIR / "index.html"

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>mcpx — Curated Model Context Protocol Server Catalog</title>
  <meta name="description" content="Discover, search, and install curated Model Context Protocol (MCP) servers for Claude Desktop, Cursor, VS Code, Windsurf, Gemini CLI, and Antigravity." />
  <style>
    :root {
      --bg: #0b1020;
      --surface: #121931;
      --surface-hover: #182242;
      --border: #26325b;
      --text: #e6ecff;
      --muted: #93a3c8;
      --accent: #38bdf8;
      --accent-2: #a78bfa;
      --green: #34d399;
      --yellow: #fbbf24;
      --pink: #f472b6;
      --radius: 12px;
      --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
      --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: radial-gradient(circle at top right, #172145 0%, var(--bg) 55%);
      color: var(--text);
      font-family: var(--sans);
      line-height: 1.5;
      min-height: 100vh;
    }
    a { color: var(--accent); text-decoration: none; }
    a:hover { text-decoration: underline; }
    .container {
      max-width: 1200px;
      margin: 0 auto;
      padding: 2rem 1.25rem 4rem;
    }
    header {
      text-align: center;
      margin-bottom: 2rem;
    }
    .badge-row {
      display: inline-flex;
      gap: 0.5rem;
      flex-wrap: wrap;
      justify-content: center;
      margin-bottom: 0.75rem;
    }
    .pill {
      display: inline-flex;
      align-items: center;
      gap: 0.35rem;
      font-size: 0.78rem;
      font-weight: 600;
      padding: 0.25rem 0.65rem;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: rgba(18, 25, 49, 0.9);
      color: var(--muted);
    }
    .pill strong { color: var(--text); }
    h1 {
      font-size: clamp(2rem, 4vw, 3rem);
      margin: 0.25rem 0 0.5rem;
      letter-spacing: -0.02em;
      background: linear-gradient(90deg, #38bdf8, #a78bfa, #34d399);
      -webkit-background-clip: text;
      -webkit-text-fill-color: transparent;
    }
    .subtitle {
      color: var(--muted);
      max-width: 680px;
      margin: 0 auto 1.25rem;
      font-size: 1.05rem;
    }
    .quick-install {
      display: inline-flex;
      align-items: center;
      gap: 0.75rem;
      background: #070b16;
      border: 1px solid var(--border);
      padding: 0.55rem 0.9rem;
      border-radius: 10px;
      font-family: var(--mono);
      font-size: 0.9rem;
    }
    .controls {
      display: grid;
      grid-template-columns: 1fr auto;
      gap: 0.85rem;
      margin-bottom: 1rem;
    }
    @media (max-width: 720px) {
      .controls { grid-template-columns: 1fr; }
    }
    .search-box {
      position: relative;
    }
    .search-box input {
      width: 100%;
      padding: 0.85rem 1rem 0.85rem 2.6rem;
      border-radius: var(--radius);
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      font-size: 1rem;
      outline: none;
      transition: border-color 0.15s;
    }
    .search-box input:focus { border-color: var(--accent); }
    .search-icon {
      position: absolute;
      left: 0.9rem;
      top: 50%;
      transform: translateY(-50%);
      color: var(--muted);
      pointer-events: none;
    }
    select {
      padding: 0.85rem 1rem;
      border-radius: var(--radius);
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      font-size: 0.95rem;
      outline: none;
      cursor: pointer;
    }
    .category-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 0.45rem;
      margin-bottom: 1.25rem;
    }
    .cat-btn {
      background: var(--surface);
      border: 1px solid var(--border);
      color: var(--muted);
      padding: 0.38rem 0.8rem;
      border-radius: 999px;
      font-size: 0.82rem;
      cursor: pointer;
      transition: all 0.15s;
    }
    .cat-btn:hover { border-color: var(--accent); color: var(--text); }
    .cat-btn.active {
      background: rgba(56, 189, 248, 0.16);
      border-color: var(--accent);
      color: var(--accent);
      font-weight: 600;
    }
    .stats-row {
      display: flex;
      justify-content: space-between;
      align-items: center;
      color: var(--muted);
      font-size: 0.88rem;
      margin-bottom: 1rem;
    }
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
      gap: 1rem;
    }
    .card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 1.15rem;
      display: flex;
      flex-direction: column;
      gap: 0.75rem;
      transition: transform 0.15s, border-color 0.15s, background 0.15s;
    }
    .card:hover {
      transform: translateY(-2px);
      border-color: var(--accent);
      background: var(--surface-hover);
    }
    .card-head {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 0.5rem;
    }
    .card-title {
      font-size: 1.1rem;
      font-weight: 700;
      margin: 0;
      color: var(--text);
    }
    .card-slug {
      font-family: var(--mono);
      font-size: 0.8rem;
      color: var(--muted);
    }
    .badges {
      display: flex;
      gap: 0.35rem;
      flex-shrink: 0;
    }
    .rt-badge {
      font-family: var(--mono);
      font-size: 0.72rem;
      font-weight: 700;
      padding: 0.18rem 0.5rem;
      border-radius: 6px;
      text-transform: uppercase;
    }
    .rt-npx { background: rgba(52, 211, 153, 0.15); color: var(--green); border: 1px solid rgba(52, 211, 153, 0.35); }
    .rt-uvx { background: rgba(56, 189, 248, 0.15); color: var(--accent); border: 1px solid rgba(56, 189, 248, 0.35); }
    .rt-docker { background: rgba(167, 139, 250, 0.15); color: var(--accent-2); border: 1px solid rgba(167, 139, 250, 0.35); }
    .rt-remote { background: rgba(251, 191, 36, 0.15); color: var(--yellow); border: 1px solid rgba(251, 191, 36, 0.35); }
    .cat-tag {
      font-size: 0.72rem;
      padding: 0.18rem 0.5rem;
      border-radius: 6px;
      background: rgba(244, 114, 182, 0.12);
      color: var(--pink);
      border: 1px solid rgba(244, 114, 182, 0.3);
    }
    .desc {
      margin: 0;
      color: #c5d1f0;
      font-size: 0.92rem;
      flex-grow: 1;
    }
    .tools-list {
      display: flex;
      flex-wrap: wrap;
      gap: 0.35rem;
    }
    .tool-chip {
      font-family: var(--mono);
      font-size: 0.73rem;
      padding: 0.16rem 0.45rem;
      border-radius: 5px;
      background: rgba(255, 255, 255, 0.04);
      border: 1px solid var(--border);
      color: var(--muted);
    }
    .env-note {
      font-size: 0.78rem;
      color: var(--yellow);
      font-family: var(--mono);
    }
    .install-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.5rem;
      background: #070b16;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.45rem 0.65rem;
      font-family: var(--mono);
      font-size: 0.8rem;
    }
    .install-cmd {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      color: var(--green);
    }
    .copy-btn {
      background: rgba(56, 189, 248, 0.14);
      border: 1px solid rgba(56, 189, 248, 0.4);
      color: var(--accent);
      border-radius: 6px;
      padding: 0.25rem 0.55rem;
      font-size: 0.75rem;
      font-weight: 600;
      cursor: pointer;
      flex-shrink: 0;
    }
    .copy-btn:hover { background: rgba(56, 189, 248, 0.25); }
    .card-foot {
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 0.78rem;
      color: var(--muted);
      border-top: 1px solid rgba(38, 50, 91, 0.6);
      padding-top: 0.55rem;
    }
    .empty {
      text-align: center;
      padding: 3rem 1rem;
      border: 1px dashed var(--border);
      border-radius: var(--radius);
      color: var(--muted);
      grid-column: 1 / -1;
    }
    footer {
      margin-top: 3rem;
      text-align: center;
      color: var(--muted);
      font-size: 0.85rem;
    }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div class="badge-row">
        <span class="pill">🔌 <strong>mcpx</strong> Registry</span>
        <span class="pill">📦 <strong id="total-count">0</strong> Curated Servers</span>
        <span class="pill">🤖 Claude · Cursor · VS Code · Windsurf · Gemini</span>
      </div>
      <h1>MCP Server Catalog</h1>
      <p class="subtitle">
        Discover, inspect, and install Model Context Protocol servers in one command. Supports local stdio runtimes, remote HTTP/SSE servers, OS Keychain secrets, and unified proxy filtering.
      </p>
      <div class="quick-install">
        <span>$ pip install mcpx && mcpx search database</span>
      </div>
    </header>

    <section class="controls" aria-label="Search and filter MCP servers">
      <div class="search-box">
        <span class="search-icon">🔍</span>
        <input id="search-input" type="search" placeholder="Search by name, tool (e.g. read_file, query), tag, or description..." autocomplete="off" />
      </div>
      <select id="runtime-filter" aria-label="Filter by runtime">
        <option value="">All runtimes</option>
        <option value="npx">npx (Node.js)</option>
        <option value="uvx">uvx (Python)</option>
        <option value="docker">docker</option>
        <option value="remote">remote (HTTP/SSE)</option>
      </select>
    </section>

    <div id="category-bar" class="category-bar" role="tablist" aria-label="Filter by category"></div>

    <div class="stats-row">
      <span id="result-count">Loading catalog...</span>
      <span>Tip: Run <code style="color: var(--accent)">mcpx update</code> to sync latest registry</span>
    </div>

    <main id="catalog-grid" class="grid"></main>

    <footer>
      Generated from <code>registry/servers.json</code> · <a href="https://github.com/mcpx-project/mcpx">mcpx on GitHub</a> · MIT License
    </footer>
  </div>

  <script id="registry-data" type="application/json">__REGISTRY_JSON__</script>
  <script>
    (function () {
      const servers = JSON.parse(document.getElementById("registry-data").textContent || "[]");
      const searchInput = document.getElementById("search-input");
      const runtimeSelect = document.getElementById("runtime-filter");
      const categoryBar = document.getElementById("category-bar");
      const grid = document.getElementById("catalog-grid");
      const totalCountEl = document.getElementById("total-count");
      const resultCountEl = document.getElementById("result-count");

      totalCountEl.textContent = String(servers.length);

      let activeCategory = "";
      const categories = Array.from(new Set(servers.map((s) => s.category).filter(Boolean))).sort();

      function renderCategories() {
        categoryBar.innerHTML = "";
        const allBtn = document.createElement("button");
        allBtn.className = "cat-btn" + (activeCategory === "" ? " active" : "");
        allBtn.textContent = "All (" + servers.length + ")";
        allBtn.onclick = () => { activeCategory = ""; renderCategories(); render(); };
        categoryBar.appendChild(allBtn);

        for (const cat of categories) {
          const count = servers.filter((s) => s.category === cat).length;
          const btn = document.createElement("button");
          btn.className = "cat-btn" + (activeCategory === cat ? " active" : "");
          btn.textContent = cat + " (" + count + ")";
          btn.onclick = () => {
            activeCategory = activeCategory === cat ? "" : cat;
            renderCategories();
            render();
          };
          categoryBar.appendChild(btn);
        }
      }

      function matchesQuery(server, q) {
        if (!q) return true;
        const tokens = q.toLowerCase().split(/\\s+/).filter(Boolean);
        const haystack = [
          server.slug,
          server.name,
          server.display_name,
          server.description,
          server.category,
          server.runtime,
          server.package,
          ...(server.tags || []),
          ...(server.tools || []),
        ].filter(Boolean).join(" ").toLowerCase();
        return tokens.every((tok) => haystack.includes(tok));
      }

      function escapeHtml(str) {
        return String(str || "")
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;")
          .replace(/'/g, "&#39;");
      }

      function safeHttpUrl(url) {
        const s = String(url || "").trim();
        return /^https?:\\/\\//i.test(s) ? s : "";
      }

      function render() {
        const q = searchInput.value.trim();
        const rt = runtimeSelect.value.trim().toLowerCase();

        const filtered = servers.filter((s) => {
          if (activeCategory && s.category !== activeCategory) return false;
          if (rt && (s.runtime || "").toLowerCase() !== rt) return false;
          return matchesQuery(s, q);
        });

        resultCountEl.textContent = `Showing ${filtered.length} of ${servers.length} servers`;

        if (!filtered.length) {
          grid.innerHTML = `<div class="empty">No MCP servers match your current search or filters. Try clearing your query.</div>`;
          return;
        }

        grid.innerHTML = filtered.map((s) => {
          const rtClass = "rt-" + (s.runtime || "npx").toLowerCase();
          const tools = (s.tools || []).slice(0, 5);
          const extraTools = Math.max(0, (s.tools || []).length - tools.length);
          const reqEnv = s.required_env || [];
          const installCmd = s.url
            ? `mcpx install ${s.slug} --url ${s.url}`
            : `mcpx install ${s.slug}`;

          return `
            <article class="card">
              <div class="card-head">
                <div>
                  <h2 class="card-title">${escapeHtml(s.display_name || s.name)}</h2>
                  <div class="card-slug">${escapeHtml(s.slug)} · by ${escapeHtml(s.author || "Community")}</div>
                </div>
                <div class="badges">
                  <span class="rt-badge ${escapeHtml(rtClass)}">${escapeHtml(s.runtime)}</span>
                  <span class="cat-tag">${escapeHtml(s.category)}</span>
                </div>
              </div>
              <p class="desc">${escapeHtml(s.description)}</p>
              <div class="tools-list">
                ${tools.map((t) => `<span class="tool-chip">${escapeHtml(t)}</span>`).join("")}
                ${extraTools > 0 ? `<span class="tool-chip">+${extraTools} more</span>` : ""}
              </div>
              ${reqEnv.length ? `<div class="env-note">🔑 Required env: ${escapeHtml(reqEnv.join(", "))}</div>` : ""}
              <div class="install-row">
                <code class="install-cmd">${escapeHtml(installCmd)}</code>
                <button class="copy-btn" data-cmd="${escapeHtml(installCmd)}">Copy</button>
              </div>
              <div class="card-foot">
                <span>License: ${escapeHtml(s.license || "MIT")}</span>
                ${safeHttpUrl(s.repository) ? `<a href="${escapeHtml(safeHttpUrl(s.repository))}" target="_blank" rel="noopener">Repository ↗</a>` : ""}
              </div>
            </article>
          `;
        }).join("");

        grid.querySelectorAll(".copy-btn").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const cmd = btn.getAttribute("data-cmd") || "";
            try {
              await navigator.clipboard.writeText(cmd);
              btn.textContent = "Copied!";
              setTimeout(() => { btn.textContent = "Copy"; }, 1400);
            } catch (_) {
              btn.textContent = "Done";
              setTimeout(() => { btn.textContent = "Copy"; }, 1400);
            }
          });
        });
      }

      searchInput.addEventListener("input", render);
      runtimeSelect.addEventListener("change", render);
      renderCategories();
      render();
    })();
  </script>
</body>
</html>
"""


def build_catalog(
    registry_path: Path = REGISTRY_PATH,
    output_path: Path = OUTPUT_HTML,
) -> Path:
    """Build static GitHub Pages catalog HTML from registry/servers.json."""
    raw = json.loads(registry_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        servers = raw.get("servers", [])
    else:
        servers = raw

    embedded_json = json.dumps(servers, ensure_ascii=False).replace("</", "<\\/")
    html = HTML_TEMPLATE.replace("__REGISTRY_JSON__", embedded_json)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")
    (output_path.parent / ".nojekyll").write_text("", encoding="utf-8")
    return output_path


if __name__ == "__main__":
    dest = build_catalog()
    print(f"Generated GitHub Pages catalog at {dest}")
