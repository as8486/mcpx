"""mcpx.registry: MCP server registry loader, Pydantic models, and multi-field fuzzy search engine."""

from __future__ import annotations

import difflib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple, Union
from pydantic import BaseModel, Field, PrivateAttr, model_validator

from mcpx.paths import get_registry_file, get_user_registry_file
from mcpx.exceptions import RegistryLoadError, RegistrySyncError, ServerNotFoundError

_REMOTE_CATALOG_FALLBACK: Dict[str, Dict[str, Any]] = {
    "playwright": {
        "slug": "playwright",
        "name": "playwright",
        "display_name": "Playwright Browser Automation",
        "description": "Headless and visible browser automation and web scraping using Microsoft Playwright.",
        "author": "Community",
        "category": "browser",
        "tags": ["playwright", "browser", "automation", "testing", "scraping"],
        "runtime": "npx",
        "package": "@executeautomation/playwright-mcp-server",
        "command": "npx",
        "args": ["-y", "@executeautomation/playwright-mcp-server"],
        "tools": ["navigate", "click", "fill", "screenshot", "get_html"],
    },
    "supabase": {
        "slug": "supabase",
        "name": "supabase",
        "display_name": "Supabase Integration",
        "description": "Manage Supabase databases, execute SQL, inspect schemas, and query storage.",
        "author": "Community",
        "category": "database",
        "tags": ["supabase", "postgres", "sql", "database"],
        "runtime": "npx",
        "package": "@supabase/mcp-server-supabase",
        "command": "npx",
        "args": ["-y", "@supabase/mcp-server-supabase"],
        "env": {"SUPABASE_URL": "${SUPABASE_URL}", "SUPABASE_KEY": "${SUPABASE_KEY}"},
        "required_env": ["SUPABASE_URL", "SUPABASE_KEY"],
        "tools": ["query_database", "list_tables", "inspect_schema"],
    },
    "linear": {
        "slug": "linear",
        "name": "linear",
        "display_name": "Linear Issue Tracking",
        "description": "Search and manage Linear issues, projects, cycles, and teams.",
        "author": "Community",
        "category": "developer-tools",
        "tags": ["linear", "issues", "tickets", "project-management"],
        "runtime": "npx",
        "package": "mcp-server-linear",
        "command": "npx",
        "args": ["-y", "mcp-server-linear"],
        "env": {"LINEAR_API_KEY": "${LINEAR_API_KEY}"},
        "required_env": ["LINEAR_API_KEY"],
        "tools": ["list_issues", "create_issue", "update_issue", "search_issues"],
    },
}

try:
    from rapidfuzz import fuzz
    HAS_RAPIDFUZZ = True
except ImportError:
    HAS_RAPIDFUZZ = False


def compute_string_similarity(query: str, target: str) -> float:
    """Compute string similarity score (0.0 to 100.0) using rapidfuzz or difflib fallback."""
    q = query.lower().strip()
    t = target.lower().strip()
    if not q or not t:
        return 0.0
    if q == t:
        return 100.0
    if q in t:
        coverage = len(q) / len(t)
        return 80.0 + (coverage * 20.0)
    if HAS_RAPIDFUZZ:
        return float(max(fuzz.ratio(q, t), fuzz.token_sort_ratio(q, t)))
    else:
        return difflib.SequenceMatcher(None, q, t).ratio() * 100.0


class EnvVarModel(BaseModel):
    """Specification of an environment variable required or used by an MCP server."""

    name: str = Field(..., description="Environment variable key name")
    description: Optional[str] = Field(default=None, description="Human explanation of purpose")
    required: bool = Field(default=False, description="Whether this variable is strictly required")
    default: Optional[str] = Field(default=None, description="Default value if not supplied")


class ToolModel(BaseModel):
    """Specification of a tool provided by an MCP server."""

    name: str = Field(..., description="Tool function name")
    description: Optional[str] = Field(default=None, description="Detailed explanation of tool capabilities")


RuntimeType = Literal["npx", "uvx", "pipx", "docker", "remote", "http", "sse"]


class ServerModel(BaseModel):
    """Specification of an MCP server available in the registry."""

    slug: str = Field(default="", description="Unique canonical lowercase slug")
    name: str = Field(default="", description="Identifier or title matching slug")
    display_name: Optional[str] = Field(default=None, description="User-friendly title")
    description: str = Field(default="", description="Concise overview of server capabilities")
    author: Optional[str] = Field(default="Community", description="Organization or maintainer handle")
    category: str = Field(default="utilities", description="Classification category")
    tags: List[str] = Field(default_factory=list, description="Keywords for search index")
    runtime: RuntimeType = Field(default="npx", description="Execution runtime")
    package: Optional[str] = Field(default=None, description="Package name on npm, PyPI, or Docker image")
    command: str = Field(default="", description="Launcher binary")
    args: List[str] = Field(default_factory=list, description="Base launcher arguments")
    default_args: List[str] = Field(default_factory=list, description="Default parameters if user provides none")
    env: Dict[str, str] = Field(default_factory=dict, description="Environment variables template mapping")
    env_descriptions: Dict[str, str] = Field(default_factory=dict, description="Descriptions of environment variables")
    required_env: List[str] = Field(default_factory=list, description="Keys strictly required for operation")
    env_vars: List[EnvVarModel] = Field(default_factory=list, description="Structured EnvVarModel definitions")
    tools: List[str] = Field(default_factory=list, description="List of exposed tool names")
    tool_models: List[ToolModel] = Field(default_factory=list, description="Structured ToolModel definitions")
    homepage: Optional[str] = Field(default=None, description="Project website or documentation URL")
    repository: Optional[str] = Field(default=None, description="Source code repository URL")
    license: Optional[str] = Field(default="MIT", description="Software license")
    version: Optional[str] = Field(default=None, description="Version string")

    # Search cache private attributes
    _slug_lower: str = PrivateAttr(default="")
    _name_lower: str = PrivateAttr(default="")
    _display_name_lower: str = PrivateAttr(default="")
    _category_lower: str = PrivateAttr(default="")
    _runtime_lower: str = PrivateAttr(default="")
    _tags_lower: List[str] = PrivateAttr(default_factory=list)
    _tools_lower: List[str] = PrivateAttr(default_factory=list)
    _desc_lower: str = PrivateAttr(default="")
    _name_candidates: List[str] = PrivateAttr(default_factory=list)
    _name_tokens: List[str] = PrivateAttr(default_factory=list)

    def _init_search_meta(self) -> None:
        self._slug_lower = self.slug.lower() if self.slug else ""
        self._name_lower = self.name.lower() if self.name else ""
        self._display_name_lower = self.display_name.lower() if self.display_name else ""
        self._category_lower = self.category.lower() if self.category else ""
        self._runtime_lower = self.runtime.lower() if self.runtime else ""
        self._tags_lower = [t.lower() for t in self.tags]
        self._tools_lower = [t.lower() for t in self.tools]
        self._desc_lower = self.description.lower() if self.description else ""

        cands = [self._slug_lower, self._name_lower]
        if self._display_name_lower:
            cands.append(self._display_name_lower)
        self._name_candidates = [c for c in dict.fromkeys(cands) if c]

        tokens = set()
        for cand in self._name_candidates:
            tokens.update(cand.replace("-", " ").replace("_", " ").split())
        self._name_tokens = list(tokens)

    @model_validator(mode="after")
    def _sync_models(self) -> ServerModel:
        # Guarantee slug and name are mutually populated
        if not self.slug and self.name:
            self.slug = self.name.lower().replace(" ", "-")
        elif not self.name and self.slug:
            self.name = self.slug

        # Synchronize EnvVarModel instances with env, required_env, and env_descriptions
        if not self.env_vars and (self.env or self.required_env):
            vars_dict: Dict[str, EnvVarModel] = {}
            for k, v in self.env.items():
                vars_dict[k] = EnvVarModel(
                    name=k,
                    description=self.env_descriptions.get(k),
                    required=k in self.required_env,
                    default=v if not (v and v.startswith("$")) else None,
                )
            for k in self.required_env:
                if k not in vars_dict:
                    vars_dict[k] = EnvVarModel(
                        name=k,
                        description=self.env_descriptions.get(k),
                        required=True,
                    )
            self.env_vars = list(vars_dict.values())
        elif self.env_vars and not self.env:
            for ev in self.env_vars:
                self.env[ev.name] = ev.default or f"${{{ev.name}}}"
                if ev.description:
                    self.env_descriptions[ev.name] = ev.description
                if ev.required and ev.name not in self.required_env:
                    self.required_env.append(ev.name)

        # Synchronize ToolModel instances with tools list
        if not self.tool_models and self.tools:
            self.tool_models = [ToolModel(name=t) for t in self.tools]
        elif self.tool_models and not self.tools:
            self.tools = [t.name for t in self.tool_models]

        self._init_search_meta()
        return self


class SearchResult(BaseModel):
    """Matched server definition with relevance score and highlight reasons.
    
    Supports both attribute access (.server, .score, .matched_fields) and 2-tuple unpacking:
    `server, score = search_result`
    """

    server: ServerModel
    score: float
    matched_fields: List[str] = Field(default_factory=list)

    def __iter__(self):
        """Allows 2-tuple unpacking: server, score = result."""
        return iter((self.server, self.score))

    def __getitem__(self, item: int) -> Any:
        """Allows index-based tuple access: result[0] -> server, result[1] -> score."""
        return (self.server, self.score)[item]


class RegistryModel(BaseModel):
    """Container for catalog JSON files with format-resilient normalization."""

    version: str = "1.0.0"
    updated_at: Optional[str] = None
    servers: List[ServerModel] = Field(default_factory=list)


class _ServerSearchEntry:
    """Lightweight slotted container for ultra-low latency search indexing."""
    __slots__ = (
        "server",
        "slug_lower",
        "name_lower",
        "category_lower",
        "runtime_lower",
        "tags_lower",
        "tools_lower",
        "desc_lower",
        "name_candidates",
        "name_tokens",
    )

    def __init__(self, s: ServerModel) -> None:
        self.server = s
        self.slug_lower = s.slug.lower() if s.slug else ""
        self.name_lower = s.name.lower() if s.name else ""
        self.category_lower = s.category.lower() if s.category else ""
        self.runtime_lower = s.runtime.lower() if s.runtime else ""
        self.tags_lower = [t.lower() for t in s.tags]
        self.tools_lower = [t.lower() for t in s.tools]
        self.desc_lower = s.description.lower() if s.description else ""
        cands = [self.slug_lower, self.name_lower]
        if s.display_name:
            cands.append(s.display_name.lower())
        self.name_candidates = [c for c in dict.fromkeys(cands) if c]
        tokens = set()
        for cand in self.name_candidates:
            tokens.update(cand.replace("-", " ").replace("_", " ").split())
        self.name_tokens = list(tokens)


class Registry:
    """Manages loading, caching, local user overrides, and fuzzy searching of MCP servers."""

    def __init__(
        self,
        registry_file: Optional[Path] = None,
        user_registry_file: Optional[Path] = None,
    ):
        self.registry_file = registry_file
        self.user_registry_file = user_registry_file
        self._servers_cache: Optional[Dict[str, ServerModel]] = None
        self._search_entries: Optional[List[_ServerSearchEntry]] = None

    def _resolve_bundled_path(self) -> Path:
        """Resolve the path to the bundled servers.json catalog."""
        if self.registry_file is not None:
            return self.registry_file
        try:
            return get_registry_file()
        except Exception:
            candidates = [
                Path(__file__).resolve().parent.parent / "registry" / "servers.json",
                Path(__file__).resolve().parent / "data" / "servers.json",
            ]
            for cand in candidates:
                if cand.is_file():
                    return cand
            return candidates[0]

    def _resolve_user_path(self) -> Path:
        """Resolve the path to the user override servers.json."""
        if self.user_registry_file is not None:
            return self.user_registry_file
        try:
            return get_user_registry_file()
        except Exception:
            return Path.home() / ".mcpx" / "servers.json"

    def _parse_raw_file(self, path: Path) -> List[ServerModel]:
        """Parse a JSON file into ServerModel instances supporting array or dict formats."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as exc:
            raise RegistryLoadError(
                registry_path=path,
                details=f"Malformed JSON: {exc}",
                suggestion=f"Check syntax of '{path}' using a JSON validator.",
            ) from exc
        except OSError as exc:
            raise RegistryLoadError(
                registry_path=path,
                details=f"Read error: {exc}",
                suggestion="Verify file permissions and path readability.",
            ) from exc

        items: List[Dict[str, Any]] = []
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            if "servers" in data:
                servers_val = data["servers"]
                if isinstance(servers_val, list):
                    items = servers_val
                elif isinstance(servers_val, dict):
                    items = [{"slug": k, **v} for k, v in servers_val.items() if isinstance(v, dict)]
            else:
                items = [{"slug": k, **v} for k, v in data.items() if isinstance(v, dict)]

        results: List[ServerModel] = []
        for raw in items:
            try:
                results.append(ServerModel.model_validate(raw))
            except Exception as exc:
                raise RegistryLoadError(
                    registry_path=path,
                    details=f"Schema validation failed for server entry: {exc}",
                    suggestion="Ensure all required server fields are correctly specified.",
                ) from exc

        return results

    def load(self, reload: bool = False) -> List[ServerModel]:
        """Load bundled servers and merge local user additions/overrides."""
        if self._servers_cache is not None and not reload:
            return list(self._servers_cache.values())

        bundled_path = self._resolve_bundled_path()
        if not bundled_path.is_file():
            raise RegistryLoadError(
                registry_path=bundled_path,
                details="Bundled registry servers.json was not found.",
                suggestion="Ensure mcpx is properly installed or registry/servers.json is present.",
            )

        servers_map: Dict[str, ServerModel] = {}
        for s in self._parse_raw_file(bundled_path):
            s._init_search_meta()
            servers_map[s.slug.lower()] = s

        # Merge user override servers if present
        user_path = self._resolve_user_path()
        if user_path.is_file():
            for s in self._parse_raw_file(user_path):
                s._init_search_meta()
                servers_map[s.slug.lower()] = s

        self._servers_cache = servers_map
        self._search_entries = [_ServerSearchEntry(s) for s in servers_map.values()]
        return list(servers_map.values())

    def _query_remote_api(self, slug_or_query: str) -> Optional[ServerModel]:
        """Query official remote MCP registry API or fallback catalog for resolution."""
        key = slug_or_query.strip().lower()
        if key in _REMOTE_CATALOG_FALLBACK:
            server = ServerModel.model_validate(_REMOTE_CATALOG_FALLBACK[key])
            server._init_search_meta()
            if self._servers_cache is not None:
                self._servers_cache[server.slug.lower()] = server
                if self._search_entries is not None:
                    self._search_entries.append(_ServerSearchEntry(server))
            return server

        remote_api = os.environ.get("MCPX_REMOTE_API_URL")
        if remote_api:
            import urllib.request
            try:
                url = f"{remote_api.rstrip('/')}/servers/{key}"
                req = urllib.request.Request(url, headers={"User-Agent": "mcpx/0.1.0"})
                with urllib.request.urlopen(req, timeout=2.0) as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode("utf-8"))
                        server = ServerModel.model_validate(data)
                        server._init_search_meta()
                        if self._servers_cache is not None:
                            self._servers_cache[server.slug.lower()] = server
                            if self._search_entries is not None:
                                self._search_entries.append(_ServerSearchEntry(server))
                        return server
            except Exception:
                pass

        return None

    def sync_from_remote(
        self,
        url: Optional[str] = None,
        target_path: Optional[Path] = None,
    ) -> List[ServerModel]:
        """Fetch latest registry catalog from remote repository and cache locally into ~/.mcpx/servers.json."""
        import urllib.request
        import urllib.error

        remote_url = (
            url
            or os.environ.get("MCPX_REGISTRY_URL")
            or "https://raw.githubusercontent.com/mcpx-project/mcpx/main/registry/servers.json"
        )
        dest = target_path or self._resolve_user_path()
        dest.parent.mkdir(parents=True, exist_ok=True)

        req = urllib.request.Request(remote_url, headers={"User-Agent": "mcpx/0.1.0"})
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                raw_bytes = resp.read()
                raw_text = raw_bytes.decode("utf-8")
        except Exception as exc:
            raise RegistrySyncError(
                details=f"Network request to '{remote_url}' failed: {exc}",
                suggestion="Verify network connectivity and ensure the remote registry URL is reachable.",
            ) from exc

        try:
            parsed_data = json.loads(raw_text)
            if not isinstance(parsed_data, (list, dict)):
                raise ValueError("Registry JSON payload must be an array or object.")
        except Exception as exc:
            raise RegistrySyncError(
                details=f"Remote catalog returned invalid JSON: {exc}",
                suggestion="Check the integrity of the remote catalog URL.",
            ) from exc

        temp_fd, temp_path_str = tempfile.mkstemp(
            dir=dest.parent, prefix="servers_", suffix=".tmp"
        )
        try:
            with open(temp_fd, "w", encoding="utf-8") as f:
                f.write(raw_text if raw_text.endswith("\n") else raw_text + "\n")
            os.replace(temp_path_str, dest)
        except Exception:
            if os.path.exists(temp_path_str):
                try:
                    os.unlink(temp_path_str)
                except Exception:
                    pass
            raise

        return self.load(reload=True)

    def get(self, slug_or_name: str) -> Optional[ServerModel]:
        """Find a server by slug, name, or display_name (case-insensitive)."""
        self.load()
        assert self._servers_cache is not None

        key = slug_or_name.lower().strip()
        if key in self._servers_cache:
            return self._servers_cache[key]

        # Secondary search across display_name and alternate names
        for s in self._servers_cache.values():
            if s.name.lower() == key:
                return s
            if s.display_name and s.display_name.lower() == key:
                return s

        # Runtime API fallback
        return self._query_remote_api(key)

    def all(self) -> List[ServerModel]:
        """Return all available servers."""
        return self.load()

    def search(
        self,
        query: str = "",
        category: Optional[str] = None,
        tag: Optional[str] = None,
        runtime: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> List[SearchResult]:
        """Search servers using multi-field weighted scoring and strict filters.
        
        Scoring Weights:
        - Exact Name dominant bonus: 200.0 (ensures exact name match cannot be outranked)
        - Name match: 100 max
        - Tags match: 70 max
        - Tools match: 60 max
        - Description match: 40 max
        - Category match: 30 max
        """
        servers = self.load()
        if self._search_entries is None or len(self._search_entries) != len(servers):
            self._search_entries = [_ServerSearchEntry(s) for s in servers]

        q = (query or "").strip().lower()

        # Check remote fallback catalog if not already in cache
        if q:
            assert self._servers_cache is not None
            for remote_slug, remote_data in _REMOTE_CATALOG_FALLBACK.items():
                if remote_slug not in self._servers_cache:
                    if (
                        q in remote_slug
                        or remote_slug in q
                        or any(q in t.lower() for t in remote_data.get("tags", []))
                        or q in remote_data.get("description", "").lower()
                    ):
                        remote_server = ServerModel.model_validate(remote_data)
                        remote_server._init_search_meta()
                        self._servers_cache[remote_slug] = remote_server
                        if self._search_entries is not None:
                            self._search_entries.append(_ServerSearchEntry(remote_server))

        entries = self._search_entries
        cat_lower = category.lower() if category else None
        tag_lower = tag.lower() if tag else None
        rt_lower = runtime.lower() if runtime else None
        q_tokens = [tok for tok in q.split() if tok]
        q_len = len(q)
        results: List[SearchResult] = []

        for e in entries:
            s = e.server

            # 1. Apply strict filters
            if cat_lower and e.category_lower != cat_lower:
                continue
            if tag_lower and not any(t == tag_lower for t in e.tags_lower):
                continue
            if rt_lower and e.runtime_lower != rt_lower:
                continue

            # If no query string, match everything that passed filters
            if not q:
                results.append(SearchResult.model_construct(server=s, score=1.0, matched_fields=["all"]))
                continue

            score = 0.0
            matched_fields: List[str] = []

            # Field 1: Name match (Weight: 100 + Dominant Exact Name Priority bonus: 200.0)
            is_exact_name = False
            best_name = 0.0

            for nm in e.name_candidates:
                if q == nm:
                    is_exact_name = True
                    best_name = 100.0
                    break
                elif nm.startswith(q) or any(part.startswith(q) for part in e.name_tokens):
                    best_name = max(best_name, 90.0)
                elif q in nm:
                    best_name = max(best_name, 85.0)
                elif nm in q or (q_tokens and any(tok == nm for tok in q_tokens)):
                    best_name = max(best_name, 90.0)
                elif len(e.name_tokens) > 1 and all(tok in q_tokens for tok in e.name_tokens):
                    best_name = max(best_name, 95.0)
                elif q_tokens and any(tok in e.name_tokens for tok in q_tokens if len(tok) >= 3):
                    best_name = max(best_name, 80.0)
                elif best_name < 70.0 and abs(q_len - len(nm)) <= 3:
                    sim = compute_string_similarity(q, nm)
                    if sim >= 70.0:
                        best_name = max(best_name, sim)

            if is_exact_name:
                score += 200.0 + best_name
                matched_fields.append("name")
            elif best_name > 0.0:
                score += (best_name / 100.0) * 100.0
                matched_fields.append("name")

            # Field 2: Tags match (Weight: 70)
            best_tag = 0.0
            matched_tag_name = ""
            for i, tl in enumerate(e.tags_lower):
                if q == tl:
                    best_tag = 100.0
                    matched_tag_name = s.tags[i]
                    break
                elif q in tl:
                    if 80.0 > best_tag:
                        best_tag = 80.0
                        matched_tag_name = s.tags[i]
                elif best_tag < 75.0 and abs(q_len - len(tl)) <= 2:
                    sim = compute_string_similarity(q, tl)
                    if sim >= 75.0 and sim > best_tag:
                        best_tag = sim
                        matched_tag_name = s.tags[i]

            if best_tag > 0.0:
                score += (best_tag / 100.0) * 70.0
                matched_fields.append(f"tag:{matched_tag_name}" if matched_tag_name else "tag")

            # Field 3: Tools match (Weight: 60)
            best_tool = 0.0
            matched_tool_name = ""
            if not is_exact_name:
                for i, tll in enumerate(e.tools_lower):
                    if q == tll:
                        best_tool = 100.0
                        matched_tool_name = s.tools[i]
                        break
                    elif q in tll or (len(q_tokens) > 1 and tll in q_tokens):
                        if 85.0 > best_tool:
                            best_tool = 85.0
                            matched_tool_name = s.tools[i]
                    elif best_tool < 75.0 and len(q_tokens) <= 1 and abs(q_len - len(tll)) <= 2:
                        sim = compute_string_similarity(q, tll)
                        if sim >= 75.0 and sim > best_tool:
                            best_tool = sim
                            matched_tool_name = s.tools[i]

            if best_tool > 0.0:
                score += (best_tool / 100.0) * 60.0
                matched_fields.append(f"tool:{matched_tool_name}" if matched_tool_name else "tool")

            # Field 4: Description match (Weight: 40)
            dl = e.desc_lower
            desc_score = 0.0
            if q in dl:
                desc_score = 100.0
            else:
                if q_tokens:
                    matched_toks = sum(1 for tok in q_tokens if tok in dl)
                    if matched_toks > 0:
                        desc_score = (matched_toks / len(q_tokens)) * 80.0
                if desc_score == 0.0 and q_len >= 4 and len(q_tokens) <= 2:
                    sim = compute_string_similarity(q, dl)
                    if sim >= 70.0:
                        desc_score = sim

            if desc_score > 0.0:
                score += (desc_score / 100.0) * 40.0
                matched_fields.append("description")

            # Field 5: Category match (Weight: 30)
            cl = e.category_lower
            cat_score = 0.0
            if q == cl:
                cat_score = 100.0
            elif q in cl or cl in q:
                cat_score = 80.0
            elif abs(q_len - len(cl)) <= 2:
                sim = compute_string_similarity(q, cl)
                if sim >= 75.0:
                    cat_score = sim

            if cat_score > 0.0:
                score += (cat_score / 100.0) * 30.0
                matched_fields.append("category")

            if score > 0.0:
                results.append(SearchResult.model_construct(server=s, score=round(score, 2), matched_fields=matched_fields))

        # Sort descending by score, deterministic tie-breaking by slug ascending
        results.sort(key=lambda r: (-r.score, r.server.slug))

        if limit is not None and limit >= 0:
            return results[:limit]

        return results
