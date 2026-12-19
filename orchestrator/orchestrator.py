#!/usr/bin/env python3
"""Minimal multi-agent orchestrator: SQLite state, leases, file locks, quota, handoffs.

Stdlib only. State lives in a local SQLite DB (default orchestrator/state.db,
git-ignored). GitHub Issues are the source of truth for tasks; this tool tracks
who holds what, for how long, and what happens when an agent runs out of quota
or disappears.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
    name TEXT PRIMARY KEY,
    role TEXT NOT NULL DEFAULT 'dev',
    quota_remaining REAL,
    quota_reset_at REAL,
    status TEXT NOT NULL DEFAULT 'idle',
    last_seen REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    url TEXT,
    status TEXT NOT NULL DEFAULT 'queued',
    priority INTEGER NOT NULL DEFAULT 0,
    branch TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS leases (
    task_id TEXT PRIMARY KEY REFERENCES tasks(id),
    agent TEXT NOT NULL REFERENCES agents(name),
    claimed_at REAL NOT NULL,
    heartbeat_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS file_locks (
    path TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    agent TEXT NOT NULL,
    locked_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS handoffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    agent TEXT NOT NULL,
    reason TEXT NOT NULL,
    path TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL,
    at REAL NOT NULL
);
"""

DEFAULT_LEASE_SECONDS = 1800
QUOTA_SOFT_THRESHOLD = 15.0  # percent; below this, hand off instead of starting new work


class OrchestratorError(Exception):
    pass


def now() -> float:
    return time.time()


def connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn


def log_event(conn, kind, detail):
    conn.execute("INSERT INTO events(kind, detail, at) VALUES (?,?,?)", (kind, detail, now()))


def expire_leases(conn, at=None):
    """Requeue tasks whose lease expired; drop their file locks. Returns expired task ids."""
    at = now() if at is None else at
    rows = conn.execute("SELECT task_id, agent FROM leases WHERE expires_at <= ?", (at,)).fetchall()
    expired = []
    for row in rows:
        conn.execute("DELETE FROM leases WHERE task_id=?", (row["task_id"],))
        conn.execute("DELETE FROM file_locks WHERE task_id=?", (row["task_id"],))
        conn.execute(
            "UPDATE tasks SET status='queued', updated_at=? WHERE id=? AND status='claimed'",
            (at, row["task_id"]),
        )
        conn.execute("UPDATE agents SET status='idle' WHERE name=?", (row["agent"],))
        log_event(conn, "lease_expired", f"{row['task_id']} held by {row['agent']}")
        expired.append(row["task_id"])
    return expired


def register_agent(conn, name, role="dev"):
    conn.execute(
        "INSERT INTO agents(name, role, last_seen) VALUES (?,?,?) "
        "ON CONFLICT(name) DO UPDATE SET role=excluded.role, last_seen=excluded.last_seen",
        (name, role, now()),
    )
    log_event(conn, "agent_registered", f"{name} ({role})")


def add_task(conn, task_id, title, source="manual", url=None, priority=0, branch=None):
    conn.execute(
        "INSERT INTO tasks(id,title,source,url,priority,branch,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET title=excluded.title, url=excluded.url, updated_at=excluded.updated_at",
        (task_id, title, source, url, priority, branch, now(), now()),
    )


def claim(conn, agent, task_id=None, lease_seconds=DEFAULT_LEASE_SECONDS):
    """Atomically claim a specific task, or the highest-priority queued one."""
    expire_leases(conn)
    agent_row = conn.execute("SELECT * FROM agents WHERE name=?", (agent,)).fetchone()
    if agent_row is None:
        raise OrchestratorError(f"agent not registered: {agent}")
    if agent_row["quota_remaining"] is not None and agent_row["quota_remaining"] < QUOTA_SOFT_THRESHOLD:
        raise OrchestratorError(
            f"agent {agent} quota {agent_row['quota_remaining']}% below soft threshold "
            f"{QUOTA_SOFT_THRESHOLD}%; hand off instead of claiming"
        )
    if task_id is None:
        row = conn.execute(
            "SELECT id FROM tasks WHERE status='queued' ORDER BY priority DESC, created_at ASC LIMIT 1"
        ).fetchone()
        if row is None:
            raise OrchestratorError("no queued task")
        task_id = row["id"]
    cur = conn.execute(
        "UPDATE tasks SET status='claimed', updated_at=? WHERE id=? AND status='queued'",
        (now(), task_id),
    )
    if cur.rowcount == 0:
        raise OrchestratorError(f"task not claimable (missing or already held): {task_id}")
    t = now()
    conn.execute(
        "INSERT INTO leases(task_id,agent,claimed_at,heartbeat_at,expires_at) VALUES (?,?,?,?,?)",
        (task_id, agent, t, t, t + lease_seconds),
    )
    conn.execute("UPDATE agents SET status='working', last_seen=? WHERE name=?", (t, agent))
    log_event(conn, "claimed", f"{task_id} by {agent}")
    return task_id


def _held_lease(conn, agent, task_id):
    row = conn.execute("SELECT * FROM leases WHERE task_id=?", (task_id,)).fetchone()
    if row is None:
        raise OrchestratorError(f"no active lease for task {task_id}")
    if row["agent"] != agent:
        raise OrchestratorError(f"task {task_id} held by {row['agent']}, not {agent}")
    return row


def heartbeat(conn, agent, task_id, lease_seconds=DEFAULT_LEASE_SECONDS):
    expire_leases(conn)
    _held_lease(conn, agent, task_id)
    t = now()
    conn.execute(
        "UPDATE leases SET heartbeat_at=?, expires_at=? WHERE task_id=?",
        (t, t + lease_seconds, task_id),
    )
    conn.execute("UPDATE agents SET last_seen=? WHERE name=?", (t, agent))
    return t + lease_seconds


def lock_files(conn, agent, task_id, paths):
    expire_leases(conn)
    _held_lease(conn, agent, task_id)
    normalized = [str(Path(p).as_posix()).lstrip("./") for p in paths]
    for p in normalized:
        row = conn.execute("SELECT * FROM file_locks WHERE path=?", (p,)).fetchone()
        if row is not None and row["task_id"] != task_id:
            raise OrchestratorError(f"file locked by {row['agent']} for {row['task_id']}: {p}")
    for p in normalized:
        conn.execute(
            "INSERT INTO file_locks(path,task_id,agent,locked_at) VALUES (?,?,?,?) "
            "ON CONFLICT(path) DO NOTHING",
            (p, task_id, agent, now()),
        )
    log_event(conn, "files_locked", f"{task_id}: {', '.join(normalized)}")
    return normalized


def unlock_files(conn, agent, task_id, paths=None):
    _held_lease(conn, agent, task_id)
    if paths:
        for p in paths:
            conn.execute(
                "DELETE FROM file_locks WHERE path=? AND task_id=?",
                (str(Path(p).as_posix()).lstrip("./"), task_id),
            )
    else:
        conn.execute("DELETE FROM file_locks WHERE task_id=?", (task_id,))


def set_quota(conn, agent, remaining_percent, reset_at=None):
    if conn.execute("SELECT 1 FROM agents WHERE name=?", (agent,)).fetchone() is None:
        raise OrchestratorError(f"agent not registered: {agent}")
    conn.execute(
        "UPDATE agents SET quota_remaining=?, quota_reset_at=?, last_seen=? WHERE name=?",
        (remaining_percent, reset_at, now(), agent),
    )
    log_event(conn, "quota", f"{agent}: {remaining_percent}% remaining")


def finish(conn, agent, task_id, status):
    """status: done | queued (release back) | blocked"""
    if status not in ("done", "queued", "blocked"):
        raise OrchestratorError(f"invalid finish status: {status}")
    _held_lease(conn, agent, task_id)
    conn.execute("DELETE FROM leases WHERE task_id=?", (task_id,))
    conn.execute("DELETE FROM file_locks WHERE task_id=?", (task_id,))
    conn.execute("UPDATE tasks SET status=?, updated_at=? WHERE id=?", (status, now(), task_id))
    conn.execute("UPDATE agents SET status='idle', last_seen=? WHERE name=?", (now(), agent))
    log_event(conn, "finished", f"{task_id} -> {status} by {agent}")


def create_handoff(conn, agent, task_id, reason, out_dir, done="", next_step="", failing_tests="", branch="", commit=""):
    """Write HANDOFF.md + HANDOFF.json, release the lease, requeue the task."""
    _held_lease(conn, agent, task_id)
    task = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    locks = [r["path"] for r in conn.execute("SELECT path FROM file_locks WHERE task_id=?", (task_id,))]
    data = {
        "task_id": task_id,
        "title": task["title"],
        "url": task["url"],
        "agent": agent,
        "reason": reason,
        "branch": branch or task["branch"] or "",
        "last_commit": commit,
        "done": done,
        "failing_tests": failing_tests,
        "next_step": next_step,
        "locked_files": locks,
        "created_at": now(),
    }
    out = Path(out_dir) / task_id.replace("/", "_")
    out.mkdir(parents=True, exist_ok=True)
    (out / "HANDOFF.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md = [
        f"# Handoff: {task_id} — {task['title']}",
        "",
        f"- Lý do bàn giao: {reason}",
        f"- Agent trước: {agent}",
        f"- Issue: {task['url'] or '(không có)'}",
        f"- Branch: {data['branch'] or '(chưa có)'}",
        f"- Commit gần nhất: {commit or '(chưa có)'}",
        f"- File đang khóa: {', '.join(locks) if locks else '(không)'}",
        "",
        "## Đã xong",
        done or "(chưa ghi)",
        "",
        "## Test đang hỏng",
        failing_tests or "(không)",
        "",
        "## Bước tiếp theo",
        next_step or "(chưa ghi)",
        "",
    ]
    (out / "HANDOFF.md").write_text("\n".join(md), encoding="utf-8")
    conn.execute(
        "INSERT INTO handoffs(task_id,agent,reason,path,created_at) VALUES (?,?,?,?,?)",
        (task_id, agent, reason, str(out), now()),
    )
    if reason == "quota":
        conn.execute("UPDATE agents SET status='cooldown' WHERE name=?", (agent,))
    finish(conn, agent, task_id, "queued")
    if reason == "quota":
        conn.execute("UPDATE agents SET status='cooldown' WHERE name=?", (agent,))
    log_event(conn, "handoff", f"{task_id} by {agent}: {reason} -> {out}")
    return str(out)


def sync_github_issues(conn, owner, repo, issues=None):
    """Import open issues as tasks. `issues` injectable for tests; else GitHub REST API."""
    if issues is None:
        url = f"https://api.github.com/repos/{owner}/{repo}/issues?state=open&per_page=100"
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                    "User-Agent": "elementals-orchestrator"})
        token = os.environ.get("GITHUB_TOKEN")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(req, timeout=30) as resp:
            issues = json.loads(resp.read().decode("utf-8"))
    count = 0
    for issue in issues:
        if "pull_request" in issue:
            continue
        add_task(conn, f"issue-{issue['number']}", issue["title"], source="github",
                 url=issue.get("html_url"))
        count += 1
    log_event(conn, "sync_issues", f"{owner}/{repo}: {count} open issues")
    return count


def status_report(conn):
    expire_leases(conn)
    report = {
        "agents": [dict(r) for r in conn.execute("SELECT * FROM agents ORDER BY name")],
        "tasks": [dict(r) for r in conn.execute("SELECT * FROM tasks ORDER BY priority DESC, created_at")],
        "leases": [dict(r) for r in conn.execute("SELECT * FROM leases")],
        "file_locks": [dict(r) for r in conn.execute("SELECT * FROM file_locks ORDER BY path")],
        "handoffs": [dict(r) for r in conn.execute("SELECT * FROM handoffs ORDER BY id DESC LIMIT 10")],
    }
    return report


def print_status(report):
    print("== Agents ==")
    for a in report["agents"]:
        quota = "?" if a["quota_remaining"] is None else f"{a['quota_remaining']}%"
        print(f"- {a['name']} ({a['role']}) status={a['status']} quota={quota}")
    print("== Tasks ==")
    leases = {l["task_id"]: l for l in report["leases"]}
    for t in report["tasks"]:
        holder = leases.get(t["id"], {}).get("agent", "-")
        print(f"- {t['id']} [{t['status']}] {t['title']} (holder: {holder})")
    print("== File locks ==")
    for lock in report["file_locks"]:
        print(f"- {lock['path']} -> {lock['task_id']} ({lock['agent']})")
    if report["handoffs"]:
        print("== Recent handoffs ==")
        for h in report["handoffs"]:
            print(f"- {h['task_id']} by {h['agent']}: {h['reason']} -> {h['path']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Minimal multi-agent orchestrator")
    parser.add_argument("--db", default=str(Path(__file__).parent / "state.db"))
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init")
    p = sub.add_parser("sync-issues"); p.add_argument("--owner", required=True); p.add_argument("--repo", required=True)
    p = sub.add_parser("add-task"); p.add_argument("id"); p.add_argument("title"); p.add_argument("--priority", type=int, default=0)
    p = sub.add_parser("register"); p.add_argument("agent"); p.add_argument("--role", default="dev")
    p = sub.add_parser("claim"); p.add_argument("agent"); p.add_argument("--task"); p.add_argument("--lease-seconds", type=int, default=DEFAULT_LEASE_SECONDS)
    p = sub.add_parser("heartbeat"); p.add_argument("agent"); p.add_argument("task"); p.add_argument("--lease-seconds", type=int, default=DEFAULT_LEASE_SECONDS)
    p = sub.add_parser("lock"); p.add_argument("agent"); p.add_argument("task"); p.add_argument("paths", nargs="+")
    p = sub.add_parser("unlock"); p.add_argument("agent"); p.add_argument("task"); p.add_argument("paths", nargs="*")
    p = sub.add_parser("quota"); p.add_argument("agent"); p.add_argument("remaining", type=float); p.add_argument("--reset-at", type=float)
    p = sub.add_parser("finish"); p.add_argument("agent"); p.add_argument("task"); p.add_argument("--status", default="done", choices=["done", "queued", "blocked"])
    p = sub.add_parser("handoff"); p.add_argument("agent"); p.add_argument("task")
    p.add_argument("--reason", default="quota", choices=["quota", "interrupted", "blocked"])
    p.add_argument("--out", default=str(Path(__file__).parent / "handoffs"))
    p.add_argument("--done", default=""); p.add_argument("--next", dest="next_step", default="")
    p.add_argument("--failing-tests", default=""); p.add_argument("--branch", default=""); p.add_argument("--commit", default="")
    sub.add_parser("expire")
    p = sub.add_parser("status"); p.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    conn = connect(args.db)
    try:
        with conn:
            if args.cmd == "init":
                print(f"initialized {args.db}")
            elif args.cmd == "sync-issues":
                print(f"synced {sync_github_issues(conn, args.owner, args.repo)} open issues")
            elif args.cmd == "add-task":
                add_task(conn, args.id, args.title, priority=args.priority); print(f"task {args.id} queued")
            elif args.cmd == "register":
                register_agent(conn, args.agent, args.role); print(f"agent {args.agent} registered")
            elif args.cmd == "claim":
                print(f"claimed {claim(conn, args.agent, args.task, args.lease_seconds)}")
            elif args.cmd == "heartbeat":
                print(f"lease extended to {heartbeat(conn, args.agent, args.task, args.lease_seconds):.0f}")
            elif args.cmd == "lock":
                print("locked: " + ", ".join(lock_files(conn, args.agent, args.task, args.paths)))
            elif args.cmd == "unlock":
                unlock_files(conn, args.agent, args.task, args.paths or None); print("unlocked")
            elif args.cmd == "quota":
                set_quota(conn, args.agent, args.remaining, args.reset_at); print(f"quota {args.agent}={args.remaining}%")
            elif args.cmd == "finish":
                finish(conn, args.agent, args.task, args.status); print(f"{args.task} -> {args.status}")
            elif args.cmd == "handoff":
                path = create_handoff(conn, args.agent, args.task, args.reason, args.out,
                                      done=args.done, next_step=args.next_step,
                                      failing_tests=args.failing_tests, branch=args.branch, commit=args.commit)
                print(f"handoff written to {path}; task requeued")
            elif args.cmd == "expire":
                print("expired: " + (", ".join(expire_leases(conn)) or "(none)"))
            elif args.cmd == "status":
                report = status_report(conn)
                print(json.dumps(report, indent=2, ensure_ascii=False) if args.json else "", end="")
                if not args.json:
                    print_status(report)
    except OrchestratorError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
