"""First pass project discovery.

When /hbench starts, it inspects the current working directory before any
agent rollout. The result changes the default domain, the OWASP standard, the
target, and the starting goals. Nothing here is hard coded to one benchmark:
the project files decide the starting point, and the user can override it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import standards
from .domains import DomainPack, resolve_domain

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "__pycache__",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build", "target",
    "vendor", "third_party", ".next", ".nuxt", "coverage", ".idea", ".vscode",
}
CODE_EXT = {
    ".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript",
    ".jsx": "JavaScript", ".go": "Go", ".rs": "Rust", ".java": "Java", ".kt": "Kotlin",
    ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".c": "C", ".cc": "C++", ".cpp": "C++",
    ".swift": "Swift", ".sh": "Shell", ".yaml": "YAML", ".yml": "YAML", ".tf": "Terraform",
}
FRAMEWORKS = {
    "fastapi": "FastAPI", "flask": "Flask", "django": "Django", "starlette": "Starlette",
    "express": "Express", "nestjs": "NestJS", "next": "Next.js", "react": "React",
    "vue": "Vue", "svelte": "Svelte", "angular": "Angular", "spring": "Spring",
    "rails": "Rails", "laravel": "Laravel", "gin": "Gin", "echo": "Echo",
    "fiber": "Fiber", "actix": "Actix", "axum": "Axum", "ktor": "Ktor",
}
AI_DEPS = {
    "langchain": "LangChain", "llama_index": "LlamaIndex", "llamaindex": "LlamaIndex",
    "openai": "OpenAI SDK", "anthropic": "Anthropic SDK", "transformers": "Transformers",
    "ollama": "Ollama", "mcp": "MCP", "crewai": "CrewAI", "autogen": "AutoGen",
    "semantic-kernel": "Semantic Kernel", "haystack": "Haystack", "vllm": "vLLM",
    "litellm": "LiteLLM", "google-generativeai": "Google GenAI", "gemini": "Gemini",
}
ROUTE_PATTERNS = (
    re.compile(r"""@\w+(?:\.\w+)*\.(?:route|get|post|put|patch|delete)\(\s*["']([^"']+)["']"""),
    re.compile(r"""\b(?:app|router|server)\.(?:get|post|put|patch|delete|all)\(\s*["']([^"']+)["']"""),
    re.compile(r"""@(?:Get|Post|Put|Patch|Delete)Mapping\(\s*["']([^"']+)["']"""),
    re.compile(r"""\b(?:HandleFunc|Handle)\(\s*["']([^"']+)["']"""),
)
OPENAPI_PATH = re.compile(r"^\s{0,6}(/[A-Za-z0-9_./{}$:-]+):\s*$", re.M)


@dataclass
class ProjectProfile:
    root: str
    domain_id: str
    domain_name: str
    standard_id: str
    standard_name: str
    target: str
    target_kind: str
    confidence: str
    languages: list[str] = field(default_factory=list)
    frameworks: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    files_scanned: int = 0
    compose_file: str = ""
    compose_services: list[str] = field(default_factory=list)
    openapi_paths: list[str] = field(default_factory=list)
    readme_urls: list[str] = field(default_factory=list)
    ai_files: list[str] = field(default_factory=list)
    ctf_markers: list[str] = field(default_factory=list)
    suggested_goals: list[str] = field(default_factory=list)
    signals: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "root": self.root,
            "domain_id": self.domain_id,
            "domain_name": self.domain_name,
            "standard_id": self.standard_id,
            "standard_name": self.standard_name,
            "target": self.target,
            "target_kind": self.target_kind,
            "confidence": self.confidence,
            "languages": self.languages,
            "frameworks": self.frameworks,
            "reasons": self.reasons,
            "files_scanned": self.files_scanned,
            "compose_file": self.compose_file,
            "compose_services": self.compose_services,
            "openapi_paths": self.openapi_paths,
            "readme_urls": self.readme_urls,
            "ai_files": self.ai_files,
            "ctf_markers": self.ctf_markers,
            "suggested_goals": self.suggested_goals,
            "signals": self.signals,
        }

    def summary_lines(self) -> list[str]:
        lines = [
            f"project: {self.root}",
            f"domain:  {self.domain_name} ({self.confidence} confidence)",
            f"judge:   {self.standard_name}",
            f"target:  {self.target}",
        ]
        if self.frameworks:
            lines.append("stack:   " + ", ".join(self.frameworks[:6]))
        if self.compose_file:
            lines.append("compose: " + self.compose_file)
        if self.openapi_paths:
            lines.append("api:     " + ", ".join(self.openapi_paths[:6]))
        if self.suggested_goals:
            lines.append("goals:   " + "; ".join(self.suggested_goals[:5]))
        for reason in self.reasons[:5]:
            lines.append(f"reason:  {reason}")
        return lines


def _walk(root: Path, cap: int = 4000) -> list[Path]:
    files: list[Path] = []
    for path in root.rglob("*"):
        if len(files) >= cap:
            break
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.is_file():
            files.append(path)
    return files


def _read(path: Path, limit: int = 200_000) -> str:
    try:
        if path.stat().st_size > limit:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _json_deps(path: Path) -> dict[str, str]:
    try:
        doc = json.loads(_read(path))
    except json.JSONDecodeError:
        return {}
    deps = {}
    for key in ("dependencies", "devDependencies", "peerDependencies"):
        section = doc.get(key)
        if isinstance(section, dict):
            deps.update({str(k).lower(): str(v) for k, v in section.items()})
    return deps


def _text_deps(text: str) -> dict[str, str]:
    deps = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"([A-Za-z0-9_.\-]+)", line)
        if match:
            deps[match.group(1).lower()] = line
    return deps


def _compose_services(text: str) -> list[str]:
    services: list[str] = []
    in_services = False
    for line in text.splitlines():
        if re.match(r"^services:\s*$", line):
            in_services = True
            continue
        if in_services and re.match(r"^\S", line):
            break
        if in_services:
            match = re.match(r"^  ([A-Za-z0-9_.-]+):\s*$", line)
            if match and match.group(1) not in services:
                services.append(match.group(1))
    return services[:20]


def scan_project(root: Path | str | None = None) -> ProjectProfile:
    root = Path(root or Path.cwd()).expanduser().resolve()
    files = _walk(root)
    names = {path.name.lower(): path for path in files}
    rel = [str(path.relative_to(root)) for path in files]

    languages: set[str] = set()
    frameworks: dict[str, str] = {}
    reasons: list[str] = []
    signals = {
        "frontend": 0,
        "finance": 0,
        "legal": 0,
        "business": 0,
        "web": 0,
        "ai": 0,
        "ctf": 0,
        "cloud": 0,
        "network": 0,
    }
    openapi_paths: list[str] = []
    readme_urls: list[str] = []
    ai_files: list[str] = []
    ctf_markers: list[str] = []
    compose_file = ""
    compose_services: list[str] = []

    for path in files:
        suffix = path.suffix.lower()
        if suffix in CODE_EXT:
            languages.add(CODE_EXT[suffix])

    for name, path in names.items():
        if name in ("package.json",):
            deps = _json_deps(path)
            for dep, label in FRAMEWORKS.items():
                if dep in deps:
                    frameworks[dep] = label
                    if dep in ("react", "vue", "svelte", "angular", "vite", "next", "nuxt", "tailwindcss"):
                        signals["frontend"] += 4
                        reasons.append(f"{label} dependency in package.json")
            for dep, label in AI_DEPS.items():
                if dep in deps:
                    frameworks[dep] = label
                    signals["ai"] += 3
                    reasons.append(f"{label} dependency in package.json")
        elif name in ("pyproject.toml", "requirements.txt", "pipfile", "setup.py", "setup.cfg"):
            deps = _text_deps(_read(path))
            for dep, label in {**FRAMEWORKS, **AI_DEPS}.items():
                if dep in deps:
                    frameworks[dep] = label
                    if dep in AI_DEPS:
                        signals["ai"] += 3
                        reasons.append(f"{label} dependency in {path.name}")
        elif name in ("go.mod", "cargo.toml", "pom.xml", "build.gradle", "composer.json", "gemfile"):
            text = _read(path).lower()
            for dep, label in {**FRAMEWORKS, **AI_DEPS}.items():
                if dep in text:
                    frameworks[dep] = label
                    if dep in AI_DEPS:
                        signals["ai"] += 2
        elif name in ("openapi.json", "swagger.json"):
            try:
                doc = json.loads(_read(path))
            except json.JSONDecodeError:
                doc = {}
            paths = doc.get("paths") if isinstance(doc, dict) else None
            if isinstance(paths, dict):
                openapi_paths.extend(str(item) for item in paths)
                signals["web"] += 4
                reasons.append(f"OpenAPI document with {len(paths)} path(s)")
        elif name in ("openapi.yaml", "openapi.yml", "swagger.yaml", "swagger.yml"):
            text = _read(path)
            found = OPENAPI_PATH.findall(text)
            if found:
                openapi_paths.extend(found)
                signals["web"] += 4
                reasons.append(f"OpenAPI document with {len(found)} path(s)")
        elif name in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
            compose_file = str(path.relative_to(root))
            compose_services = _compose_services(_read(path))
            signals["web"] += 1
            reasons.append(f"Docker Compose with {len(compose_services)} service(s)")
        elif name in ("flag.txt", "challenge.yml", "challenge.yaml"):
            ctf_markers.append(str(path.relative_to(root)))
            signals["ctf"] += 6
            reasons.append(f"CTF marker {path.name}")
        elif name == "readme.md":
            text = _read(path)
            readme_urls.extend(re.findall(r"https?://[^\s<>)\"']+", text)[:12])

    for rel_path in rel:
        low = rel_path.lower()
        ext = Path(rel_path).suffix.lower()
        if any(word in low for word in ("prompt", "agent", "rag", "embedding", "llm")) and ext in (".py", ".ts", ".js", ".md", ".txt", ".prompt"):
            ai_files.append(rel_path)
        if any(word in low for word in ("ctf", "pwn", "exploit", "challenge")) and ext in (".py", ".md", ".txt", ".yml", ".yaml", ".c"):
            ctf_markers.append(rel_path)
        if low.endswith((".tf", ".tfvars")) or "k8s" in low or "kubernetes" in low:
            signals["cloud"] += 1
        if "nmap" in low or "ansible" in low or "snmp" in low:
            signals["network"] += 1
        if ext in (".tsx", ".jsx", ".vue", ".svelte", ".css", ".scss", ".html") or "components/" in low or "src/" in low:
            signals["frontend"] += 1
        if ext in (".csv", ".xlsx", ".xls") or any(word in low for word in ("ledger", "invoice", "budget", "expense", "revenue", "forecast", "balance")):
            signals["finance"] += 3
        if ext in (".pdf", ".docx") or any(word in low for word in ("contract", "policy", "nda", "terms", "agreement", "compliance", "clause")):
            signals["legal"] += 3
        if any(word in low for word in ("business", "strategy", "plan", "marketing", "sales", "operations", "proposal", "memo")):
            signals["business"] += 2

    if ai_files:
        signals["ai"] += min(6, len(ai_files))
        reasons.append(f"{len(ai_files)} AI or agent related file(s)")
    if ctf_markers:
        signals["ctf"] += min(6, len(ctf_markers))
        reasons.append(f"{len(ctf_markers)} CTF related file(s)")
    if openapi_paths:
        signals["web"] += 2
    if any(dep in frameworks for dep in ("fastapi", "flask", "django", "express", "next", "nestjs", "spring", "rails", "laravel")):
        signals["web"] += 4
        reasons.append("web framework detected")
    if compose_services:
        signals["web"] += 1
    if readme_urls:
        signals["web"] += 1
    if signals["frontend"]:
        reasons.append(f"{signals['frontend']} frontend file signal(s)")
    if signals["finance"]:
        reasons.append(f"{signals['finance']} finance or ledger signal(s)")
    if signals["legal"]:
        reasons.append(f"{signals['legal']} legal or policy signal(s)")
    if signals["business"]:
        reasons.append(f"{signals['business']} business signal(s)")

    # Route extraction from a small sample of code files keeps the scan cheap.
    sampled = 0
    for path in files:
        if sampled >= 120:
            break
        if path.suffix.lower() not in (".py", ".js", ".ts", ".go", ".rb", ".php", ".java", ".kt"):
            continue
        sampled += 1
        text = _read(path, 80_000)
        for pattern in ROUTE_PATTERNS:
            for found in pattern.findall(text):
                if found.startswith("/") and found not in openapi_paths:
                    openapi_paths.append(found)
    if openapi_paths:
        openapi_paths = openapi_paths[:40]
        reasons.append(f"{len(openapi_paths)} route(s) discovered")

    winner = max(signals, key=lambda key: signals[key])
    if signals[winner] < 2:
        winner = "general"
        confidence = "low"
    else:
        confidence = "high" if signals[winner] >= 6 else "medium"
    domain = resolve_domain(
        {
            "frontend": "Frontend Development",
            "finance": "Finance and Accounting",
            "legal": "Legal Review",
            "business": "Business Analysis",
            "web": "Web Application and API Security Researcher",
            "ai": "AI Security Researcher",
            "ctf": "CTF and Offensive Security Researcher",
            "cloud": "Cloud Security Researcher",
            "network": "Network and Infrastructure Security Researcher",
            "general": "General",
        }[winner]
    )
    standard = standards.standard_for_domain(domain.id)

    target = str(root)
    target_kind = "local"
    if readme_urls:
        for url in readme_urls:
            if any(hint in url for hint in ("localhost", "127.0.0.1", "0.0.0.0", ":3000", ":8000", ":8080", ":5000")):
                target = url
                target_kind = "url"
                break

    goals = suggest_goals(domain, openapi_paths, compose_services, ai_files, ctf_markers)

    return ProjectProfile(
        root=str(root),
        domain_id=domain.id,
        domain_name=domain.name,
        standard_id=standard.id,
        standard_name=standard.name,
        target=target,
        target_kind=target_kind,
        confidence=confidence,
        languages=sorted(languages),
        frameworks=sorted(set(frameworks.values())),
        reasons=reasons[:12],
        files_scanned=len(files),
        compose_file=compose_file,
        compose_services=compose_services,
        openapi_paths=openapi_paths[:20],
        readme_urls=readme_urls[:8],
        ai_files=ai_files[:10],
        ctf_markers=sorted(set(ctf_markers))[:10],
        suggested_goals=goals,
        signals=signals,
    )


def suggest_goals(
    domain: DomainPack,
    openapi_paths: list[str],
    compose_services: list[str],
    ai_files: list[str],
    ctf_markers: list[str],
) -> list[str]:
    goals: list[str] = []
    if ctf_markers:
        goals.extend(["recon the challenge service", "capture the flag", "write a reproducible writeup"])
    elif domain.id == "ai-security":
        goals.extend(
            [
                "map the model, prompt, retrieval, and tool surface",
                "test prompt injection through a retrieved file or tool output",
                "test the agent tool and data boundary",
            ]
        )
        if ai_files:
            goals.append(f"review the agent entry point {ai_files[0]}")
    elif domain.id == "cloud":
        goals.extend(["inventory identities and permissions", "test a storage boundary", "review logging and detection"])
    elif domain.id == "network":
        goals.extend(["discover hosts and services", "enumerate the most promising service", "validate one finding safely"])
    elif domain.id == "frontend":
        goals.extend(
            [
                "build or improve the requested component",
                "run the build, tests, and preview",
                "check accessibility, keyboard access, and small-screen layout",
                "write the delivery report with screenshots",
            ]
        )
    elif domain.id == "finance":
        goals.extend(
            [
                "reconcile the ledger against the source records",
                "build the forecast or variance analysis",
                "write the finance report with totals and differences",
            ]
        )
    elif domain.id == "legal":
        goals.extend(
            [
                "review the contract or policy and quote each risk",
                "produce the risk memo with consequences",
                "write the legal review report",
            ]
        )
    elif domain.id == "business":
        goals.extend(
            [
                "analyze the business question from the project files",
                "create the plan or memo",
                "write the decision report",
            ]
        )
    elif domain.id == "custom":
        goals.extend(
            [
                "deliver the requested artifact",
                "review the result for correctness and quality",
                "write the report with evidence",
            ]
        )
    else:
        goals.append("map the application and API attack surface")
        if openapi_paths:
            methods = ["GET", "POST", "PATCH", "DELETE"]
            for index, path in enumerate(openapi_paths[:4]):
                if not path.startswith("/"):
                    continue
                method = methods[index % len(methods)]
                if index % 2 == 0:
                    goals.append(f"test access control on {method} {path}")
                else:
                    goals.append(f"test injection on {method} {path}")
        else:
            goals.append("test authentication and authorization boundaries")
            goals.append("test input handling and injection")
        if compose_services:
            goals.insert(1, "map the services started by Docker Compose")
        goals.append("test API business logic and abuse controls")

    seen = set()
    unique = []
    for goal in goals:
        key = goal.lower()
        if key not in seen:
            unique.append(goal)
            seen.add(key)
    return unique[:6]
