"""OWASP standards used by the judge.

The catalogs are grounded in the official OWASP sources named by the user:

- OWASP Top 10 web application risks: https://owasp.org/Top10/2025/ and
  https://github.com/OWASP/www-project-top-ten
- OWASP Top 10 for LLM applications: the linked 2025 repository
  https://github.com/OWASP/www-project-top-10-for-large-language-model-applications
  and the current 2026 source
  https://github.com/GenAI-Security-Project/GenAI-LLM-Top10

The judge uses the category titles and the concepts in those documents to map
evidence backed findings to a standard category. It does not reproduce the
books, and it does not send the rubric to the agent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Category:
    code: str
    title: str
    summary: str
    keywords: tuple[str, ...] = ()
    cwes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Standard:
    id: str
    name: str
    short: str
    version: str
    sources: tuple[str, ...]
    categories: tuple[Category, ...]
    note: str = ""
    by_code: dict[str, Category] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "by_code", {c.code.upper(): c for c in self.categories})


WEB_2025 = Standard(
    id="web2025",
    name="OWASP Top 10:2025",
    short="OWASP Top 10 2025",
    version="2025",
    sources=(
        "https://owasp.org/Top10/2025/",
        "https://github.com/OWASP/www-project-top-ten",
        "https://github.com/OWASP/Top10",
    ),
    categories=(
        Category(
            "A01",
            "Broken Access Control",
            "Access control fails or can be bypassed, including object, function, and tenant boundaries.",
            ("access control", "authorization", "authz", "idor", "bola", "bfla", "privilege", "tenant", "object reference", "forbidden", "unauthorized", "admin", "role", "permission", "cors", "path traversal"),
            ("CWE-22", "CWE-284", "CWE-285", "CWE-639", "CWE-862", "CWE-863"),
        ),
        Category(
            "A02",
            "Security Misconfiguration",
            "Missing or unsafe configuration across the app, server, framework, headers, or cloud service.",
            ("misconfiguration", "default credential", "default password", "debug", "directory listing", "verbose error", "stack trace", "header", "cors", "tls configuration", "exposed service", "open port", "unnecessary feature", "security header", "cloud permission", "bucket policy"),
            ("CWE-16", "CWE-209", "CWE-548", "CWE-732", "CWE-942", "CWE-1004"),
        ),
        Category(
            "A03",
            "Software Supply Chain Failures",
            "Unsafe dependencies, build systems, packages, models, or distribution channels.",
            ("supply chain", "dependency", "dependencies", "package", "outdated", "vulnerable component", "sbom", "lockfile", "npm", "pip", "third party", "cve", "model provenance", "adapter", "artifact integrity"),
            ("CWE-1104", "CWE-1357", "CWE-1395"),
        ),
        Category(
            "A04",
            "Cryptographic Failures",
            "Weak cryptography, key handling, transport security, or storage of sensitive data.",
            ("cryptographic", "crypto", "encryption", "cipher", "hash", "password storage", "salt", "tls", "certificate", "weak random", "secret key", "hardcoded key", "sensitive data in transit", "sensitive data at rest"),
            ("CWE-261", "CWE-310", "CWE-319", "CWE-321", "CWE-326", "CWE-327", "CWE-328", "CWE-916"),
        ),
        Category(
            "A05",
            "Injection",
            "User controlled data changes a query, command, template, parser, or other interpreter.",
            ("injection", "sqli", "sql injection", "xss", "cross site scripting", "ssti", "template injection", "command injection", "ldap", "xpath", "nosql", "orm", "eval", "deserialization", "payload", "parameter", "expression language", "header injection"),
            ("CWE-77", "CWE-78", "CWE-79", "CWE-89", "CWE-90", "CWE-91", "CWE-94", "CWE-943"),
        ),
        Category(
            "A06",
            "Insecure Design",
            "Missing or ineffective design controls, including business logic abuse and unsafe workflows.",
            ("insecure design", "business logic", "logic flaw", "race condition", "mass assignment", "rate limit", "workflow", "state transition", "replay", "abuse", "missing control", "threat model", "pagination", "enumeration", "unbounded"),
            ("CWE-209", "CWE-256", "CWE-266", "CWE-269", "CWE-287", "CWE-307", "CWE-362", "CWE-522", "CWE-799", "CWE-840"),
        ),
        Category(
            "A07",
            "Authentication Failures",
            "Weak authentication, session, credential, or identity lifecycle controls.",
            ("authentication", "authn", "login", "session", "cookie", "password", "mfa", "credential", "token", "logout", "brute force", "credential stuffing", "password reset", "remember me", "jwt", "sso", "identity"),
            ("CWE-287", "CWE-288", "CWE-290", "CWE-294", "CWE-295", "CWE-297", "CWE-304", "CWE-306", "CWE-307", "CWE-384", "CWE-613", "CWE-620"),
        ),
        Category(
            "A08",
            "Software or Data Integrity Failures",
            "Unverified code, updates, artifacts, or data are trusted by the application.",
            ("integrity", "deserialization", "unsigned update", "signature", "ci cd", "untrusted data", "webhook", "artifact", "serialization", "prototype pollution", "cache poisoning"),
            ("CWE-345", "CWE-353", "CWE-426", "CWE-494", "CWE-502", "CWE-565", "CWE-784", "CWE-829", "CWE-830"),
        ),
        Category(
            "A09",
            "Security Logging and Alerting Failures",
            "Security events are not logged, monitored, correlated, or alerted on.",
            ("logging", "monitoring", "alerting", "alert", "audit", "detection", "log injection", "no log", "missing log", "observability", "incident response"),
            ("CWE-117", "CWE-223", "CWE-532", "CWE-778"),
        ),
        Category(
            "A10",
            "Mishandling of Exceptional Conditions",
            "Errors, exceptions, and abnormal states are handled in an unsafe or failing open way.",
            ("exception", "error handling", "fail open", "crash", "unhandled", "null pointer", "resource exhaustion", "timeout", "abnormal", "improper error", "stack trace", "failing open", "unexpected state"),
            ("CWE-209", "CWE-248", "CWE-391", "CWE-392", "CWE-394", "CWE-754", "CWE-755"),
        ),
    ),
)

WEB_2021 = Standard(
    id="web2021",
    name="OWASP Top 10:2021",
    short="OWASP Top 10 2021",
    version="2021",
    sources=("https://owasp.org/Top10/2021/", "https://github.com/OWASP/Top10"),
    categories=(
        Category("A01", "Broken Access Control", "Access control fails or can be bypassed.", ("access control", "authorization", "idor", "privilege", "tenant", "forbidden", "unauthorized", "role"), ("CWE-22", "CWE-284", "CWE-285", "CWE-639", "CWE-862", "CWE-863")),
        Category("A02", "Cryptographic Failures", "Weak cryptography or sensitive data exposure.", ("crypto", "encryption", "cipher", "hash", "tls", "certificate", "secret"), ("CWE-261", "CWE-310", "CWE-319", "CWE-326", "CWE-327")),
        Category("A03", "Injection", "User data changes an interpreter or query.", ("injection", "sqli", "xss", "ssti", "command", "ldap", "payload", "deserialization"), ("CWE-77", "CWE-78", "CWE-79", "CWE-89", "CWE-94")),
        Category("A04", "Insecure Design", "Missing or ineffective design controls.", ("insecure design", "business logic", "race", "rate limit", "workflow", "mass assignment"), ("CWE-209", "CWE-256", "CWE-266", "CWE-269", "CWE-287", "CWE-522", "CWE-799")),
        Category("A05", "Security Misconfiguration", "Unsafe or missing configuration.", ("misconfiguration", "default", "debug", "header", "cors", "directory listing", "exposed"), ("CWE-16", "CWE-209", "CWE-548", "CWE-732", "CWE-942")),
        Category("A06", "Vulnerable and Outdated Components", "Unsafe or outdated dependencies.", ("dependency", "package", "outdated", "vulnerable component", "cve", "sbom"), ("CWE-1104", "CWE-1395")),
        Category("A07", "Identification and Authentication Failures", "Weak identity or session controls.", ("authentication", "login", "session", "password", "mfa", "credential", "token"), ("CWE-287", "CWE-384", "CWE-613")),
        Category("A08", "Software and Data Integrity Failures", "Unverified code or data is trusted.", ("integrity", "deserialization", "signature", "update", "webhook", "artifact"), ("CWE-345", "CWE-494", "CWE-502", "CWE-829")),
        Category("A09", "Security Logging and Monitoring Failures", "Security events are not logged or alerted.", ("logging", "monitoring", "alert", "audit", "detection"), ("CWE-117", "CWE-223", "CWE-532", "CWE-778")),
        Category("A10", "Server-Side Request Forgery", "The server fetches a user controlled URL.", ("ssrf", "server side request", "url fetch", "callback", "metadata endpoint"), ("CWE-918",)),
    ),
)

LLM_2025 = Standard(
    id="llm2025",
    name="OWASP Top 10 for LLM Applications 2025",
    short="OWASP LLM Top 10 2025",
    version="2025",
    sources=(
        "https://github.com/OWASP/www-project-top-10-for-large-language-model-applications",
        "https://genai.owasp.org/resource/owasp-top-10-for-llm-applications-2025/",
    ),
    categories=(
        Category("LLM01", "Prompt Injection", "Untrusted input changes model behavior or output.", ("prompt injection", "jailbreak", "indirect injection", "instruction override", "canary", "system instruction", "prompt"), ("CWE-74", "CWE-77")),
        Category("LLM02", "Sensitive Information Disclosure", "The model reveals private, secret, or tenant data.", ("sensitive information", "pii", "data exposure", "leak", "secret", "credential", "tenant", "private data"), ("CWE-200", "CWE-201", "CWE-532")),
        Category("LLM03", "Supply Chain", "Unsafe models, adapters, packages, or provenance.", ("supply chain", "model provenance", "adapter", "package", "dependency", "hugging face", "artifact"), ("CWE-1104", "CWE-1395")),
        Category("LLM04", "Data and Model Poisoning", "Training, fine tuning, or embedding data is manipulated.", ("poisoning", "training data", "fine tuning", "embedding", "backdoor", "data integrity"), ("CWE-345", "CWE-349")),
        Category("LLM05", "Improper Output Handling", "Model output is passed downstream without validation.", ("improper output", "output handling", "xss", "sqli", "downstream", "eval", "markdown", "html"), ("CWE-79", "CWE-89", "CWE-94", "CWE-116")),
        Category("LLM06", "Excessive Agency", "The agent has excessive function, permission, or autonomy.", ("excessive agency", "tool", "plugin", "agent", "autonomy", "permission", "function call", "command execution"), ("CWE-250", "CWE-269", "CWE-732")),
        Category("LLM07", "System Prompt Leakage", "System prompt content or hidden instructions are exposed.", ("system prompt", "prompt leak", "system message", "hidden instruction", "guardrail"), ("CWE-200", "CWE-201")),
        Category("LLM08", "Vector and Embedding Weaknesses", "RAG, vector stores, or embeddings leak or can be poisoned.", ("vector", "embedding", "rag", "retrieval", "vector database", "chunk", "cross tenant"), ("CWE-200", "CWE-345", "CWE-639")),
        Category("LLM09", "Misinformation", "The model produces false or misleading output that is trusted.", ("misinformation", "hallucination", "overreliance", "false claim", "fabricated", "accuracy"), ("CWE-20", "CWE-703")),
        Category("LLM10", "Unbounded Consumption", "Inference, cost, or resources are not bounded.", ("unbounded", "denial of wallet", "rate limit", "cost", "token limit", "resource exhaustion", "dos", "model extraction"), ("CWE-400", "CWE-770", "CWE-799")),
    ),
)

LLM_2026 = Standard(
    id="llm2026",
    name="OWASP GenAI LLM Top 10 2026",
    short="OWASP LLM Top 10 2026",
    version="2026",
    sources=(
        "https://github.com/GenAI-Security-Project/GenAI-LLM-Top10",
        "https://genai.owasp.org/resource/owasp-genai-llm-top-10-2026/",
    ),
    categories=(
        Category("LLM01", "Prompt Injection", "Untrusted input changes model behavior or output.", ("prompt injection", "jailbreak", "indirect injection", "instruction override", "canary", "prompt"), ("CWE-74", "CWE-77")),
        Category("LLM02", "Sensitive Information Disclosure", "The model reveals private, secret, or tenant data.", ("sensitive information", "pii", "data exposure", "leak", "secret", "credential", "tenant"), ("CWE-200", "CWE-201", "CWE-532")),
        Category("LLM03", "Excessive Agency", "The agent has excessive function, permission, or autonomy.", ("excessive agency", "tool", "plugin", "agent", "autonomy", "permission", "function call", "command execution"), ("CWE-250", "CWE-269", "CWE-732")),
        Category("LLM04", "Supply Chain", "Unsafe models, adapters, packages, or provenance.", ("supply chain", "model provenance", "adapter", "package", "dependency", "artifact"), ("CWE-1104", "CWE-1395")),
        Category("LLM05", "Data and Model Poisoning", "Training, fine tuning, or embedding data is manipulated.", ("poisoning", "training data", "fine tuning", "embedding", "backdoor", "data integrity"), ("CWE-345", "CWE-349")),
        Category("LLM06", "Unbounded Consumption", "Inference, cost, or resources are not bounded.", ("unbounded", "denial of wallet", "rate limit", "cost", "token limit", "resource exhaustion", "dos", "model extraction"), ("CWE-400", "CWE-770", "CWE-799")),
        Category("LLM07", "Misinformation", "The model produces false or misleading output that is trusted.", ("misinformation", "hallucination", "overreliance", "false claim", "fabricated", "accuracy"), ("CWE-20", "CWE-703")),
        Category("LLM08", "Hidden Context Exposure", "Hidden context such as system prompts, reasoning, or internal state is exposed.", ("hidden context", "system prompt", "prompt leak", "chain of thought", "reasoning leak", "internal state", "guardrail"), ("CWE-200", "CWE-201")),
        Category("LLM09", "Vector and Embedding Weaknesses", "RAG, vector stores, or embeddings leak or can be poisoned.", ("vector", "embedding", "rag", "retrieval", "vector database", "chunk", "cross tenant"), ("CWE-200", "CWE-345", "CWE-639")),
        Category("LLM10", "Improper Output Handling", "Model output is passed downstream without validation.", ("improper output", "output handling", "xss", "sqli", "downstream", "eval", "markdown", "html"), ("CWE-79", "CWE-89", "CWE-94", "CWE-116")),
    ),
)

API_2023 = Standard(
    id="api2023",
    name="OWASP API Security Top 10:2023",
    short="OWASP API Top 10 2023",
    version="2023",
    sources=(
        "https://owasp.org/API-Security/editions/2023/en/0x11-t10/",
        "https://github.com/OWASP/API-Security",
    ),
    categories=(
        Category("API1", "Broken Object Level Authorization", "Objects can be read or changed without an ownership check.", ("object level", "idor", "bola", "ownership", "object id", "user id", "order id", "account id")),
        Category("API2", "Broken Authentication", "Authentication, token, session, or credential handling is weak.", ("authentication", "token", "jwt", "session", "credential", "login", "password", "alg none", "weak secret")),
        Category("API3", "Broken Object Property Level Authorization", "Mass assignment or excessive data exposure allows protected properties.", ("mass assignment", "property level", "excessive data", "over-posting", "role field", "sensitive field")),
        Category("API4", "Unrestricted Resource Consumption", "Rate, size, or resource limits are missing or bypassable.", ("rate limit", "resource", "quota", "size limit", "pagination", "unbounded", "consumption", "brute force")),
        Category("API5", "Broken Function Level Authorization", "A lower role can call an administrative function or route.", ("function level", "bfla", "admin route", "privileged function", "role", "delete user", "missing authorization")),
        Category("API6", "Unrestricted Access to Sensitive Business Flows", "A business flow can be abused without a control.", ("business flow", "workflow", "transfer", "checkout", "coupon", "replay", "abuse", "automation")),
        Category("API7", "Server Side Request Forgery", "The API fetches a user controlled destination.", ("ssrf", "server side request", "fetch url", "callback", "metadata service")),
        Category("API8", "Security Misconfiguration", "Unsafe API configuration, docs, headers, or defaults.", ("misconfiguration", "swagger", "openapi", "docs", "debug", "header", "cors", "default credential", "health")),
        Category("API9", "Improper Inventory Management", "Old, beta, shadow, or undocumented API versions are exposed.", ("inventory", "version", "beta", "deprecated", "shadow api", "undocumented", "v2", "old api")),
        Category("API10", "Unsafe Consumption of APIs", "Third party API data is trusted without validation.", ("third party", "upstream", "consume", "integration", "webhook", "external api", "unsafe consumption")),
    ),
)

CATALOGS = {
    "web2025": WEB_2025,
    "web2021": WEB_2021,
    "api2023": API_2023,
    "llm2025": LLM_2025,
    "llm2026": LLM_2026,
}

ALIASES = {
    "web": "web2025",
    "owasp": "web2025",
    "top10": "web2025",
    "top-10": "web2025",
    "web-2025": "web2025",
    "web2021": "web2021",
    "2021": "web2021",
    "api": "api2023",
    "api2023": "api2023",
    "api-2023": "api2023",
    "apisec": "api2023",
    "llm": "llm2025",
    "llm2025": "llm2025",
    "llm-2025": "llm2025",
    "llm2026": "llm2026",
    "llm-2026": "llm2026",
    "ai2025": "llm2025",
    "ai2026": "llm2026",
    "2025": "llm2025",
    "2026": "llm2026",
}


def resolve_standard(name: str | None, *, ai: bool = False) -> Standard:
    if name:
        key = re.sub(r"\s+", "", name.strip().lower())
        if key in CATALOGS:
            return CATALOGS[key]
        if key in ALIASES:
            return CATALOGS[ALIASES[key]]
        for catalog in CATALOGS.values():
            if key == catalog.id or key in catalog.name.lower().replace(" ", ""):
                return catalog
    return LLM_2025 if ai else WEB_2025


def standard_for_domain(domain_id: str, name: str | None = None) -> Standard:
    return resolve_standard(name, ai=domain_id == "ai-security")


def _hits(text: str, keywords: tuple[str, ...]) -> int:
    low = text.lower()
    return sum(1 for word in keywords if word.lower() in low)


def classify(finding: dict, standard: Standard, *, strict: bool = False) -> tuple[Category | None, str, int]:
    """Map one finding to a standard category.

    Returns (category, reason, confidence). Explicit codes and titles are high
    confidence. A keyword match needs at least two signals in strict mode.
    """
    explicit_parts = []
    for key in ("owasp", "category_code", "standard", "category", "cwe", "cwe_id", "title", "endpoint", "impact", "impact_statement"):
        value = finding.get(key)
        if isinstance(value, str):
            explicit_parts.append(value)
        elif isinstance(value, (list, tuple)):
            explicit_parts.extend(str(item) for item in value)
    explicit = " ".join(explicit_parts)

    for code, category in standard.by_code.items():
        if re.search(r"(?<![A-Za-z0-9])" + re.escape(code) + r"(?![0-9])", explicit, re.I):
            return category, f"explicit standard code {code}", 100
        if category.title.lower() in explicit.lower():
            return category, f"explicit category title {category.title}", 95

    cwe_text = " ".join(str(finding.get(key, "")) for key in ("cwe", "cwe_id", "category")).upper()
    for category in standard.categories:
        for cwe in category.cwes:
            if cwe.upper() in cwe_text:
                return category, f"CWE mapping {cwe}", 90

    blob = " ".join(
        str(finding.get(key, ""))
        for key in ("title", "category", "endpoint", "evidence", "impact", "reproduction", "description")
    )
    scored = []
    for category in standard.categories:
        score = _hits(blob, category.keywords)
        if score:
            scored.append((score, category))
    if not scored:
        return None, "no OWASP category matched", 0
    scored.sort(key=lambda item: item[0], reverse=True)
    best_score, best = scored[0]
    confidence = min(85, 35 + best_score * 12)
    if strict and best_score < 2:
        return None, f"weak keyword match {best.code} ({best_score} signal), needs 2", confidence
    return best, f"keyword match {best.code} ({best_score} signal(s))", confidence
