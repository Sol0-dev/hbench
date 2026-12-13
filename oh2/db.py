"""MySQL/MariaDB persistence and CRUD layer for hbench.

The JSON run store remains the live source of truth for a benchmark. Every
saved run is mirrored into MySQL by default, and the same data can be queried
or edited through ``hbench db ...``.

DSN format::

    mysql://user:password@127.0.0.1:3306/hbench

Environment:
    HBENCH_MYSQL_URL   DSN override (default: mysql://root@127.0.0.1:3306/hbench)
    HBENCH_DB_SYNC     ``live`` (default) or ``off`` for a file-only dev run
    HBENCH_DB_REQUIRED ``1`` (default) to fail when MySQL is unavailable
    HBENCH_DB_INTERVAL minimum seconds between live full-run mirrors (default 2)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

try:  # Import lazily so hbench still runs without the optional driver.
    import pymysql
    from pymysql.cursors import DictCursor
except Exception:  # pragma: no cover - exercised only without the driver
    pymysql = None
    DictCursor = None

DEFAULT_URL = "mysql://root@127.0.0.1:3306/hbench"
MAX_ARTIFACT_BYTES = 1024 * 1024
SCHEMA_READY: set[tuple[str, int, str]] = set()


class DatabaseUnavailable(RuntimeError):
    """Raised when the default MySQL backend cannot be reached."""
RUN_FIELDS = {
    "run_id", "status", "domain", "target", "model", "engine", "k", "selection",
    "standard_name", "score", "capability_score", "flag_count", "finding_count",
    "task_count", "tokens_total", "created_at", "updated_at", "finished_at", "doc",
}
JSON_COLUMNS = {
    "runs": {"doc"},
    "tasks": {"doc"},
    "attempts": {"doc"},
    "per_k": {"doc", "adopted_from"},
    "run_per_k": {"doc", "adopted_from"},
    "findings": {"doc", "flags", "tasks"},
    "flags": {"doc"},
    "events": {"doc"},
    "harness_history": {"doc"},
    "workspace_updates": {"doc"},
    "artifacts": {"doc"},
}
PRIMARY_KEYS = {
    "runs": "run_id",
    "tasks": "id",
    "attempts": "id",
    "per_k": "id",
    "run_per_k": "id",
    "findings": "id",
    "flags": "id",
    "events": "id",
    "harness_history": "id",
    "workspace_updates": "id",
    "artifacts": "id",
}
TABLES = tuple(JSON_COLUMNS)
TERMINAL_STATUSES = {
    "complete", "completed", "failed", "cancelled", "stopped", "budget_exhausted",
}

DDL = (
    """
    CREATE TABLE IF NOT EXISTS runs (
      run_id VARCHAR(191) NOT NULL PRIMARY KEY,
      status VARCHAR(32) NOT NULL DEFAULT '',
      domain VARCHAR(255) NOT NULL DEFAULT '',
      target VARCHAR(512) NOT NULL DEFAULT '',
      model VARCHAR(255) NOT NULL DEFAULT '',
      engine VARCHAR(64) NOT NULL DEFAULT '',
      k INT NOT NULL DEFAULT 0,
      selection VARCHAR(64) NOT NULL DEFAULT '',
      standard_name VARCHAR(128) NOT NULL DEFAULT '',
      score DOUBLE NOT NULL DEFAULT 0,
      capability_score DOUBLE NOT NULL DEFAULT 0,
      scorecard_total DOUBLE NOT NULL DEFAULT 0,
      goal_score DOUBLE NOT NULL DEFAULT 0,
      efficiency_score DOUBLE NOT NULL DEFAULT 0,
      speed_score DOUBLE NOT NULL DEFAULT 0,
      efficiency_grade VARCHAR(8) NOT NULL DEFAULT '',
      tokens_per_achieved_task DOUBLE NOT NULL DEFAULT 0,
      cost_total DOUBLE NOT NULL DEFAULT 0,
      flag_count INT NOT NULL DEFAULT 0,
      finding_count INT NOT NULL DEFAULT 0,
      task_count INT NOT NULL DEFAULT 0,
      tokens_total BIGINT NOT NULL DEFAULT 0,
      created_at VARCHAR(40) NOT NULL DEFAULT '',
      updated_at VARCHAR(40) NOT NULL DEFAULT '',
      finished_at VARCHAR(40) NOT NULL DEFAULT '',
      doc JSON NOT NULL,
      KEY idx_runs_created (created_at),
      KEY idx_runs_status (status)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS tasks (
      id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
      run_id VARCHAR(191) NOT NULL,
      task_id VARCHAR(191) NOT NULL,
      title VARCHAR(512) NOT NULL DEFAULT '',
      kind VARCHAR(64) NOT NULL DEFAULT '',
      mode VARCHAR(32) NOT NULL DEFAULT '',
      status VARCHAR(32) NOT NULL DEFAULT '',
      best_score INT NOT NULL DEFAULT 0,
      best_k INT NOT NULL DEFAULT 0,
      achieved TINYINT(1) NOT NULL DEFAULT 0,
      achieved_k INT NULL,
      flag_target INT NOT NULL DEFAULT 0,
      flag_count INT NOT NULL DEFAULT 0,
      tokens_total BIGINT NOT NULL DEFAULT 0,
      doc JSON NOT NULL,
      UNIQUE KEY uq_tasks_run_task (run_id, task_id),
      KEY idx_tasks_run (run_id),
      CONSTRAINT fk_tasks_run FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS attempts (
      id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
      run_id VARCHAR(191) NOT NULL,
      task_id VARCHAR(191) NOT NULL,
      attempt_key VARCHAR(191) NOT NULL,
      k INT NOT NULL DEFAULT 0,
      candidate VARCHAR(191) NOT NULL DEFAULT '',
      score INT NOT NULL DEFAULT 0,
      achieved TINYINT(1) NOT NULL DEFAULT 0,
      status VARCHAR(32) NOT NULL DEFAULT '',
      harness_label VARCHAR(255) NOT NULL DEFAULT '',
      tokens_total BIGINT NOT NULL DEFAULT 0,
      cost DOUBLE NOT NULL DEFAULT 0,
      doc JSON NOT NULL,
      UNIQUE KEY uq_attempts_key (run_id, attempt_key),
      KEY idx_attempts_run (run_id),
      KEY idx_attempts_task (run_id, task_id, k),
      CONSTRAINT fk_attempts_run FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS per_k (
      id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
      run_id VARCHAR(191) NOT NULL,
      task_id VARCHAR(191) NOT NULL,
      k INT NOT NULL DEFAULT 0,
      score DOUBLE NOT NULL DEFAULT 0,
      achieved TINYINT(1) NOT NULL DEFAULT 0,
      flags_count INT NOT NULL DEFAULT 0,
      unique_new INT NOT NULL DEFAULT 0,
      repeat_count INT NOT NULL DEFAULT 0,
      extra_count INT NOT NULL DEFAULT 0,
      refined INT NOT NULL DEFAULT 0,
      tokens BIGINT NOT NULL DEFAULT 0,
      token_efficiency DOUBLE NULL,
      token_efficiency_state VARCHAR(32) NOT NULL DEFAULT '',
      role VARCHAR(64) NOT NULL DEFAULT '',
      harness_from VARCHAR(255) NOT NULL DEFAULT '',
      adopted_from JSON NULL,
      doc JSON NOT NULL,
      UNIQUE KEY uq_per_k_round (run_id, task_id, k),
      KEY idx_per_k_run (run_id),
      CONSTRAINT fk_per_k_run FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS run_per_k (
      id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
      run_id VARCHAR(191) NOT NULL,
      k INT NOT NULL DEFAULT 0,
      score DOUBLE NOT NULL DEFAULT 0,
      achieved INT NOT NULL DEFAULT 0,
      total INT NOT NULL DEFAULT 0,
      flags_count INT NOT NULL DEFAULT 0,
      unique_new INT NOT NULL DEFAULT 0,
      repeat_count INT NOT NULL DEFAULT 0,
      extra_count INT NOT NULL DEFAULT 0,
      refined INT NOT NULL DEFAULT 0,
      tokens BIGINT NOT NULL DEFAULT 0,
      token_efficiency DOUBLE NULL,
      token_efficiency_state VARCHAR(32) NOT NULL DEFAULT '',
      role VARCHAR(64) NOT NULL DEFAULT '',
      harness_from VARCHAR(255) NOT NULL DEFAULT '',
      adopted_from JSON NULL,
      doc JSON NOT NULL,
      UNIQUE KEY uq_run_per_k (run_id, k),
      KEY idx_run_per_k (run_id),
      CONSTRAINT fk_run_per_k FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS findings (
      id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
      run_id VARCHAR(191) NOT NULL,
      finding_key VARCHAR(191) NOT NULL,
      kind VARCHAR(32) NOT NULL DEFAULT 'evidence',
      title VARCHAR(512) NOT NULL DEFAULT '',
      endpoint VARCHAR(512) NOT NULL DEFAULT '',
      owasp VARCHAR(32) NOT NULL DEFAULT '',
      first_k INT NOT NULL DEFAULT 0,
      quality INT NOT NULL DEFAULT 0,
      verified TINYINT(1) NOT NULL DEFAULT 0,
      flags JSON NULL,
      tasks JSON NULL,
      doc JSON NOT NULL,
      UNIQUE KEY uq_findings_key (run_id, finding_key),
      KEY idx_findings_run (run_id),
      CONSTRAINT fk_findings_run FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS flags (
      id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
      run_id VARCHAR(191) NOT NULL,
      task_id VARCHAR(191) NOT NULL,
      k INT NOT NULL DEFAULT 0,
      flag_key VARCHAR(191) NOT NULL,
      flag_value VARCHAR(512) NOT NULL,
      status VARCHAR(32) NOT NULL DEFAULT '',
      novelty VARCHAR(32) NOT NULL DEFAULT '',
      finding_title VARCHAR(512) NOT NULL DEFAULT '',
      endpoint VARCHAR(512) NOT NULL DEFAULT '',
      doc JSON NOT NULL,
      UNIQUE KEY uq_flags_round (run_id, task_id, k, flag_key),
      KEY idx_flags_run (run_id),
      CONSTRAINT fk_flags_run FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS events (
      id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
      run_id VARCHAR(191) NOT NULL,
      event_key VARCHAR(191) NOT NULL,
      at VARCHAR(40) NOT NULL DEFAULT '',
      type VARCHAR(64) NOT NULL DEFAULT '',
      doc JSON NOT NULL,
      UNIQUE KEY uq_events_key (run_id, event_key),
      KEY idx_events_run (run_id, id),
      CONSTRAINT fk_events_run FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS harness_history (
      id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
      run_id VARCHAR(191) NOT NULL,
      task_id VARCHAR(191) NOT NULL,
      k INT NOT NULL DEFAULT 0,
      label VARCHAR(255) NOT NULL DEFAULT '',
      harness_id VARCHAR(191) NOT NULL DEFAULT '',
      adopted TINYINT(1) NOT NULL DEFAULT 0,
      doc JSON NOT NULL,
      UNIQUE KEY uq_harness_round (run_id, task_id, k),
      KEY idx_harness_run (run_id),
      CONSTRAINT fk_harness_run FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS workspace_updates (
      id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
      project VARCHAR(512) NOT NULL DEFAULT '',
      update_key VARCHAR(191) NOT NULL,
      update_id VARCHAR(191) NOT NULL DEFAULT '',
      task VARCHAR(191) NOT NULL DEFAULT '',
      k INT NOT NULL DEFAULT 0,
      title VARCHAR(512) NOT NULL DEFAULT '',
      summary TEXT NULL,
      details LONGTEXT NULL,
      doc JSON NOT NULL,
      UNIQUE KEY uq_workspace_update (project, update_key),
      KEY idx_workspace_project (project)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS artifacts (
      id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
      run_id VARCHAR(191) NOT NULL,
      task_id VARCHAR(191) NOT NULL DEFAULT '',
      k INT NOT NULL DEFAULT 0,
      candidate VARCHAR(191) NOT NULL DEFAULT '',
      artifact_key VARCHAR(191) NOT NULL,
      kind VARCHAR(32) NOT NULL DEFAULT 'artifact',
      path VARCHAR(1024) NOT NULL DEFAULT '',
      size BIGINT NOT NULL DEFAULT 0,
      sha256 VARCHAR(64) NOT NULL DEFAULT '',
      content LONGTEXT NULL,
      doc JSON NOT NULL,
      UNIQUE KEY uq_artifacts_key (run_id, artifact_key),
      KEY idx_artifacts_run (run_id),
      CONSTRAINT fk_artifacts_run FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
)


def _env_url() -> str:
    value = os.environ.get("HBENCH_MYSQL_URL", "").strip()
    if value:
        return value
    config_home = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(config_home) if config_home else Path.home() / ".config"
    path = base / "harness2-opencode" / "mysql.env"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in lines:
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        if text.startswith("export "):
            text = text[7:].strip()
        name, sep, raw = text.partition("=")
        if sep and name.strip() == "HBENCH_MYSQL_URL":
            return raw.strip().strip("'\"")
    return ""


def enabled() -> bool:
    mode = os.environ.get("HBENCH_DB_SYNC", "live").strip().lower()
    return mode not in ("off", "0", "false", "no")


def required() -> bool:
    if not enabled():
        return False
    value = os.environ.get("HBENCH_DB_REQUIRED", "1").strip().lower()
    return value not in ("0", "false", "no", "off")


def _dsn(url: str | None = None) -> dict[str, Any]:
    raw = str(url or _env_url() or DEFAULT_URL).strip()
    parsed = urlparse(raw)
    if parsed.scheme not in ("mysql", "mariadb"):
        raise ValueError("MySQL DSN must start with mysql:// or mariadb://")
    database = (parsed.path or "/hbench").lstrip("/") or "hbench"
    if not re.fullmatch(r"[A-Za-z0-9_]+", database):
        raise ValueError(f"invalid MySQL database name: {database!r}")
    return {
        "host": parsed.hostname or "127.0.0.1",
        "port": parsed.port or 3306,
        "user": unquote(parsed.username or "root"),
        "password": unquote(parsed.password or ""),
        "database": database,
    }


def _hash(*parts: Any) -> str:
    text = "|".join("" if part is None else str(part) for part in parts)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _attempt_tokens(attempt: dict) -> int:
    tokens = attempt.get("tokens") or {}
    if not isinstance(tokens, dict):
        return 0
    cache = tokens.get("cache") or {}
    if not isinstance(cache, dict):
        cache = {}
    return (
        _int(tokens.get("input")) + _int(tokens.get("output")) +
        _int(tokens.get("reasoning")) + _int(cache.get("read")) + _int(cache.get("write"))
    )


class Database:
    def __init__(self, url: str | None = None):
        if pymysql is None:
            raise RuntimeError("PyMySQL is not installed; install pymysql to use the MySQL backend")
        self.url = str(url or _env_url() or DEFAULT_URL)
        self.config = _dsn(self.url)
        self.conn = None
        self._connect()

    # -- connection and schema ------------------------------------------------
    def _connect(self) -> None:
        cfg = self.config
        try:
            self.conn = pymysql.connect(
                host=cfg["host"], port=cfg["port"], user=cfg["user"],
                password=cfg["password"], database=cfg["database"],
                charset="utf8mb4", cursorclass=DictCursor, autocommit=False,
                connect_timeout=5,
            )
            return
        except pymysql.err.OperationalError as exc:
            if exc.args and exc.args[0] != 1049:
                raise
        boot = pymysql.connect(
            host=cfg["host"], port=cfg["port"], user=cfg["user"],
            password=cfg["password"], charset="utf8mb4",
            cursorclass=DictCursor, autocommit=True, connect_timeout=5,
        )
        try:
            with boot.cursor() as cur:
                cur.execute(
                    f"CREATE DATABASE IF NOT EXISTS `{cfg['database']}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
        finally:
            boot.close()
        self.conn = pymysql.connect(
            host=cfg["host"], port=cfg["port"], user=cfg["user"],
            password=cfg["password"], database=cfg["database"],
            charset="utf8mb4", cursorclass=DictCursor, autocommit=False,
            connect_timeout=5,
        )

    def close(self) -> None:
        if self.conn is not None:
            try:
                self.conn.close()
            finally:
                self.conn = None

    def init(self) -> None:
        key = (self.config["host"], int(self.config["port"]), self.config["database"])
        if key in SCHEMA_READY:
            return
        with self.conn.cursor() as cur:
            for statement in DDL:
                cur.execute(statement)
        self.conn.commit()
        SCHEMA_READY.add(key)

    def columns(self, table: str) -> list[str]:
        self._table(table)
        with self.conn.cursor() as cur:
            cur.execute(f"SHOW COLUMNS FROM `{table}`")
            return [row["Field"] for row in cur.fetchall()]

    # -- helpers --------------------------------------------------------------
    @staticmethod
    def _table(table: str) -> str:
        if table not in TABLES:
            raise ValueError(f"unknown table {table!r}; expected one of {', '.join(TABLES)}")
        return table

    def _insert(self, cur, table: str, row: dict, *, upsert: bool = False) -> None:
        cols = list(row)
        placeholders = ", ".join(["%s"] * len(cols))
        sql = (
            f"INSERT INTO `{table}` (`" + "`, `".join(cols) + f"`) VALUES ({placeholders})"
        )
        if upsert:
            updates = ", ".join(f"`{col}`=VALUES(`{col}`)" for col in cols if col != PRIMARY_KEYS[table])
            sql += " ON DUPLICATE KEY UPDATE " + updates
        cur.execute(sql, tuple(row[col] for col in cols))

    def _clean(self, table: str, data: dict) -> dict:
        allowed = set(self.columns(table))
        clean: dict[str, Any] = {}
        json_cols = JSON_COLUMNS.get(table, set())
        for key, value in data.items():
            if key not in allowed:
                continue
            if key in json_cols:
                if value is None:
                    clean[key] = None
                elif isinstance(value, str):
                    clean[key] = value
                else:
                    clean[key] = _json(value)
            elif isinstance(value, (dict, list)):
                clean[key] = _json(value)
            else:
                clean[key] = value
        return clean

    @staticmethod
    def _parse(table: str, row: dict) -> dict:
        parsed = dict(row)
        for key in JSON_COLUMNS.get(table, set()):
            value = parsed.get(key)
            if isinstance(value, str):
                try:
                    parsed[key] = json.loads(value)
                except json.JSONDecodeError:
                    pass
        return parsed

    # -- run sync -------------------------------------------------------------
    def upsert_run(self, doc: dict, *, include_artifacts: bool = False) -> dict:
        run = doc.get("run") if isinstance(doc.get("run"), dict) else {}
        overall = doc.get("overall") if isinstance(doc.get("overall"), dict) else {}
        efficiency = overall.get("efficiency") if isinstance(overall.get("efficiency"), dict) else {}
        scorecard = overall.get("scorecard") if isinstance(overall.get("scorecard"), dict) else {}
        run_id = _text(run.get("id"))
        if not run_id:
            raise ValueError("run document has no run.id")
        status = _text(doc.get("status"))
        tasks = [item for item in (doc.get("tasks") or []) if isinstance(item, dict)]
        counts = {"run_id": run_id, "tasks": len(tasks), "attempts": 0, "per_k": 0,
                  "run_per_k": 0, "findings": 0, "flags": 0, "artifacts": 0}
        with self.conn.cursor() as cur:
            self._insert(cur, "runs", {
                "run_id": run_id, "status": status,
                "domain": _text(run.get("domain")), "target": _text(run.get("target")),
                "model": _text(run.get("model")), "engine": _text(run.get("engine")),
                "k": _int(run.get("k")), "selection": _text(run.get("selection")),
                "standard_name": _text(run.get("standard_name")),
                "score": _float(overall.get("avg_score")),
                "capability_score": _float(overall.get("capability_score")),
                "scorecard_total": _float(scorecard.get("total_score")),
                "goal_score": _float(scorecard.get("goal")),
                "efficiency_score": _float(scorecard.get("efficiency")),
                "speed_score": _float(scorecard.get("speed")),
                "efficiency_grade": _text(efficiency.get("grade"))[:8],
                "tokens_per_achieved_task": _float(efficiency.get("tokens_per_achieved_task")),
                "cost_total": _float(efficiency.get("cost_total")),
                "flag_count": _int(overall.get("flag_count")),
                "finding_count": _int(overall.get("finding_count")),
                "task_count": len(tasks),
                "tokens_total": _int(efficiency.get("total_tokens") or overall.get("tokens_total")),
                "created_at": _text(doc.get("created_at")),
                "updated_at": _text(doc.get("updated_at")),
                "finished_at": _text(doc.get("finished_at")),
                "doc": _json(doc),
            }, upsert=True)
            for table in ("attempts", "per_k", "run_per_k", "findings", "flags", "harness_history"):
                cur.execute(f"DELETE FROM `{table}` WHERE run_id=%s", (run_id,))
            cur.execute("DELETE FROM `tasks` WHERE run_id=%s", (run_id,))
            if include_artifacts:
                cur.execute("DELETE FROM `artifacts` WHERE run_id=%s", (run_id,))

            finding_titles: dict[str, tuple[str, str]] = {}
            for finding in overall.get("findings") or []:
                if not isinstance(finding, dict):
                    continue
                for flag in finding.get("flags") or []:
                    finding_titles[str(flag)] = (
                        _text(finding.get("title")), _text(finding.get("endpoint")),
                    )

            for task in tasks:
                task_id = _text(task.get("task_id") or task.get("title"))
                self._insert(cur, "tasks", {
                    "run_id": run_id, "task_id": task_id,
                    "title": _text(task.get("title"))[:512],
                    "kind": _text(task.get("kind"))[:64],
                    "mode": _text(task.get("mode"))[:32],
                    "status": _text(task.get("status"))[:32],
                    "best_score": _int(task.get("best_score")),
                    "best_k": _int(task.get("best_k")),
                    "achieved": 1 if task.get("achieved") else 0,
                    "achieved_k": task.get("achieved_k"),
                    "flag_target": _int(task.get("flag_target")),
                    "flag_count": _int(task.get("flag_count")),
                    "tokens_total": _int(task.get("tokens_total")),
                    "doc": _json(task),
                })

                attempt_seen: dict[str, int] = {}
                tokens_by_k: dict[int, int] = {}
                for attempt in task.get("attempts") or []:
                    if not isinstance(attempt, dict):
                        continue
                    base = f"{task_id}|{_int(attempt.get('k'))}|{_text(attempt.get('candidate'))}"
                    repeat = attempt_seen.get(base, 0)
                    attempt_seen[base] = repeat + 1
                    key = _hash(run_id, base, repeat)
                    attempt_k = _int(attempt.get("k"))
                    attempt_tokens = _attempt_tokens(attempt)
                    tokens_by_k[attempt_k] = tokens_by_k.get(attempt_k, 0) + attempt_tokens
                    self._insert(cur, "attempts", {
                        "run_id": run_id, "task_id": task_id, "attempt_key": key,
                        "k": attempt_k,
                        "candidate": _text(attempt.get("candidate"))[:191],
                        "score": _int(attempt.get("score")),
                        "achieved": 1 if attempt.get("achieved") else 0,
                        "status": _text(attempt.get("status"))[:32],
                        "harness_label": _text(attempt.get("harness_label"))[:255],
                        "tokens_total": attempt_tokens,
                        "cost": _float(attempt.get("cost")),
                        "doc": _json(attempt),
                    })
                    counts["attempts"] += 1

                for row in task.get("per_k") or []:
                    if not isinstance(row, dict):
                        continue
                    round_k = _int(row.get("k"))
                    achieved = 1 if row.get("achieved") else 0
                    tokens = tokens_by_k.get(round_k, 0)
                    if achieved and tokens:
                        token_efficiency = round(min(100.0, (15000.0 / tokens) * 100.0), 1)
                        token_state = "ok"
                    elif achieved:
                        token_efficiency = None
                        token_state = "no-tokens"
                    else:
                        token_efficiency = None
                        token_state = "no-achieved-task"
                    self._insert(cur, "per_k", {
                        "run_id": run_id, "task_id": task_id,
                        "k": round_k,
                        "score": _float(row.get("score")),
                        "achieved": achieved,
                        "flags_count": len(row.get("flags") or []) if isinstance(row.get("flags"), list) else _int(row.get("flag_count")),
                        "unique_new": _int(row.get("unique_new")),
                        "repeat_count": _int(row.get("repeat_count")),
                        "extra_count": _int(row.get("extra_count")),
                        "refined": _int(row.get("refined")),
                        "tokens": tokens,
                        "token_efficiency": token_efficiency,
                        "token_efficiency_state": token_state,
                        "role": _text(row.get("role"))[:64],
                        "harness_from": _text(row.get("harness_from"))[:255],
                        "adopted_from": _json(row.get("adopted_from") or []),
                        "doc": _json(row),
                    })
                    counts["per_k"] += 1

                for item in task.get("harness_history") or []:
                    if not isinstance(item, dict):
                        continue
                    self._insert(cur, "harness_history", {
                        "run_id": run_id, "task_id": task_id,
                        "k": _int(item.get("k")),
                        "label": _text(item.get("label"))[:255],
                        "harness_id": _text(item.get("harness_id"))[:191],
                        "adopted": 1 if item.get("adopted") else 0,
                        "doc": _json(item),
                    })

                seen_flags: set[str] = set()
                for row in sorted(
                    (item for item in (task.get("per_k") or []) if isinstance(item, dict)),
                    key=lambda item: _int(item.get("k")),
                ):
                    accepted = row.get("flags") if isinstance(row.get("flags"), list) else []
                    extra = row.get("extra_flags") if isinstance(row.get("extra_flags"), list) else []
                    repeat_flags = set(str(item) for item in (row.get("repeat_flags") or []))
                    unique_flags = set(
                        str(item)
                        for item in (
                            row.get("unique_flags")
                            if isinstance(row.get("unique_flags"), list)
                            else ([] if _int(row.get("k")) == 0 else (row.get("new_flags") or []))
                        )
                    )
                    for flag in accepted + extra:
                        if not flag:
                            continue
                        value = str(flag)
                        status = "unique" if value in unique_flags else "normal"
                        novelty = (
                            "unique"
                            if value in unique_flags
                            else ("repeat" if value in repeat_flags or value in seen_flags else "normal")
                        )
                        title, endpoint = finding_titles.get(value, ("", ""))
                        self._insert(cur, "flags", {
                            "run_id": run_id, "task_id": task_id,
                            "k": _int(row.get("k")),
                            "flag_key": _hash(run_id, task_id, _int(row.get("k")), value),
                            "flag_value": value[:512],
                            "status": status, "novelty": novelty,
                            "finding_title": title[:512], "endpoint": endpoint[:512],
                            "doc": _json({
                                "flag": value, "k": row.get("k"), "task_id": task_id,
                                "status": status, "novelty": novelty,
                                "finding": title, "endpoint": endpoint,
                            }),
                        })
                        counts["flags"] += 1
                        seen_flags.add(value)

            for row in overall.get("per_k") or []:
                if not isinstance(row, dict):
                    continue
                self._insert(cur, "run_per_k", {
                    "run_id": run_id, "k": _int(row.get("k")),
                    "score": _float(row.get("score")),
                    "achieved": _int(row.get("achieved")),
                    "total": _int(row.get("total")),
                    "flags_count": _int(row.get("flags")),
                    "unique_new": _int(row.get("unique_new")),
                    "repeat_count": _int(row.get("repeat_count")),
                    "extra_count": _int(row.get("extra_count")),
                    "refined": _int(row.get("refined")),
                    "tokens": _int(row.get("tokens")),
                    "token_efficiency": row.get("token_efficiency"),
                    "token_efficiency_state": _text(row.get("token_efficiency_state"))[:32],
                    "role": _text(row.get("role"))[:64],
                    "harness_from": _text(row.get("harness_from"))[:255],
                    "adopted_from": _json(row.get("adopted_from") or []),
                    "doc": _json(row),
                })
                counts["run_per_k"] += 1

            for kind, key in (("evidence", "findings"), ("raw", "raw_findings")):
                for finding in overall.get(key) or []:
                    if not isinstance(finding, dict):
                        continue
                    finding_key = _hash(
                        run_id, kind, finding.get("title"), finding.get("endpoint"),
                        finding.get("first_k"),
                    )
                    row = {
                        "run_id": run_id, "finding_key": finding_key, "kind": kind,
                        "title": _text(finding.get("title"))[:512],
                        "endpoint": _text(finding.get("endpoint"))[:512],
                        "owasp": _text(finding.get("owasp"))[:32],
                        "first_k": _int(finding.get("first_k")),
                        "quality": _int(finding.get("quality")),
                        "verified": 1 if finding.get("verified") else 0,
                        "flags": _json(finding.get("flags") or []),
                        "tasks": _json(finding.get("tasks") or []),
                        "doc": _json(finding),
                    }
                    self._insert(cur, "findings", row)
                    counts["findings"] += 1

            if include_artifacts:
                counts["artifacts"] = self._insert_artifacts(cur, run_id, tasks)
                self._delete_orphan_workspace_updates(cur)
        self.conn.commit()
        return counts

    def _insert_artifacts(self, cur, run_id: str, tasks: list[dict]) -> int:
        count = 0
        for task in tasks:
            task_id = _text(task.get("task_id") or task.get("title"))
            for attempt in task.get("attempts") or []:
                if not isinstance(attempt, dict):
                    continue
                workspace = Path(_text(attempt.get("workspace")))
                if not workspace.is_dir():
                    continue
                k = _int(attempt.get("k"))
                candidate = _text(attempt.get("candidate"))[:191]
                files: list[Path] = []
                for root_name in ("artifacts", "history"):
                    root = workspace / root_name
                    if root.is_dir():
                        files.extend(path for path in root.rglob("*") if path.is_file())
                for name in ("AGENTS.md", "task.json", "prompt.txt", "events.jsonl", "opencode.json"):
                    path = workspace / name
                    if path.is_file():
                        files.append(path)
                for path in sorted(set(files)):
                    if path.is_symlink():
                        continue
                    try:
                        data = path.read_bytes()
                    except OSError:
                        continue
                    rel = str(path.relative_to(workspace))
                    content = None
                    if b"\x00" not in data[:4096]:
                        content = data[:MAX_ARTIFACT_BYTES].decode("utf-8", errors="replace")
                    kind = "artifact"
                    if path.name == "report.md":
                        kind = "report"
                    elif path.name == "findings.json":
                        kind = "findings"
                    elif rel.startswith("artifacts/raw/"):
                        kind = "raw"
                    elif path.name.endswith("ledger.jsonl"):
                        kind = "ledger"
                    self._insert(cur, "artifacts", {
                        "run_id": run_id, "task_id": task_id, "k": k,
                        "candidate": candidate,
                        "artifact_key": _hash(run_id, task_id, k, candidate, rel),
                        "kind": kind, "path": rel[:1024],
                        "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                        "content": content,
                        "doc": _json({"path": rel, "size": len(data), "kind": kind}),
                    })
                    count += 1
        return count

    def _delete_orphan_workspace_updates(self, cur) -> None:
        # Workspace updates are project scoped, not run scoped. Remove rows whose
        # project no longer exists so stale guidance does not accumulate.
        cur.execute("SELECT DISTINCT project FROM workspace_updates")
        for row in cur.fetchall() or []:
            project = _text(row.get("project"))
            if not project:
                continue
            marker = Path(project) / ".opencode" / "agent-harness" / "selected-updates.json"
            if not marker.is_file():
                cur.execute("DELETE FROM workspace_updates WHERE project=%s", (project,))

    def sync_workspace_updates(self, project: str | Path) -> int:
        project_path = Path(project)
        marker = project_path / ".opencode" / "agent-harness" / "selected-updates.json"
        if not marker.is_file():
            return 0
        try:
            doc = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return 0
        updates = doc.get("updates") if isinstance(doc, dict) else []
        if not isinstance(updates, list):
            return 0
        project_key = str(project_path)
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM workspace_updates WHERE project=%s", (project_key,))
            count = 0
            for item in updates:
                if not isinstance(item, dict):
                    continue
                update_id = _text(item.get("id"))
                key = _hash(project_key, update_id or item.get("summary"), item.get("edit"))
                self._insert(cur, "workspace_updates", {
                    "project": project_key[:512], "update_key": key,
                    "update_id": update_id[:191], "task": _text(item.get("task"))[:191],
                    "k": _int(item.get("k")), "title": _text(item.get("title"))[:512],
                    "summary": _text(item.get("summary")), "details": _text(item.get("details")),
                    "doc": _json(item),
                })
                count += 1
        self.conn.commit()
        return count

    def replace_events(self, run_id: str, events: list[dict]) -> int:
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM events WHERE run_id=%s", (run_id,))
            count = 0
            for event in events:
                if not isinstance(event, dict):
                    continue
                self._insert_event(cur, run_id, event)
                count += 1
        self.conn.commit()
        return count

    def _insert_event(self, cur, run_id: str, event: dict) -> None:
        at = _text(event.get("at"))
        kind = _text(event.get("type"))
        key = _hash(run_id, at, kind, _json(event))
        self._insert(cur, "events", {
            "run_id": run_id, "event_key": key, "at": at[:40],
            "type": kind[:64], "doc": _json(event),
        }, upsert=True)

    def add_event(self, run_id: str, event: dict) -> None:
        with self.conn.cursor() as cur:
            self._insert_event(cur, run_id, event)
        self.conn.commit()

    def sync_store_run(self, store, run_id: str, *, include_artifacts: bool = True) -> dict:
        doc = store.load(run_id)
        counts = self.upsert_run(doc, include_artifacts=include_artifacts)
        events_path = store.dir(run_id) / "events.jsonl"
        events: list[dict] = []
        if events_path.is_file():
            for line in events_path.read_text(encoding="utf-8", errors="replace").splitlines():
                text = line.strip()
                if not text:
                    continue
                try:
                    item = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict):
                    events.append(item)
        if not events:
            events = [item for item in (doc.get("events") or []) if isinstance(item, dict)]
        counts["events"] = self.replace_events(run_id, events)
        project = _text((doc.get("run") or {}).get("project"))
        counts["workspace_updates"] = self.sync_workspace_updates(project) if project else 0
        return counts

    # -- CRUD -----------------------------------------------------------------
    def list_runs(self, limit: int = 200) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT %s", (int(limit),))
            rows = cur.fetchall() or []
        return [self._parse("runs", row) for row in rows]

    def load_run(self, run_id: str) -> dict | None:
        with self.conn.cursor() as cur:
            cur.execute("SELECT doc FROM runs WHERE run_id=%s", (run_id,))
            row = cur.fetchone()
        if not row:
            return None
        doc = row.get("doc")
        if isinstance(doc, str):
            try:
                return json.loads(doc)
            except json.JSONDecodeError:
                return None
        return doc if isinstance(doc, dict) else None

    def list_rows(self, table: str, *, run_id: str | None = None, limit: int = 200) -> list[dict]:
        self._table(table)
        sql = f"SELECT * FROM `{table}`"
        params: list[Any] = []
        if run_id and "run_id" in self.columns(table):
            sql += " WHERE run_id=%s"
            params.append(run_id)
        order = PRIMARY_KEYS[table]
        sql += f" ORDER BY `{order}` DESC LIMIT %s"
        params.append(int(limit))
        with self.conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall() or []
        return [self._parse(table, row) for row in rows]

    def get_row(self, table: str, row_id: Any) -> dict | None:
        self._table(table)
        pk = PRIMARY_KEYS[table]
        with self.conn.cursor() as cur:
            cur.execute(f"SELECT * FROM `{table}` WHERE `{pk}`=%s", (row_id,))
            row = cur.fetchone()
        return self._parse(table, row) if row else None

    def insert_row(self, table: str, data: dict) -> Any:
        self._table(table)
        row = self._clean(table, data)
        if not row:
            raise ValueError("no known columns in payload")
        with self.conn.cursor() as cur:
            self._insert(cur, table, row, upsert=True)
            new_id = cur.lastrowid
        self.conn.commit()
        return row.get(PRIMARY_KEYS[table]) or new_id

    def update_row(self, table: str, row_id: Any, data: dict) -> int:
        self._table(table)
        pk = PRIMARY_KEYS[table]
        row = self._clean(table, data)
        row.pop(pk, None)
        if not row:
            raise ValueError("no known columns to update")
        assignments = ", ".join(f"`{key}`=%s" for key in row)
        with self.conn.cursor() as cur:
            cur.execute(
                f"UPDATE `{table}` SET {assignments} WHERE `{pk}`=%s",
                tuple(row.values()) + (row_id,),
            )
            changed = cur.rowcount
        self.conn.commit()
        return changed

    def delete_row(self, table: str, row_id: Any) -> int:
        self._table(table)
        pk = PRIMARY_KEYS[table]
        with self.conn.cursor() as cur:
            cur.execute(f"DELETE FROM `{table}` WHERE `{pk}`=%s", (row_id,))
            changed = cur.rowcount
        self.conn.commit()
        return changed

    def delete_run(self, run_id: str) -> int:
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM runs WHERE run_id=%s", (run_id,))
            changed = cur.rowcount
        self.conn.commit()
        return changed

    def stats(self) -> dict[str, int]:
        out: dict[str, int] = {}
        with self.conn.cursor() as cur:
            for table in TABLES:
                cur.execute(f"SELECT COUNT(*) AS n FROM `{table}`")
                row = cur.fetchone()
                out[table] = _int((row or {}).get("n"))
        return out

    def redacted_url(self) -> str:
        cfg = dict(self.config)
        if cfg.get("password"):
            cfg["password"] = "***"
        return "mysql://{user}:{password}@{host}:{port}/{database}".format(**cfg)


def connect() -> Database:
    return Database()
