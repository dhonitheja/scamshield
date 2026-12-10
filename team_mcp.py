"""Team coordinator MCP server: Streamable HTTP on 127.0.0.1:8765/mcp, SQLite WAL state."""
import sqlite3
import time
from pathlib import Path

try:  # mcp >= 2.0 renamed FastMCP -> MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP
    MCP_V2 = True
except ImportError:
    from mcp.server.fastmcp import FastMCP
    MCP_V2 = False

HOST, PORT, PATH = "127.0.0.1", 8765, "/mcp"
DB = Path(__file__).with_name("team_state.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(
  id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open', owner TEXT, result TEXT, updated_at REAL);
CREATE TABLE IF NOT EXISTS locks(path TEXT PRIMARY KEY, owner TEXT NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, sender TEXT, body TEXT, ts REAL);
"""


def db() -> sqlite3.Connection:
    # isolation_level=None -> explicit BEGIN IMMEDIATE for atomic read-modify-write across processes.
    con = sqlite3.connect(DB, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    return con


def _tx(fn):
    """Run fn(con) inside BEGIN IMMEDIATE; commit on success, rollback on error."""
    con = db()
    try:
        con.execute("BEGIN IMMEDIATE")
        out = fn(con)
        con.execute("COMMIT")
        return out
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()


def init_db() -> None:
    con = db()
    con.executescript(SCHEMA)
    con.close()


def _norm(p: str) -> str:
    p = p.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.lower()  # Windows paths are case-insensitive


def claim_task(agent: str, task_id: str = "") -> dict:
    """Atomically claim task_id, or the oldest open task if task_id is empty."""
    def go(con):
        sql, args = ("SELECT * FROM tasks WHERE id=? AND status='open'", (task_id,)) if task_id else \
                    ("SELECT * FROM tasks WHERE status='open' ORDER BY rowid LIMIT 1", ())
        row = con.execute(sql, args).fetchone()
        if not row:
            return {"ok": False, "error": "no matching open task"}
        con.execute("UPDATE tasks SET status='claimed', owner=?, updated_at=? WHERE id=?",
                    (agent, time.time(), row["id"]))
        return {"ok": True, "task": {**dict(row), "status": "claimed", "owner": agent}}
    return _tx(go)


def complete_task(agent: str, task_id: str, result: str = "") -> dict:
    """Mark a task you own as done and release all your file locks."""
    def go(con):
        n = con.execute("UPDATE tasks SET status='done', result=?, updated_at=? "
                        "WHERE id=? AND owner=? AND status='claimed'",
                        (result, time.time(), task_id, agent)).rowcount
        if not n:
            return {"ok": False, "error": "task not claimed by you"}
        con.execute("DELETE FROM locks WHERE owner=?", (agent,))
        return {"ok": True}
    return _tx(go)


def lock_files(agent: str, paths: list[str], ttl_seconds: int = 600) -> dict:
    """All-or-nothing lock on repo-relative paths for ttl_seconds. Re-locking your own paths refreshes TTL."""
    norm = sorted({_norm(p) for p in paths})
    if not norm:
        return {"ok": False, "error": "no paths"}

    def go(con):
        now = time.time()
        con.execute("DELETE FROM locks WHERE expires_at<=?", (now,))
        q = ",".join("?" * len(norm))
        held = con.execute(f"SELECT path, owner, expires_at FROM locks WHERE path IN ({q}) AND owner<>?",
                           (*norm, agent)).fetchall()
        if held:
            return {"ok": False, "conflicts": [dict(r) for r in held]}
        con.executemany("INSERT OR REPLACE INTO locks(path, owner, expires_at) VALUES(?,?,?)",
                        [(p, agent, now + ttl_seconds) for p in norm])
        return {"ok": True, "locked": norm, "expires_at": now + ttl_seconds}
    return _tx(go)


def post_message(agent: str, body: str) -> dict:
    """Broadcast a message to the team."""
    return _tx(lambda con: {"ok": True, "id": con.execute(
        "INSERT INTO messages(sender, body, ts) VALUES(?,?,?)", (agent, body, time.time())).lastrowid})


def read_state(message_limit: int = 50) -> dict:
    """Tasks, unexpired locks, and the most recent messages."""
    con = db()
    try:
        return {
            "tasks": [dict(r) for r in con.execute("SELECT * FROM tasks ORDER BY rowid")],
            "locks": [dict(r) for r in con.execute("SELECT * FROM locks WHERE expires_at>?", (time.time(),))],
            "messages": [dict(r) for r in con.execute(
                "SELECT * FROM (SELECT * FROM messages ORDER BY id DESC LIMIT ?) ORDER BY id", (message_limit,))],
        }
    finally:
        con.close()


def seed_tasks(tasks: list[dict]) -> dict:
    """Add tasks [{id?, title, description?}]. Existing ids are left untouched."""
    def go(con):
        added = 0
        for i, t in enumerate(tasks):
            tid = str(t.get("id") or f"t{int(time.time() * 1000)}-{i}")
            added += con.execute("INSERT OR IGNORE INTO tasks(id, title, description, updated_at) VALUES(?,?,?,?)",
                                 (tid, t["title"], t.get("description", ""), time.time())).rowcount
        return {"ok": True, "added": added}
    return _tx(go)


TOOLS = (claim_task, complete_task, lock_files, post_message, read_state, seed_tasks)


def main() -> None:
    init_db()
    if MCP_V2:
        server = FastMCP("team_coordinator")
    else:
        server = FastMCP("team_coordinator", host=HOST, port=PORT, streamable_http_path=PATH)
    for fn in TOOLS:
        server.tool()(fn)
    if MCP_V2:
        server.run("streamable-http", host=HOST, port=PORT, streamable_http_path=PATH)
    else:
        server.run(transport="streamable-http")


if __name__ == "__main__":
    main()
