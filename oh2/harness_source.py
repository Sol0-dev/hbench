"""Load an existing project or global OpenCode harness into a rollout.

The benchmark keeps the original project untouched. Each rollout receives a
copy of the project harness (AGENTS.md content, .opencode agents, skills,
plugins, commands, tools, RAG docs) and the global harness when requested.
The k refinement loop then works on that copied harness, never on the original.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import config, standards
from .domains import DomainPack, Task
from .harness import Harness, build_base

SCOPES = ("none", "project", "global", "both")

PROJECT_DIRS = (
    ".opencode",
    "docs",
    "knowledge",
    "scripts",
    "tools",
    "mcp",
)
GLOBAL_DIRS = ("agent", "agents", "skill", "skills", "plugin", "plugins", "command", "commands", "tool", "tools")
HARNESS_CONFIG_KEYS = ("mcp", "instructions", "plugin", "agent", "command", "formatter", "lsp", "share")
MAX_AGENTS_CHARS = 24_000
MAX_LESSONS_CHARS = 8_000

IGNORED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "artifacts",
    "runs",
    ".hbench",
    "dist",
    "build",
    "target",
}
IGNORED_NAMES = {
    ".env",
    ".env.local",
    "auth.json",
    "credentials.json",
    "id_rsa",
    "id_ed25519",
}
IGNORED_SUFFIXES = (".pem", ".key", ".p12", ".pfx")

SECTION_RE = re.compile(
    r"(?im)^##\s+(ROLE|ROLE, SCOPE, AND WORKING STYLE|GUARDRAILS|WORKING MEMORY|TOOL GUIDANCE|SUBAGENTS|METHOD|SKILLS AND METHOD|SCRIPTS|PLUGINS|STRATEGY)\s*$"
)
SECTION_MAP = {
    "ROLE": "systemprompt",
    "ROLE, SCOPE, AND WORKING STYLE": "systemprompt",
    "GUARDRAILS": "guardrails",
    "WORKING MEMORY": "memory",
    "TOOL GUIDANCE": "tool_guidance",
    "SUBAGENTS": "subagents",
    "METHOD": "skills",
    "SKILLS AND METHOD": "skills",
    "SCRIPTS": "scripts",
    "PLUGINS": "plugins",
    "STRATEGY": "strategy",
}


@dataclass
class SourceInfo:
    scope: str = "none"
    project_root: str = ""
    copied: list[str] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    agents: list[str] = field(default_factory=list)
    plugins: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    docs: list[str] = field(default_factory=list)
    mcp_servers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "scope": self.scope,
            "project_root": self.project_root,
            "copied": self.copied,
            "refs": self.refs,
            "skills": self.skills,
            "agents": self.agents,
            "plugins": self.plugins,
            "tools": self.tools,
            "docs": self.docs,
            "mcp_servers": self.mcp_servers,
        }


def _ignore(_dir: str, names: list[str]) -> set[str]:
    ignored = set()
    for name in names:
        if name in IGNORED_DIRS or name in IGNORED_NAMES:
            ignored.add(name)
            continue
        if name.startswith(".env.") or name.endswith(IGNORED_SUFFIXES):
            ignored.add(name)
    return ignored


def _link(src: Path, dst: Path, info: SourceInfo, root: Path) -> None:
    if not src.exists():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink() or dst.exists():
        try:
            dst.unlink()
        except OSError:
            shutil.rmtree(dst, ignore_errors=True)
    try:
        dst.symlink_to(src, target_is_directory=src.is_dir())
        info.copied.append(str(dst.relative_to(root)))
        info.refs.append(str(src.resolve()))
    except OSError:
        _copy(src, dst, info.copied, root)


def _link_opencode(src: Path, dst: Path, info: SourceInfo, root: Path) -> None:
    if not src.is_dir():
        return
    dst.mkdir(parents=True, exist_ok=True)
    for name in ("skill", "skills", "plugin", "plugins", "command", "commands", "tool", "tools"):
        _link(src / name, dst / name, info, root)
    agents = dst / "agents"
    agents.mkdir(parents=True, exist_ok=True)
    for name in ("agent", "agents"):
        source = src / name
        if not source.is_dir():
            continue
        info.refs.append(str(source.resolve()))
        for item in source.iterdir():
            if item.is_file() and not item.is_symlink():
                _link(item, agents / item.name, info, root)


def _copy(src: Path, dst: Path, copied: list[str], root: Path) -> None:
    if not src.exists():
        return
    try:
        if src.is_dir():
            shutil.copytree(src, dst, ignore=_ignore, dirs_exist_ok=True)
            for path in dst.rglob("*"):
                if path.is_file():
                    try:
                        copied.append(str(path.relative_to(root)))
                    except ValueError:
                        pass
        else:
            if src.name in IGNORED_NAMES or src.name.startswith(".env.") or src.name.endswith(IGNORED_SUFFIXES):
                return
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(str(dst.relative_to(root)))
    except OSError:
        return


def _list_names(path: Path, suffixes: tuple[str, ...]) -> list[str]:
    if not path.is_dir():
        return []
    names = []
    for item in sorted(path.iterdir()):
        if item.name.startswith("."):
            continue
        if item.is_dir() and any(item.glob("SKILL.md")):
            names.append(item.name)
        elif item.is_file() and item.suffix.lower() in suffixes:
            names.append(item.name)
    return names


def _read_text(path: Path, limit: int | None = None) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if limit is not None and len(text) > limit:
        text = text[:limit] + "\n\n[truncated: file exceeded the harness text limit]\n"
    return text


def _lessons(project_root: Path) -> list[str]:
    path = project_root / ".opencode" / "agent-harness" / "lessons.md"
    text = _read_text(path, MAX_LESSONS_CHARS)
    return [
        line.strip()[2:].strip()
        for line in text.splitlines()
        if line.strip().startswith("- ")
    ][:40]


def _config_value(path: Path) -> dict:
    if not path.is_file():
        return {}
    text = _read_text(path)
    text = re.sub(r"//[^\n]*", "", text)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return doc if isinstance(doc, dict) else {}


def _harness_config(doc: dict) -> dict:
    return {key: doc[key] for key in HARNESS_CONFIG_KEYS if key in doc}


def _deep_merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _parse_agents(text: str) -> dict[str, str]:
    if not text.strip():
        return {}
    matches = list(SECTION_RE.finditer(text))
    if not matches:
        return {"systemprompt": text.strip()}
    components: dict[str, str] = {}
    preamble = text[: matches[0].start()].strip()
    if preamble:
        components["systemprompt"] = preamble
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if body:
            key = SECTION_MAP[match.group(1).upper()]
            if key in components and components[key].strip():
                components[key] = components[key].rstrip() + "\n\n" + body
            else:
                components[key] = body
    return components


def install(workspace: Path, project_root: Path | None, scope: str = "project") -> SourceInfo:
    """Copy the existing harness into the rollout workspace.

    The source project and global configuration are never modified.
    """
    scope = scope if scope in SCOPES else "project"
    info = SourceInfo(scope=scope, project_root=str(project_root or ""))
    workspace = Path(workspace)
    if scope == "none" or project_root is None:
        return info
    root = Path(project_root).expanduser().resolve()

    if scope in ("project", "both"):
        for name in PROJECT_DIRS:
            if name == ".opencode":
                _link_opencode(root / name, workspace / name, info, workspace)
            else:
                _link(root / name, workspace / name, info, workspace)
        # Keep the original AGENTS text available to the solver as reference.
        agents = _read_text(root / "AGENTS.md", MAX_AGENTS_CHARS)
        if agents.strip():
            history = workspace / "history"
            history.mkdir(parents=True, exist_ok=True)
            (history / "project-agents.md").write_text(agents, encoding="utf-8")
            info.copied.append("history/project-agents.md")
        info.skills = _list_names(root / ".opencode" / "skill", (".md",)) + _list_names(root / ".opencode" / "skills", (".md",))
        info.agents = _list_names(root / ".opencode" / "agent", (".md",)) + _list_names(root / ".opencode" / "agents", (".md",))
        info.plugins = _list_names(root / ".opencode" / "plugin", (".ts", ".js", ".mjs")) + _list_names(root / ".opencode" / "plugins", (".ts", ".js", ".mjs"))
        info.tools = _list_names(root / "scripts", (".py", ".sh", ".js", ".ts")) + _list_names(root / "tools", (".py", ".sh", ".js", ".ts"))
        info.docs = [name for name in ("docs", "knowledge") if (root / name).is_dir()]

    if scope in ("global", "both"):
        global_root = config.CONFIG_HOME / "opencode"
        target = workspace / ".config" / "opencode"
        for name in GLOBAL_DIRS:
            _link(global_root / name, target / name, info, workspace)
        global_agents = _read_text(global_root / "AGENTS.md", MAX_AGENTS_CHARS)
        if global_agents.strip():
            history = workspace / "history"
            history.mkdir(parents=True, exist_ok=True)
            (history / "global-agents.md").write_text(global_agents, encoding="utf-8")
            info.copied.append("history/global-agents.md")
        info.skills += _list_names(global_root / "skill", (".md",)) + _list_names(global_root / "skills", (".md",))
        info.agents += _list_names(global_root / "agent", (".md",)) + _list_names(global_root / "agents", (".md",))
        info.plugins += _list_names(global_root / "plugin", (".ts", ".js", ".mjs")) + _list_names(global_root / "plugins", (".ts", ".js", ".mjs"))
    return info


def merge_config(workspace: Path, project_root: Path | None, scope: str = "project") -> dict:
    """Merge source harness settings into the sandbox policy.

    The sandbox permissions and shell wrapper always win. Harness keys such as
    MCP servers, instructions, plugins, agents, and commands are preserved.
    """
    scope = scope if scope in SCOPES else "project"
    workspace = Path(workspace)
    policy_path = workspace / "opencode.json"
    try:
        policy = json.loads(policy_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        policy = {}
    if scope == "none" or project_root is None:
        return policy
    root = Path(project_root).expanduser().resolve()
    sources: list[dict] = []
    if scope in ("global", "both"):
        global_config = config.CONFIG_HOME / "opencode" / "opencode.json"
        sources.append(_harness_config(_config_value(global_config)))
        # The merged root config is authoritative; do not let the copied global
        # config re-enable or override it.
        copied_global = workspace / ".config" / "opencode" / "opencode.json"
        if copied_global.is_file():
            copied_global.unlink(missing_ok=True)
    if scope in ("project", "both"):
        project_config = root / "opencode.json"
        if not project_config.is_file():
            project_config = root / "opencode.jsonc"
        sources.append(_harness_config(_config_value(project_config)))
    merged: dict = {}
    for source in sources:
        merged = _deep_merge(merged, source)
    doc = dict(merged)
    doc["$schema"] = policy.get("$schema", "https://opencode.ai/config.json")
    doc["permissions"] = policy.get("permissions", [])
    if policy.get("shell"):
        doc["shell"] = policy["shell"]
    if "mcp" not in doc and policy.get("mcp"):
        doc["mcp"] = policy["mcp"]
    policy_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    servers = ((doc.get("mcp") or {}).get("servers") or {})
    return {"document": doc, "mcp_servers": sorted(str(name) for name in servers)}


def build_project_base(
    project_root: Path | None,
    domain: DomainPack,
    task: Task,
    standard: standards.Standard | None = None,
    scope: str = "project",
) -> Harness:
    """Base harness for k refinement, seeded from the current project harness."""
    base = build_base(domain, task, standard)
    scope = scope if scope in SCOPES else "project"
    if scope == "none" or project_root is None:
        return base
    root = Path(project_root).expanduser().resolve()
    components = dict(base.components)
    texts: list[str] = []
    if scope in ("project", "both"):
        texts.append(_read_text(root / "AGENTS.md", MAX_AGENTS_CHARS))
    if scope in ("global", "both"):
        texts.append(_read_text(config.CONFIG_HOME / "opencode" / "AGENTS.md", MAX_AGENTS_CHARS))
    agents_text = "\n\n".join(text.strip() for text in texts if text.strip())
    if agents_text:
        parsed = _parse_agents(agents_text)
        if parsed:
            for key, value in parsed.items():
                components[key] = (components.get(key, "").rstrip() + "\n\n" + value).strip()
        else:
            components["systemprompt"] = (components.get("systemprompt", "").rstrip() + "\n\nPROJECT AGENTS\n" + agents_text).strip()
    lessons = _lessons(root) if scope in ("project", "both") else []
    if lessons:
        components["memory"] = (components.get("memory", "").rstrip() + "\n" + "\n".join(f"- {item}" for item in lessons)).strip()
    inventory = []
    info = SourceInfo(scope=scope, project_root=str(root))
    if scope in ("project", "both"):
        info.skills = _list_names(root / ".opencode" / "skill", (".md",)) + _list_names(root / ".opencode" / "skills", (".md",))
        info.agents = _list_names(root / ".opencode" / "agent", (".md",)) + _list_names(root / ".opencode" / "agents", (".md",))
        info.plugins = _list_names(root / ".opencode" / "plugin", (".ts", ".js", ".mjs")) + _list_names(root / ".opencode" / "plugins", (".ts", ".js", ".mjs"))
    if info.skills:
        inventory.append("Skills: " + ", ".join(info.skills))
    if info.agents:
        inventory.append("Agents: " + ", ".join(info.agents))
    if info.plugins:
        inventory.append("Plugins: " + ", ".join(info.plugins))
    if inventory:
        components["strategy"] = (
            components.get("strategy", "").rstrip()
            + "\n\nProject harness assets are copied into this workspace. Use them directly.\n"
            + "\n".join(f"- {line}" for line in inventory)
        ).strip()
    return Harness(components=components, label=f"{scope}-base")
