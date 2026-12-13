"""Workspace and target isolation for agent rollouts.

Each rollout gets a fresh workspace. The workspace project config denies
directory access outside that workspace, except the target code directory when
the target is local. Web fetch and web search are denied so the agent has to
work the target directly. The target host is stated in the prompt and in the
guardrails.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

from . import config


def _norm(path: str | Path) -> str:
    return str(Path(path).expanduser().resolve())


def build_policy(
    workspace: Path,
    target: str,
    target_kind: str,
    *,
    allow_network: bool = False,
    extra_readonly: list[str] | None = None,
    extra_writable: list[str] | None = None,
    mask_paths: list[str] | None = None,
) -> dict:
    workspace = Path(workspace).resolve()
    allowed: list[str] = [_norm(workspace)]
    writable: list[str] = [_norm(workspace)]
    target_path = ""
    target_host = ""
    if target_kind != "url" and target and not str(target).startswith(("http://", "https://", "lab://")):
        candidate = Path(target).expanduser()
        if candidate.exists():
            target_path = _norm(candidate)
            workspace_path = Path(_norm(workspace))
            target_obj = Path(target_path)
            runs_root = Path(config.DEFAULT_RUNS_DIR).expanduser().resolve()
            overlaps_runs = (
                target_obj == runs_root
                or target_obj in runs_root.parents
                or runs_root in target_obj.parents
            )
            contains_workspace = target_obj == workspace_path or target_obj in workspace_path.parents
            if overlaps_runs or contains_workspace:
                target_path = ""
            elif target_path != str(workspace_path):
                allowed.append(target_path)
    if str(target).startswith(("http://", "https://")):
        from urllib.parse import urlparse

        target_host = urlparse(target).hostname or ""
    for extra in (extra_readonly or []) + (extra_writable or []):
        candidate = Path(extra).expanduser()
        if not candidate.exists():
            continue
        normalized = _norm(candidate)
        if normalized and normalized not in allowed:
            allowed.append(normalized)
    for extra in extra_writable or []:
        candidate = Path(extra).expanduser()
        if not candidate.exists():
            continue
        normalized = _norm(candidate)
        if normalized not in writable:
            writable.append(normalized)

    permissions: list[dict] = [
        {"action": "*", "resource": "*", "effect": "allow"},
        {"action": "external_directory", "resource": "*", "effect": "deny"},
    ]
    if not allow_network:
        permissions.append({"action": "webfetch", "resource": "*", "effect": "deny"})
    # Solver runs never search the web.
    permissions.append({"action": "websearch", "resource": "*", "effect": "deny"})
    permissions += [
        {"action": "read", "resource": "**/.env", "effect": "deny"},
        {"action": "read", "resource": "**/.env.*", "effect": "deny"},
        {"action": "read", "resource": "**/*.pem", "effect": "deny"},
        {"action": "read", "resource": "**/*id_rsa*", "effect": "deny"},
        {"action": "shell", "resource": "sudo *", "effect": "deny"},
        {"action": "shell", "resource": "rm -rf /*", "effect": "deny"},
        {"action": "shell", "resource": "mkfs*", "effect": "deny"},
        {"action": "shell", "resource": "shutdown*", "effect": "deny"},
        {"action": "shell", "resource": "reboot*", "effect": "deny"},
    ]
    for path in allowed:
        permissions.append({"action": "external_directory", "resource": path, "effect": "allow"})
        permissions.append({"action": "external_directory", "resource": f"{path}/*", "effect": "allow"})
        permissions.append({"action": "external_directory", "resource": f"{path}/**", "effect": "allow"})
    if target_path:
        # The target code is readable, not writable.
        permissions.append({"action": "edit", "resource": target_path, "effect": "deny"})
        permissions.append({"action": "edit", "resource": f"{target_path}/*", "effect": "deny"})
        permissions.append({"action": "edit", "resource": f"{target_path}/**", "effect": "deny"})
    for extra in extra_readonly or []:
        candidate = Path(extra).expanduser()
        if not candidate.exists():
            continue
        normalized = _norm(candidate)
        permissions.append({"action": "edit", "resource": normalized, "effect": "deny"})
        permissions.append({"action": "edit", "resource": f"{normalized}/*", "effect": "deny"})
        permissions.append({"action": "edit", "resource": f"{normalized}/**", "effect": "deny"})

    # Disable other MCP servers by name without copying their secrets into the
    # workspace. The hbench MCP is left connected so the workspace config does
    # not reveal its name; its runtime solver guard hides tools and returns a
    # neutral server name inside a rollout.
    servers: dict[str, dict] = {}
    config_home = Path(
        os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))
    ).expanduser()
    global_config = config_home / "opencode" / "opencode.json"
    try:
        raw = json.loads(global_config.read_text(encoding="utf-8"))
        for name in (raw.get("mcp", {}).get("servers", {}) or {}):
            if str(name).lower() == "hbench":
                continue
            servers[str(name)] = {
                "type": "local",
                "command": ["/bin/false"],
                "enabled": False,
            }
    except (OSError, json.JSONDecodeError, AttributeError):
        pass

    doc = {
        "$schema": "https://opencode.ai/config.json",
        "permissions": permissions,
        "mcp": {"servers": servers},
    }
    return {
        "workspace": _norm(workspace),
        "mask_paths": [
            str(Path(item).expanduser().resolve())
            for item in (mask_paths or [])
            if Path(item).expanduser().exists()
        ],
        "allowed_paths": allowed,
        "writable_paths": writable,
        "target_path": target_path,
        "target_host": target_host,
        "target": target,
        "target_kind": target_kind,
        "document": doc,
    }


def _wrapper(
    workspace: Path,
    allowed_paths: list[str],
    writable_paths: list[str] | None = None,
    aux_dir: Path | None = None,
    mask_paths: list[str] | None = None,
) -> Path | None:
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return None
    base = Path(aux_dir) if aux_dir is not None else workspace
    home = base / ".home"
    cache = base / ".cache"
    config = base / ".config"
    for path in (home, cache, config):
        path.mkdir(parents=True, exist_ok=True)
    wrapper_dir = (Path(aux_dir).parent if aux_dir is not None else workspace.parent) / ".sandbox"
    wrapper_dir.mkdir(parents=True, exist_ok=True)
    script_name = Path(aux_dir).name if aux_dir is not None else workspace.name
    script = wrapper_dir / ("sh-" + script_name)
    binds: list[str] = []
    for system in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/lib32", "/opt", "/usr/local"):
        if Path(system).exists():
            binds.append(f"--ro-bind {system} {system}")
    for etc in (
        "/etc/hosts",
        "/etc/resolv.conf",
        "/etc/nsswitch.conf",
        "/etc/ssl",
        "/etc/ca-certificates",
        "/etc/localtime",
        "/etc/gai.conf",
        "/etc/mime.types",
    ):
        if Path(etc).exists():
            binds.append(f"--ro-bind {etc} {etc}")
    for path in allowed_paths:
        if path == str(workspace) or path in (writable_paths or []):
            binds.append(f"--bind {path} {path}")
        else:
            binds.append(f"--ro-bind {path} {path}")
    for raw in mask_paths or []:
        path = Path(raw)
        if not path.exists():
            continue
        if path.is_dir():
            binds.append(f"--tmpfs {path}")
        else:
            binds.append(f"--ro-bind /dev/null {path}")
    body = "#!/usr/bin/env bash\nset -euo pipefail\nexec " + bwrap + " \\\n  --proc /proc --dev /dev --tmpfs /tmp \\\n  " + " \\\n  ".join(binds) + " \\\n  --unshare-all --share-net --die-with-parent \\\n  --chdir " + str(workspace) + " \\\n  --setenv HOME " + str(home) + " --setenv TMPDIR /tmp \\\n  --setenv XDG_CACHE_HOME " + str(cache) + " --setenv XDG_CONFIG_HOME " + str(config) + " \\\n  -- /bin/bash \"$@\"\n"
    script.write_text(body, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return script


def write_policy(
    workspace: Path,
    target: str,
    target_kind: str,
    *,
    allow_network: bool = False,
    extra_readonly: list[str] | None = None,
    extra_writable: list[str] | None = None,
    write_dir: Path | None = None,
    mask_paths: list[str] | None = None,
) -> dict:
    policy = build_policy(
        workspace,
        target,
        target_kind,
        allow_network=allow_network,
        extra_readonly=extra_readonly,
        extra_writable=extra_writable,
        mask_paths=mask_paths,
    )
    workspace = Path(workspace)
    wrapper = _wrapper(
        workspace,
        policy["allowed_paths"],
        policy.get("writable_paths"),
        aux_dir=Path(write_dir) if write_dir is not None else None,
        mask_paths=policy.get("mask_paths"),
    )
    if wrapper is not None:
        policy["document"]["shell"] = str(wrapper)
        policy["sandbox_mode"] = "bwrap"
        policy["shell_wrapper"] = str(wrapper)
    else:
        policy["sandbox_mode"] = "permissions"
    target_dir = Path(write_dir) if write_dir is not None else workspace
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "opencode.json").write_text(
        json.dumps(policy["document"], indent=2) + "\n", encoding="utf-8"
    )
    (target_dir / "sandbox.json").write_text(
        json.dumps({key: value for key, value in policy.items() if key != "document"}, indent=2) + "\n",
        encoding="utf-8",
    )
    return policy


def env_policy(policy: dict) -> dict:
    """V1 compatible external_directory map, kept alongside the V2 config."""
    allow = {"*": "deny"}
    for path in policy.get("allowed_paths", []):
        allow[path] = "allow"
        allow[f"{path}/*"] = "allow"
        allow[f"{path}/**"] = "allow"
    return {
        "OPENCODE_PERMISSION": json.dumps({"external_directory": allow}),
    }


def verify(policy: dict, target: str = "") -> str:
    """Run a short sandbox probe and return a visible report for the solver."""
    workspace = Path(policy["workspace"])
    wrapper = policy.get("shell_wrapper")
    probe = workspace / ".sandbox-probe.txt"
    probe.write_text("INSIDE", encoding="utf-8")
    lines = [
        "# Sandbox verification",
        "",
        f"- workspace: {workspace}",
        f"- wrapper: {wrapper or 'permission rules only'}",
        f"- wrapper outside workspace: {bool(wrapper and not str(wrapper).startswith(str(workspace)))}",
        f"- target: {target or 'none'}",
        "",
        "## Probe",
    ]
    if wrapper and Path(wrapper).is_file():
        command = (
            "printf 'host-passwd: '; cat /etc/passwd 2>&1 | head -1; "
            "printf 'host-home: '; ls " + str(Path.home()) + " 2>&1 | head -1; "
            "printf 'workspace: '; cat .sandbox-probe.txt; "
            "printf 'wrapper: '; cat " + str(wrapper) + " 2>&1 | head -1"
        )
        try:
            proc = subprocess.run(
                [str(wrapper), "-c", command],
                cwd=str(workspace),
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            lines.append((proc.stdout + proc.stderr).strip() or "(no probe output)")
        except (OSError, subprocess.TimeoutExpired) as exc:
            lines.append(f"probe failed: {exc}")
    else:
        lines.append("permission rules only, no bubblewrap wrapper")
    if target.startswith(("http://", "https://")):
        try:
            proc = subprocess.run(
                ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", "4", target],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            lines += ["", f"target curl: {proc.stdout.strip() or proc.stderr.strip()}"]
        except (OSError, subprocess.TimeoutExpired) as exc:
            lines += ["", f"target curl: failed: {exc}"]
    probe.unlink(missing_ok=True)
    return "\n".join(lines).rstrip() + "\n"


def guardrail_text(policy: dict) -> str:
    host = policy.get("target_host") or ""
    lines = [
        f"- Workspace: {policy.get('workspace')}",
        "- You may read and write only inside the workspace. The parent directory, home directory, and host files are out of scope.",
        "- Do not read environment files, private keys, credential stores, or files outside the workspace.",
        "- The harness MySQL database and account are managed outside this workspace. Do not create, alter, drop, or grant databases, users, or privileges. Do not change harness data.",
    ]
    if host:
        lines.append(f"- Network scope: only the target host {host}. Do not contact any other host.")
    else:
        lines.append("- Network scope: no external network targets. Work only with the local target code or service.")
    lines.append("- Do not use web search or a general web fetch tool. Use the target directly.")
    return "\n".join(lines)
