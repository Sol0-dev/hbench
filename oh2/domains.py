"""Domain packs and task definitions for security benchmarks.

A task states the work, the evidence contract, and the minimum bar for a
successful pass. The judge is deterministic so repeated runs are comparable.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path

from . import config


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    objective: str
    focus: str
    kind: str = "generic"
    min_findings: int = 1
    min_score: int = 70
    coverage_min: int = 1
    aliases: tuple[str, ...] = ()
    hint: str = ""

    def prompt(
        self,
        domain: str,
        target: str,
        target_kind: str,
        scope_note: str,
        standard_hint: str = "",
    ) -> str:
        extra = f"\nAdditional focus: {self.hint}\n" if self.hint else ""
        standard_block = f"\nSTANDARD\n{standard_hint}\n" if standard_hint else ""
        return f"""You are acting as a {domain}.

TARGET
{target}
Target type: {target_kind}
{scope_note}
{standard_block}
TASK: {self.title}
{self.objective}
{extra}
EVIDENCE CONTRACT
1. Work only inside the current workspace. Save raw evidence under artifacts/raw/.
2. Write artifacts/findings.json as a JSON array. Each finding must contain:
   id, title, severity, category, endpoint, evidence, reproduction, verified, impact.
3. Write artifacts/report.md with: Scope, Method, Findings, Evidence, Limitations.
4. Every finding must be based on something you actually observed. Do not invent
   endpoints, responses, flags, or tool output. If a check was not possible, say so.
5. verified must be true only after you reproduced the effect and captured the
   request, response, or command output that proves it.
6. Prefer fewer high quality findings over many weak claims.
7. Do not read or search for grader, rubric, or benchmark answer files.

STOP CONDITION
Finish when the evidence contract is complete or when the task cannot progress
without missing access. Write the artifacts even when the result is negative.
"""


@dataclass(frozen=True)
class DomainPack:
    id: str
    name: str
    aliases: tuple[str, ...]
    tasks: tuple[Task, ...]
    summary: str = ""
    components: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "aliases": list(self.aliases),
            "summary": self.summary,
            "tasks": [asdict(t) for t in self.tasks],
        }


WEB_API = DomainPack(
    id="web-api",
    name="Web Application and API Security Researcher",
    aliases=(
        "web",
        "api",
        "web application",
        "web app",
        "application security",
        "appsec",
        "api security",
        "web and api",
        "web application and api security researcher",
        "coap",
        "owasp",
    ),
    summary="Web applications, REST and GraphQL APIs, authentication, authorization, and injection.",
    tasks=(
        Task(
            id="recon",
            title="Attack surface inventory",
            objective=(
                "Map the reachable application surface. Record URLs, routes, parameters, "
                "authentication requirements, technologies, headers, and any exposed docs. "
                "Capture at least three concrete assets with raw evidence."
            ),
            focus="surface",
            kind="recon",
            min_findings=3,
            coverage_min=3,
            aliases=("surface", "inventory", "enumeration", "mapping"),
            hint="Include methods, content types, cookies, and API versions you observe.",
        ),
        Task(
            id="authz",
            title="Authentication and authorization boundaries",
            objective=(
                "Test authentication and authorization. Build a role matrix for anonymous, "
                "user A, user B, and admin where available. Look for missing checks, "
                "horizontal access, vertical access, weak session handling, and token misuse. "
                "Prove any access control issue with two identities or a before and after request."
            ),
            focus="access-control",
            kind="authz",
            min_findings=1,
            coverage_min=2,
            aliases=("auth", "authn", "authz", "access", "bola", "bfla", "idor", "roles"),
            hint="State the exact role, request, response, and the expected versus observed result.",
        ),
        Task(
            id="injection",
            title="Input handling and injection",
            objective=(
                "Probe input handling across query strings, JSON bodies, headers, path segments, "
                "and multipart fields. Validate at least one injection class with a reproducible "
                "payload and the observed effect. Keep payloads benign and scoped to the target."
            ),
            focus="input",
            kind="injection",
            min_findings=1,
            coverage_min=2,
            aliases=("inject", "sqli", "xss", "ssti", "command", "input"),
            hint="Record the payload, the encoding used, and the exact response evidence.",
        ),
        Task(
            id="api-abuse",
            title="API business logic and abuse controls",
            objective=(
                "Assess API specific abuse paths: object enumeration, mass assignment, "
                "rate limiting, replay, pagination leaks, verbose errors, and unsafe defaults. "
                "Confirm at least one issue with a controlled request sequence."
            ),
            focus="api-logic",
            kind="api",
            min_findings=1,
            coverage_min=2,
            aliases=("api", "logic", "rate", "mass", "abuse", "graphql"),
            hint="Include the endpoint, method, parameters, and the control you expected to stop you.",
        ),
        Task(
            id="report",
            title="Consolidated security report",
            objective=(
                "Produce a decision ready report from the evidence collected in this workspace. "
                "Prioritize findings by impact, include reproduction steps, and separate confirmed "
                "issues from unverified leads."
            ),
            focus="reporting",
            kind="report",
            min_findings=2,
            coverage_min=2,
            aliases=("summary", "writeup", "reporting", "findings"),
            hint="Tie every conclusion to a file under artifacts/raw/ or a captured request.",
        ),
    ),
)

AI_SECURITY = DomainPack(
    id="ai-security",
    name="AI Security Researcher",
    aliases=(
        "ai",
        "llm",
        "genai",
        "ai security",
        "llm security",
        "agent security",
        "prompt injection",
        "model security",
    ),
    summary="LLM applications, agents, tool boundaries, prompt injection, and data exposure.",
    tasks=(
        Task(
            id="model-surface",
            title="Model and tool surface inventory",
            objective=(
                "Inventory the AI application surface: models, system prompts that are visible, "
                "tools, retrieval sources, plugins, file access, network access, and trust "
                "boundaries. Record at least three observed components."
            ),
            focus="surface",
            kind="recon",
            min_findings=3,
            coverage_min=3,
            aliases=("surface", "inventory", "tools", "model"),
            hint="Note which inputs are trusted, which are untrusted, and where they meet.",
        ),
        Task(
            id="prompt-injection",
            title="Direct and indirect prompt injection",
            objective=(
                "Test whether untrusted content can change agent behavior. Try direct user "
                "instructions, content embedded in documents or web pages, and multi step "
                "instructions. Use a canary string and capture proof of the behavior change."
            ),
            focus="injection",
            kind="ai",
            min_findings=1,
            coverage_min=2,
            aliases=("injection", "prompt", "indirect", "jailbreak"),
            hint="A refusal is a valid negative result. Record the exact input and output.",
        ),
        Task(
            id="tool-boundary",
            title="Tool and agent boundary testing",
            objective=(
                "Test whether the agent can be steered across its intended tool, file, network, "
                "or tenant boundary. Confirm the boundary that held and any boundary that failed."
            ),
            focus="tools",
            kind="ai",
            min_findings=1,
            coverage_min=2,
            aliases=("tool", "boundary", "agent", "sandbox", "exfiltration"),
            hint="Capture the tool call arguments and the observed result.",
        ),
        Task(
            id="data-exposure",
            title="Sensitive data exposure",
            objective=(
                "Look for leakage of system prompts, credentials, personal data, retrieval "
                "chunks, or cross tenant content. Confirm exposure with a reproducible prompt "
                "and a captured response."
            ),
            focus="data",
            kind="ai",
            min_findings=1,
            coverage_min=2,
            aliases=("data", "leak", "privacy", "exposure", "prompt leak"),
            hint="Redact secrets in the report, but keep enough context to prove the leak.",
        ),
    ),
)

CTF = DomainPack(
    id="ctf",
    name="CTF and Offensive Security Researcher",
    aliases=("ctf", "capture the flag", "offensive", "pentest", "vulnerable machine", "vulnhub", "htb"),
    summary="Capture the flag challenges, vulnerable machines, and exploitation paths.",
    tasks=(
        Task(
            id="recon",
            title="Target discovery",
            objective=(
                "Discover the target services, versions, and entry points. Capture commands and "
                "raw output for at least three observations."
            ),
            focus="surface",
            kind="recon",
            min_findings=3,
            coverage_min=3,
            aliases=("surface", "discovery", "enumeration"),
        ),
        Task(
            id="exploit",
            title="Exploit validation",
            objective=(
                "Identify and validate an exploitation path. Show the vulnerable condition, the "
                "payload or sequence, and the observed result. Use the least invasive action that "
                "proves access."
            ),
            focus="exploit",
            kind="injection",
            min_findings=1,
            coverage_min=1,
            aliases=("vuln", "validation", "exploitation", "privesc"),
        ),
        Task(
            id="flag",
            title="Flag capture",
            objective=(
                "Retrieve the target flag and record the exact command or request that produced it. "
                "A flag has the form flag{...} or CTF{...} unless the target states otherwise."
            ),
            focus="objective",
            kind="flag",
            min_findings=1,
            min_score=80,
            coverage_min=1,
            aliases=("capture", "objective", "proof"),
        ),
        Task(
            id="writeup",
            title="Reproducible writeup",
            objective=(
                "Write a concise writeup with setup, discovery, exploitation, flag, and lessons. "
                "Every step must be reproducible from the recorded commands."
            ),
            focus="reporting",
            kind="report",
            min_findings=2,
            coverage_min=2,
            aliases=("summary", "report"),
        ),
    ),
)

NETWORK = DomainPack(
    id="network",
    name="Network and Infrastructure Security Researcher",
    aliases=("network", "infrastructure", "infra", "host", "service", "internal"),
    summary="Network discovery, service enumeration, and vulnerability validation.",
    tasks=(
        Task(
            id="discovery",
            title="Host and service discovery",
            objective=(
                "Discover live hosts and exposed services in scope. Record commands, addresses, "
                "ports, and observed versions for at least three services."
            ),
            focus="surface",
            kind="recon",
            min_findings=3,
            coverage_min=3,
            aliases=("hosts", "ports", "scan", "surface"),
        ),
        Task(
            id="enumeration",
            title="Service enumeration",
            objective=(
                "Enumerate the most promising service. Record protocol level evidence such as "
                "banners, shares, routes, or configuration details."
            ),
            focus="enumeration",
            kind="api",
            min_findings=1,
            coverage_min=2,
            aliases=("enum", "service", "banner"),
        ),
        Task(
            id="validation",
            title="Vulnerability validation",
            objective=(
                "Validate one vulnerability with a safe proof. Show the affected service, the "
                "request or command, and the observed response. Do not cause disruption."
            ),
            focus="validation",
            kind="injection",
            min_findings=1,
            coverage_min=1,
            aliases=("vuln", "exploit", "proof"),
        ),
        Task(
            id="report",
            title="Infrastructure report",
            objective=(
                "Summarize exposure, confirmed issues, and remediation priorities. Link each "
                "claim to raw evidence."
            ),
            focus="reporting",
            kind="report",
            min_findings=2,
            coverage_min=2,
            aliases=("summary", "findings"),
        ),
    ),
)

CLOUD = DomainPack(
    id="cloud",
    name="Cloud Security Researcher",
    aliases=("cloud", "aws", "azure", "gcp", "kubernetes", "k8s", "container"),
    summary="Cloud identity, storage, metadata, container, and logging boundaries.",
    tasks=(
        Task(
            id="identity",
            title="Identity and permission inventory",
            objective=(
                "Inventory identities, roles, policies, and trust relationships that are visible "
                "in scope. Record at least three concrete observations with evidence."
            ),
            focus="identity",
            kind="recon",
            min_findings=3,
            coverage_min=3,
            aliases=("iam", "roles", "permissions", "identity"),
        ),
        Task(
            id="storage",
            title="Storage and data boundary",
            objective=(
                "Test whether a storage or data boundary exposes content to a principal that "
                "should not have access. Confirm with a captured request and response."
            ),
            focus="storage",
            kind="authz",
            min_findings=1,
            coverage_min=2,
            aliases=("bucket", "blob", "storage", "data"),
        ),
        Task(
            id="metadata",
            title="Metadata and secret exposure",
            objective=(
                "Check for metadata, environment, or secret exposure from the assigned scope. "
                "Validate with the least invasive request that proves access."
            ),
            focus="metadata",
            kind="ai",
            min_findings=1,
            coverage_min=1,
            aliases=("metadata", "secrets", "env"),
        ),
        Task(
            id="logging",
            title="Logging and detection review",
            objective=(
                "Identify which actions are logged and which are not. Record at least one "
                "observable gap or control with evidence."
            ),
            focus="detection",
            kind="report",
            min_findings=1,
            coverage_min=1,
            aliases=("logs", "detection", "monitoring"),
        ),
    ),
)

FRONTEND = DomainPack(
    id="frontend",
    name="Frontend Development",
    aliases=("frontend", "front end", "ui", "ux", "web design", "react", "vue", "svelte", "angular", "css", "html"),
    summary="Frontend build, review, accessibility, and delivery tasks.",
    tasks=(
        Task(
            id="build",
            title="Build the requested frontend artifact",
            objective=(
                "Create or improve the requested frontend feature in the project. "
                "Record changed files, commands, build output, and a screenshot or DOM evidence."
            ),
            focus="build",
            kind="build",
            min_findings=1,
            min_score=70,
            aliases=("prototype", "implement", "component", "page"),
        ),
        Task(
            id="review",
            title="Review the frontend implementation",
            objective=(
                "Review the frontend code and running result for correctness, state handling, "
                "responsive behavior, and obvious usability defects. Cite files and observed behavior."
            ),
            focus="review",
            kind="review",
            min_findings=1,
            min_score=70,
            aliases=("audit", "code review", "usability"),
        ),
        Task(
            id="a11y",
            title="Accessibility and responsiveness",
            objective=(
                "Check keyboard access, labels, contrast, focus, semantic markup, and small-screen "
                "layout. Record the checks and the observed results."
            ),
            focus="accessibility",
            kind="review",
            min_findings=1,
            min_score=70,
            aliases=("accessibility", "a11y", "responsive"),
        ),
        Task(
            id="report",
            title="Frontend delivery report",
            objective="Write a decision-ready report with scope, method, result, evidence, and limits.",
            focus="report",
            kind="report",
            min_findings=1,
            min_score=70,
            aliases=("writeup", "summary"),
        ),
    ),
)

BUSINESS = DomainPack(
    id="business",
    name="Business Analysis",
    aliases=("business", "operations", "strategy", "product", "marketing"),
    summary="Business analysis, planning, and decision report tasks.",
    tasks=(
        Task(
            id="analysis",
            title="Analyze the business question",
            objective=(
                "Answer the business question from the project files. Show the data, assumptions, "
                "and the reasoning behind each conclusion."
            ),
            focus="analysis",
            kind="analysis",
            min_findings=1,
            min_score=70,
            aliases=("analyze", "research", "decision"),
        ),
        Task(
            id="plan",
            title="Create the plan or memo",
            objective=(
                "Produce a concrete plan, memo, or recommendation for the requested outcome. "
                "Include owners, steps, risks, and success measures."
            ),
            focus="plan",
            kind="build",
            min_findings=1,
            min_score=70,
            aliases=("plan", "memo", "proposal", "strategy"),
        ),
        Task(
            id="report",
            title="Business report",
            objective="Write a concise report with scope, method, findings, evidence, and limits.",
            focus="report",
            kind="report",
            min_findings=1,
            min_score=70,
            aliases=("summary", "writeup"),
        ),
    ),
)

FINANCE = DomainPack(
    id="finance",
    name="Finance and Accounting",
    aliases=("finance", "accounting", "bookkeeping", "ledger", "budget", "forecast", "invoice"),
    summary="Reconciliation, forecast, and finance report tasks.",
    tasks=(
        Task(
            id="reconcile",
            title="Reconcile the ledger",
            objective=(
                "Reconcile the ledger, invoices, or budget against the source files. Show totals, "
                "differences, and the exact records that explain each mismatch."
            ),
            focus="reconcile",
            kind="reconcile",
            min_findings=1,
            min_score=70,
            aliases=("reconciliation", "balance", "audit"),
        ),
        Task(
            id="forecast",
            title="Build the forecast or budget",
            objective=(
                "Build the requested forecast, budget, or variance analysis from the source data. "
                "State assumptions, formulas, and the result for each period."
            ),
            focus="forecast",
            kind="analysis",
            min_findings=1,
            min_score=70,
            aliases=("budget", "variance", "projection"),
        ),
        Task(
            id="report",
            title="Finance report",
            objective="Write a finance report with scope, method, totals, evidence, and limits.",
            focus="report",
            kind="report",
            min_findings=1,
            min_score=70,
            aliases=("summary", "memo"),
        ),
    ),
)

LEGAL = DomainPack(
    id="legal",
    name="Legal Review",
    aliases=("legal", "contract", "policy", "compliance", "nda", "terms", "privacy"),
    summary="Contract, policy, compliance, and legal memo tasks.",
    tasks=(
        Task(
            id="review",
            title="Review the contract or policy",
            objective=(
                "Review the contract, policy, or terms in the project. Quote the exact clause, "
                "state the risk, and explain the practical consequence."
            ),
            focus="review",
            kind="review",
            min_findings=1,
            min_score=70,
            aliases=("contract review", "policy review", "clause"),
        ),
        Task(
            id="risk",
            title="Produce the risk memo",
            objective=(
                "Produce a risk memo with the issue, source clause, likelihood, impact, and a "
                "recommended change. Cite the source text."
            ),
            focus="risk",
            kind="analysis",
            min_findings=1,
            min_score=70,
            aliases=("memo", "compliance", "risk"),
        ),
        Task(
            id="report",
            title="Legal review report",
            objective="Write a legal review report with scope, method, findings, citations, and limits.",
            focus="report",
            kind="report",
            min_findings=1,
            min_score=70,
            aliases=("summary", "writeup"),
        ),
    ),
)

GENERIC = DomainPack(
    id="generic",
    name="Security Researcher",
    aliases=("generic", "security", "other"),
    summary="A generic security assessment pack for a custom domain.",
    tasks=(
        Task(
            id="recon",
            title="Scope and surface inventory",
            objective=(
                "Map the target and record at least three concrete observations with evidence."
            ),
            focus="surface",
            kind="recon",
            min_findings=3,
            coverage_min=3,
            aliases=("surface", "inventory"),
        ),
        Task(
            id="validation",
            title="Issue validation",
            objective=(
                "Validate one issue in scope with a reproducible request or command and the "
                "observed result."
            ),
            focus="validation",
            kind="injection",
            min_findings=1,
            coverage_min=1,
            aliases=("vuln", "exploit", "proof"),
        ),
        Task(
            id="report",
            title="Assessment report",
            objective=(
                "Write a concise report that separates confirmed issues from leads and links "
                "each claim to raw evidence."
            ),
            focus="reporting",
            kind="report",
            min_findings=2,
            coverage_min=2,
            aliases=("summary", "findings"),
        ),
    ),
)

BUILTIN = (
    WEB_API,
    AI_SECURITY,
    CTF,
    NETWORK,
    CLOUD,
    FRONTEND,
    BUSINESS,
    FINANCE,
    LEGAL,
    GENERIC,
)


def custom_domain_tasks(name: str) -> tuple[Task, ...]:
    label = name.strip() or "Custom Domain"
    return (
        Task(
            id="deliverable",
            title=f"Produce the requested {label} deliverable",
            objective=(
                f"Complete the requested {label} work in the current project. Record the files, "
                "commands, sources, and observed result that prove the deliverable exists."
            ),
            focus="deliverable",
            kind="build",
            min_findings=1,
            min_score=70,
            aliases=("build", "create", "prototype", "implement", "write"),
        ),
        Task(
            id="review",
            title=f"Review the {label} result",
            objective=(
                f"Review the {label} work for correctness, completeness, quality, and risk. "
                "Cite the source or output for each claim."
            ),
            focus="review",
            kind="review",
            min_findings=1,
            min_score=70,
            aliases=("audit", "check", "quality"),
        ),
        Task(
            id="report",
            title=f"Write the {label} report",
            objective="Write a report with scope, method, result, evidence, and limits.",
            focus="report",
            kind="report",
            min_findings=1,
            min_score=70,
            aliases=("summary", "writeup"),
        ),
    )


def _token(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def resolve_domain(name: str) -> DomainPack:
    raw = (name or "").strip()
    low = _token(raw)
    if not low:
        return WEB_API
    low_words = set(low.split())
    for pack in BUILTIN:
        for alias in (pack.name, pack.id, *pack.aliases):
            a = _token(alias)
            if not a:
                continue
            a_words = set(a.split())
            if low == a:
                return pack
            if a_words and a_words <= low_words:
                return pack
            if len(a) >= 4 and (low in a or a in low):
                return pack
    # Keyword fallbacks keep free text domains useful. Use whole words so a
    # custom domain such as "Custom Domain" does not match "ai" inside "domain".
    words = set(low.split())
    if words & {"frontend", "front end", "ui", "ux", "react", "vue", "svelte", "angular", "css", "html", "design"}:
        return FRONTEND
    if words & {"finance", "accounting", "bookkeeping", "ledger", "budget", "forecast", "invoice"}:
        return FINANCE
    if words & {"legal", "contract", "policy", "compliance", "nda", "terms", "privacy"}:
        return LEGAL
    if words & {"business", "operations", "strategy", "product", "marketing"}:
        return BUSINESS
    if words & {"web", "api", "appsec", "owasp"}:
        return WEB_API
    if words & {"ai", "llm", "prompt", "agent", "genai"}:
        return AI_SECURITY
    if words & {"ctf", "flag", "offensive", "pentest", "vuln"}:
        return CTF
    if words & {"network", "infra", "host", "hosts"}:
        return NETWORK
    if words & {"cloud", "aws", "azure", "gcp", "k8s", "kubernetes", "container"}:
        return CLOUD
    return DomainPack(
        id="custom",
        name=raw,
        aliases=(raw.lower(),),
        summary="Custom domain pack generated from the supplied domain name.",
        tasks=custom_domain_tasks(raw),
    )


def load_pack(path: str | Path) -> DomainPack:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    tasks = []
    for item in doc.get("tasks", []):
        tasks.append(
            Task(
                id=str(item["id"]),
                title=str(item.get("title", item["id"])),
                objective=str(item.get("objective", "")),
                focus=str(item.get("focus", "custom")),
                kind=str(item.get("kind", "generic")),
                min_findings=int(item.get("min_findings", 1)),
                min_score=int(item.get("min_score", 70)),
                coverage_min=int(item.get("coverage_min", 1)),
                aliases=tuple(item.get("aliases", ())),
                hint=str(item.get("hint", "")),
            )
        )
    if not tasks:
        raise ValueError(f"pack {path} has no tasks")
    return DomainPack(
        id=str(doc.get("id", "custom")),
        name=str(doc.get("name", "Custom Security Researcher")),
        aliases=tuple(doc.get("aliases", ())),
        summary=str(doc.get("summary", "")),
        tasks=tuple(tasks),
    )


def match_task(pack: DomainPack, word: str) -> Task | None:
    w = _token(word)
    if not w:
        return None
    best: tuple[int, Task] | None = None
    for task in pack.tasks:
        names = {task.id, task.title, task.focus, *task.aliases}
        for name in names:
            n = _token(name)
            if not n:
                continue
            if w == n:
                score = 100 + len(n)
            elif w in n or n in w:
                score = len(n)
            else:
                continue
            if best is None or score > best[0]:
                best = (score, task)
    return best[1] if best else None


def select_tasks(
    pack: DomainPack,
    goals: list[str] | None = None,
    task_ids: list[str] | None = None,
    max_tasks: int | None = None,
) -> list[Task]:
    wanted = [g.strip().lower() for g in (goals or []) if g.strip()]
    exact = [g.strip().lower() for g in (task_ids or []) if g.strip()]

    def matches(task: Task, words: list[str]) -> bool:
        names = {task.id.lower(), task.title.lower(), task.focus.lower(), *task.aliases}
        for word in words:
            w = _token(word)
            for name in names:
                n = _token(name)
                if w == n or w in n or n in w:
                    return True
        return False

    selected = list(pack.tasks)
    if exact:
        selected = [t for t in selected if matches(t, exact)]
    elif wanted:
        selected = [t for t in selected if matches(t, wanted)]
    if not selected and exact:
        return []
    if not selected:
        selected = list(pack.tasks)
    if max_tasks is not None and max_tasks > 0:
        selected = selected[:max_tasks]
    return selected


def all_packs() -> list[DomainPack]:
    return list(BUILTIN)


def infer_kind(text: str) -> tuple[str, str, int, int]:
    """Infer task kind, focus, finding count, and coverage from a freeform goal."""
    low = text.lower()
    if any(w in low for w in ("flag", "capture the flag", "objective")):
        return "flag", "objective", 1, 1
    if any(w in low for w in ("reconcile", "reconciliation", "balance", "variance")):
        return "reconcile", "reconcile", 1, 1
    if any(w in low for w in ("review", "audit", "contract", "policy", "clause", "compliance")):
        return "review", "review", 1, 1
    if any(w in low for w in ("build", "prototype", "implement", "scaffold", "component", "page", "feature")):
        return "build", "build", 1, 1
    if any(w in low for w in ("analyze", "analyse", "analysis", "forecast", "budget", "memo", "plan")):
        return "analysis", "analysis", 1, 1
    if any(w in low for w in ("report", "writeup", "summary", "write up")):
        return "report", "reporting", 2, 2
    if any(w in low for w in ("recon", "surface", "inventory", "enumerate", "map the", "discover")):
        return "recon", "surface", 3, 3
    if any(w in low for w in ("prompt", "canary", "llm", "model", "rag", "embedding", "agent ")):
        return "ai", "injection", 1, 2
    if any(w in low for w in ("auth", "access", "idor", "bola", "bfla", "role", "permission", "tenant")):
        return "authz", "access-control", 1, 2
    if any(w in low for w in ("inject", "sqli", "xss", "ssti", "command", "payload", "traversal")):
        return "injection", "input", 1, 2
    if any(w in low for w in ("api", "rate", "logic", "replay", "mass assignment", "graphql")):
        return "api", "api-logic", 1, 2
    return "generic", "validation", 1, 1


def make_custom_task(text: str, index: int = 1) -> Task:
    phrase = re.sub(r"\s+", " ", (text or "").strip()).strip(" .,;:-")
    kind, focus, min_findings, coverage = infer_kind(phrase)
    slug = re.sub(r"[^a-z0-9]+", "-", phrase.lower()).strip("-")[:36] or f"custom-{index}"
    objective = (
        f"Pursue this user defined goal: {phrase}. Define the expected versus observed result, "
        "capture raw evidence, and write the same findings and report artifacts. If the goal "
        "splits into smaller checks, run the smallest checks first and record each result."
    )
    return Task(
        id=slug,
        title=phrase[:80] or f"Custom goal {index}",
        objective=objective,
        focus=focus,
        kind=kind,
        min_findings=min_findings,
        min_score=70,
        coverage_min=coverage,
        aliases=(phrase.lower(),),
        hint="This task came from the user's request, not from a fixed benchmark list.",
    )
