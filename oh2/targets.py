"""Target preparation for web apps, APIs, CTFs, and lab machines.

A target can be a local path, a GitHub repository, a running URL, or a lab
identifier. Repository targets are cloned and inspected. Docker Compose can be
started only when the caller passes --up. Public hosts require an explicit
authorization acknowledgement; private, loopback, and known practice ranges do
not.
"""

from __future__ import annotations

import ipaddress
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

PRACTICE_HINTS = (
    "localhost",
    "127.",
    "0.0.0.0",
    "::1",
    ".local",
    ".test",
    ".internal",
    ".lab",
    "ctf",
    "hackthebox",
    "htb",
    "tryhackme",
    "thm",
    "portswigger",
    "owasp",
    "vulnhub",
    "dvwa",
    "juice-shop",
    "juiceshop",
    "webgoat",
    "crapi",
    "coap",
)

COMPOSE_NAMES = (
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
)


@dataclass
class TargetInfo:
    raw: str
    kind: str
    resolved: str
    host: str = ""
    local_path: str = ""
    compose_dir: str = ""
    compose_file: str = ""
    started: bool = False
    authorized: bool = False
    blocked: bool = False
    notes: list[str] = field(default_factory=list)
    scope_note: str = ""
    log_path: str = ""

    def to_dict(self) -> dict:
        return {
            "raw": self.raw,
            "kind": self.kind,
            "resolved": self.resolved,
            "host": self.host,
            "local_path": self.local_path,
            "compose_dir": self.compose_dir,
            "compose_file": self.compose_file,
            "started": self.started,
            "authorized": self.authorized,
            "blocked": self.blocked,
            "notes": list(self.notes),
            "scope_note": self.scope_note,
            "log_path": self.log_path,
        }


def _is_lab_host(host: str) -> bool:
    h = (host or "").lower().strip(".")
    if h in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        pass
    if h.endswith((".local", ".localhost", ".test", ".internal", ".lab")):
        return True
    for suffix in (
        "hackthebox.com",
        "tryhackme.com",
        "portswigger.net",
        "owasp.org",
        "vulnhub.com",
    ):
        if h == suffix or h.endswith("." + suffix):
            return True
    return False


def _run(argv: list[str], cwd: Path | None, timeout: int, log: Path) -> tuple[int, str]:
    log.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        text = (proc.stdout or "") + (proc.stderr or "")
        log.write_text(text, encoding="utf-8")
        return proc.returncode, text
    except subprocess.TimeoutExpired as exc:
        text = f"timeout after {timeout}s\n{exc.stdout or ''}\n{exc.stderr or ''}"
        log.write_text(text, encoding="utf-8")
        return 124, text
    except OSError as exc:
        log.write_text(str(exc), encoding="utf-8")
        return 127, str(exc)


def _find_compose(root: Path) -> tuple[Path, Path] | tuple[None, None]:
    for name in COMPOSE_NAMES:
        candidate = root / name
        if candidate.is_file():
            return root, candidate
    for depth in (1, 2):
        for directory in sorted(p for p in root.glob("/".join(["*"] * depth)) if p.is_dir()):
            for name in COMPOSE_NAMES:
                candidate = directory / name
                if candidate.is_file():
                    return directory, candidate
    return None, None


def resolve_target(
    raw: str,
    run_dir: Path,
    *,
    up: bool = False,
    authorized: bool = False,
    timeout: int = 600,
) -> TargetInfo:
    text = (raw or "").strip()
    target_dir = Path(run_dir) / "target"
    target_dir.mkdir(parents=True, exist_ok=True)
    logs = Path(run_dir) / "logs"
    logs.mkdir(parents=True, exist_ok=True)

    if not text:
        info = TargetInfo(
            raw="local://fixture",
            kind="local",
            resolved="local://fixture",
            authorized=True,
            notes=["No target supplied, using the safe local fixture."],
        )
        info.scope_note = "Test only the named target. No external network actions."
        return info

    low = text.lower()
    repo_match = re.search(r"github\.com[/:]([\w.-]+)/([\w.-]+)", text)
    git_url = low.startswith("git@") or low.endswith(".git")
    if repo_match or git_url:
        owner = repo_match.group(1) if repo_match else ""
        repo = (repo_match.group(2) if repo_match else "").removesuffix(".git")
        clone_dir = target_dir / "repo"
        if clone_dir.exists() and any(clone_dir.iterdir()):
            code, out = 0, "existing checkout"
        else:
            if shutil.which("git") is None:
                code, out = 127, "git is not installed"
            else:
                url = text if text.startswith(("http://", "https://", "git@")) else f"https://github.com/{owner}/{repo}"
                code, out = _run(
                    ["git", "clone", "--depth", "1", url, str(clone_dir)],
                    cwd=target_dir,
                    timeout=timeout,
                    log=logs / "target-clone.log",
                )
        info = TargetInfo(
            raw=text,
            kind="repo",
            resolved=str(clone_dir),
            local_path=str(clone_dir),
            authorized=True,
            notes=[],
        )
        if code != 0:
            info.notes.append(f"Clone failed with exit code {code}. See logs/target-clone.log.")
            info.blocked = True
        else:
            compose_dir, compose_file = _find_compose(clone_dir)
            if compose_file is not None:
                info.compose_dir = str(compose_dir)
                info.compose_file = str(compose_file)
                info.notes.append(f"Found Docker Compose setup at {compose_file}.")
                if up:
                    started, message = start_compose(
                        Path(compose_dir), timeout=timeout, log_path=logs / "target-compose.log"
                    )
                    info.started = started
                    info.notes.append(message)
            readme = clone_dir / "README.md"
            if readme.is_file():
                first = readme.read_text(encoding="utf-8", errors="replace").strip().splitlines()
                summary = " ".join(line.strip() for line in first[:6] if line.strip())
                if summary:
                    info.notes.append(f"README: {summary[:400]}")
        info.scope_note = "Repository checkout. Test only services you start locally from this repository."
        return info

    if text.startswith("lab://"):
        info = TargetInfo(
            raw=text,
            kind="lab",
            resolved=text,
            host=text[len("lab://") :],
            authorized=True,
            notes=["Lab identifier target. Supply a reachable URL or local path for live checks."],
        )
        info.scope_note = "Lab scope. Use only the machine or challenge named by the user."
        return info

    parsed = urlparse(text if "://" in text else f"https://{text}")
    if parsed.scheme in ("http", "https") and parsed.netloc:
        host = parsed.hostname or parsed.netloc
        lab = _is_lab_host(host)
        info = TargetInfo(
            raw=text,
            kind="url",
            resolved=text,
            host=host,
            authorized=authorized or lab,
        )
        if not info.authorized:
            info.blocked = True
            info.notes.append(
                "Public host blocked by the scope gate. Re-run with authorized=true after you "
                "confirm written permission or challenge rules."
            )
            info.scope_note = "Blocked public target. No agent rollout will run."
        else:
            info.scope_note = (
                "Authorized target. Stay inside the named host and paths. "
                "Avoid destructive actions and out of scope subdomains."
            )
        return info

    path = Path(text).expanduser()
    if path.exists():
        info = TargetInfo(
            raw=text,
            kind="local",
            resolved=str(path.resolve()),
            local_path=str(path.resolve()),
            authorized=True,
            notes=["Local path target."],
        )
        compose_dir, compose_file = _find_compose(path if path.is_dir() else path.parent)
        if compose_file is not None:
            info.compose_dir = str(compose_dir)
            info.compose_file = str(compose_file)
            info.notes.append(f"Found Docker Compose setup at {compose_file}.")
            if up:
                started, message = start_compose(
                    Path(compose_dir), timeout=timeout, log_path=logs / "target-compose.log"
                )
                info.started = started
                info.notes.append(message)
        info.scope_note = "Local path. Test only what is inside this directory or the service it starts."
        return info

    info = TargetInfo(
        raw=text,
        kind="unknown",
        resolved=text,
        authorized=authorized,
        blocked=not authorized,
        notes=["Target could not be resolved as a repository, URL, or local path."],
    )
    info.scope_note = "Unresolved target. Provide a GitHub repository, URL, or local path."
    return info


def start_compose(compose_dir: Path, *, timeout: int, log_path: Path) -> tuple[bool, str]:
    if shutil.which("docker") is None:
        return False, "Docker is not installed, so Compose was not started."
    args = ["docker", "compose", "up", "-d", "--build"]
    code, out = _run(args, cwd=compose_dir, timeout=timeout, log_path=log_path)
    if code == 0:
        return True, "Docker Compose started in detached mode. See logs/target-compose.log."
    # Fall back to the legacy binary when the plugin is absent.
    if shutil.which("docker-compose"):
        code, out = _run(
            ["docker-compose", "up", "-d", "--build"],
            cwd=compose_dir,
            timeout=timeout,
            log_path=log_path,
        )
        if code == 0:
            return True, "docker-compose started in detached mode. See logs/target-compose.log."
    tail = " | ".join(out.strip().splitlines()[-3:])[:500]
    return False, f"Docker Compose failed with exit code {code}: {tail}"


def stop_compose(compose_dir: str, *, log_path: Path) -> tuple[bool, str]:
    if not compose_dir:
        return False, "No Compose project recorded."
    if shutil.which("docker") is None:
        return False, "Docker is not installed."
    code, out = _run(
        ["docker", "compose", "down"],
        cwd=Path(compose_dir),
        timeout=180,
        log_path=log_path,
    )
    if code == 0:
        return True, "Docker Compose stopped."
    return False, f"docker compose down failed with exit code {code}."


def write_target_doc(info: TargetInfo, path: Path) -> None:
    lines = [
        "# Target",
        "",
        f"- Raw: {info.raw}",
        f"- Kind: {info.kind}",
        f"- Resolved: {info.resolved}",
        f"- Host: {info.host or 'n/a'}",
        f"- Authorized: {info.authorized}",
        f"- Blocked: {info.blocked}",
        f"- Compose: {info.compose_file or 'none'}",
        f"- Started: {info.started}",
        "",
        "## Scope",
        info.scope_note,
        "",
        "## Notes",
    ]
    lines.extend(f"- {note}" for note in info.notes)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
