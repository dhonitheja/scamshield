"""Run Gemini CLI, Claude Code and Codex CLI in parallel git worktrees, coordinated via team_mcp.py.

Usage (run from repo root, on the branch you want merged into, e.g. main):
    .venv\\Scripts\\python parallel_team.py "goal for the team" [--tasks tasks.json] [--timeout 3600]

Flow: start MCP server -> seed tasks -> create/refresh worktrees (../wt-<agent>) ->
run agents in parallel -> merge team/<agent> branches (Claude resolves conflicts) ->
pytest / npm test gate (reset --hard to baseline_sha on failure) -> fast-forward worktrees.
"""
import argparse
import json
import shutil
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import team_mcp

ROOT = Path(__file__).resolve().parent
MCP_URL = f"http://{team_mcp.HOST}:{team_mcp.PORT}{team_mcp.PATH}"
AGENTS = ("gemini", "claude", "codex")


def run(cmd, cwd=ROOT, check=True, **kw) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, cwd=cwd, text=True, encoding="utf-8", errors="replace",
                       capture_output=True, **kw)
    if check and r.returncode:
        raise RuntimeError(f"{cmd} failed ({r.returncode}):\n{r.stdout}\n{r.stderr}")
    return r


def git(*args, cwd=ROOT, check=True) -> str:
    return run(["git", *args], cwd=cwd, check=check).stdout.strip()


def exe(name: str) -> str:
    # npm shims on Windows are .cmd files; shutil.which resolves PATHEXT.
    path = shutil.which(name)
    if not path:
        raise SystemExit(f"'{name}' not found on PATH")
    return path


def port_open() -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((team_mcp.HOST, team_mcp.PORT)) == 0


def start_server():
    if port_open():
        print(f"[mcp] reusing server already on {MCP_URL}")
        return None
    proc = subprocess.Popen([sys.executable, str(ROOT / "team_mcp.py")], cwd=ROOT)
    for _ in range(100):
        if port_open():
            print(f"[mcp] started on {MCP_URL} (pid {proc.pid})")
            return proc
        if proc.poll() is not None:
            raise SystemExit("team_mcp.py exited early; is 'mcp' installed in this interpreter?")
        time.sleep(0.2)
    proc.terminate()
    raise SystemExit("team_mcp.py did not open its port in 20s")


def worktree(name: str, base: str) -> Path:
    path = (ROOT.parent / f"wt-{name}").resolve()
    branch = f"team/{name}"
    if path.exists():
        # Reused worktree: must be clean; bring it up to the current base.
        if git("status", "--porcelain", cwd=path):
            raise SystemExit(f"{path} has uncommitted changes; commit or clean it first")
        git("merge", "--ff-only", base, cwd=path, check=False)
    else:
        git("worktree", "add", "-B", branch, str(path), base)
    return path


def prompt_for(name: str, goal: str) -> str:
    return f"""You are agent "{name}" on a 3-agent team (gemini, claude, codex) working in parallel,
each in its own git worktree (yours is the current directory, branch team/{name}).

TEAM GOAL:
{goal}

Coordinate ONLY through the `team_coordinator` MCP server tools, always passing agent="{name}":
1. read_state() to see tasks, locks and messages. If there are no tasks at all, break the goal into
   small independent tasks and call seed_tasks(tasks=[{{"title": ..., "description": ...}}]).
2. claim_task(agent="{name}") to take the next open task (or pass task_id).
3. lock_files(agent="{name}", paths=[...repo-relative paths...]) BEFORE editing. If it reports conflicts,
   pick other work or post_message and retry later. Never edit files locked by another agent.
4. Implement the task, run relevant tests, then `git add -A` and `git commit` on your branch.
5. complete_task(agent="{name}", task_id=..., result="<short summary>"), which releases your locks.
6. Repeat from step 1 until no open tasks remain, then stop.
Use post_message for anything other agents need to know. Do not push, merge, or switch branches."""


def agent_cmd(name: str) -> list[str]:
    # Prompt is passed on stdin: avoids cmd.exe quoting/newline mangling of .cmd shims on Windows.
    if name == "gemini":
        return [exe("gemini"), "--yolo", "-p", "Follow the instructions above."]
    if name == "claude":
        return [exe("claude"), "-p", "--dangerously-skip-permissions",
                "--mcp-config", str(ROOT / ".mcp.json")]
    if name == "codex":
        # Bypass sandbox: worktree .git metadata lives outside the workspace, so commits fail under it.
        return [exe("codex"), "exec", "--dangerously-bypass-approvals-and-sandbox",
                "-c", f'mcp_servers.team_coordinator.url="{MCP_URL}"', "-"]
    raise ValueError(name)


def run_agent(name: str, path: Path, goal: str, timeout: int) -> tuple[str, int]:
    print(f"[{name}] starting in {path}")
    try:
        r = run(agent_cmd(name), cwd=path, check=False, input=prompt_for(name, goal), timeout=timeout)
        code, out = r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired as e:
        code, out = -1, f"timed out after {timeout}s\n{e.stdout or ''}"
    # Safety net: keep any uncommitted work.
    if git("status", "--porcelain", cwd=path):
        git("add", "-A", cwd=path)
        git("commit", "-m", f"team({name}): auto-commit uncommitted work", cwd=path, check=False)
    tail = "\n".join(str(out).splitlines()[-25:])
    print(f"[{name}] exit {code}\n{tail}\n[{name}] ----")
    return name, code


def unresolved() -> list[str]:
    return git("diff", "--name-only", "--diff-filter=U").splitlines()


def merge_branch(name: str) -> bool:
    branch = f"team/{name}"
    if run(["git", "merge", "--no-ff", "--no-edit", branch], check=False).returncode == 0:
        print(f"[merge] {branch} merged cleanly (or already up to date)")
        return True
    files = unresolved()
    if not files:
        print(f"[merge] {branch} failed for a non-conflict reason; aborting it")
        git("merge", "--abort", check=False)
        return False
    print(f"[merge] {branch} conflicts in {files}; asking Claude Code to resolve")
    prompt = (f"A `git merge {branch}` in this repo stopped with conflicts in: {', '.join(files)}.\n"
              "Resolve every conflict so both sides' intent is preserved, remove all conflict markers, "
              "and `git add` each resolved file. Do NOT commit, abort the merge, or touch other files.")
    run([exe("claude"), "-p", "--dangerously-skip-permissions"], check=False, input=prompt, timeout=1800)
    markers = run(["git", "grep", "-l", "-E", "^(<<<<<<<|>>>>>>>) ", "--", *files], check=False).stdout.strip()
    if unresolved() or markers:
        print(f"[merge] Claude could not fully resolve {branch}; aborting this merge")
        git("merge", "--abort", check=False)
        return False
    git("commit", "--no-edit")
    print(f"[merge] {branch} merged after conflict resolution")
    return True


def test_command() -> list[str] | None:
    pkg = ROOT / "package.json"
    if pkg.exists() and json.loads(pkg.read_text(encoding="utf-8")).get("scripts", {}).get("test"):
        return [exe("npm"), "test"]
    has_py_tests = any(ROOT.glob("tests")) or any(ROOT.glob("test_*.py")) or any(ROOT.glob("*_test.py")) \
        or (ROOT / "pytest.ini").exists()
    return [sys.executable, "-m", "pytest", "-q"] if has_py_tests else None


def test_gate(baseline_sha: str) -> bool:
    cmd = test_command()
    if not cmd:
        print("[gate] no pytest/npm tests found; skipping gate")
        return True
    print(f"[gate] running {' '.join(cmd)}")
    r = run(cmd, check=False, timeout=3600)
    if r.returncode in (0, 5):  # pytest 5 = no tests collected
        print("[gate] passed")
        return True
    (ROOT / "MERGE_TEST_FAILURE.log").write_text(f"$ {' '.join(cmd)}\n{r.stdout}\n{r.stderr}", encoding="utf-8")
    git("reset", "--hard", baseline_sha)
    print(f"[gate] FAILED; reset to baseline {baseline_sha[:10]}. See MERGE_TEST_FAILURE.log. "
          "Agent work is still on team/* branches.")
    return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("goal")
    ap.add_argument("--tasks", help="JSON file: [{id?, title, description?}, ...]")
    ap.add_argument("--timeout", type=int, default=3600, help="per-agent timeout in seconds")
    ap.add_argument("--agents", default=",".join(AGENTS))
    args = ap.parse_args()
    agents = [a.strip() for a in args.agents.split(",") if a.strip()]

    base = git("rev-parse", "--abbrev-ref", "HEAD")
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("Commit or stash tracked changes before running the team.")
    baseline_sha = git("rev-parse", "HEAD")
    print(f"[team] base={base} baseline_sha={baseline_sha[:10]}")

    team_mcp.init_db()
    if args.tasks:
        print("[team] seeded", team_mcp.seed_tasks(json.loads(Path(args.tasks).read_text(encoding="utf-8"))))

    server = start_server()
    try:
        paths = {a: worktree(a, base) for a in agents}
        with ThreadPoolExecutor(max_workers=len(agents)) as pool:
            results = list(pool.map(lambda a: run_agent(a, paths[a], args.goal, args.timeout), agents))
        print("[team] agent exits:", dict(results))

        merged = [a for a in agents if merge_branch(a)]
        if merged and test_gate(baseline_sha):
            for a in agents:
                r = run(["git", "merge", "--ff-only", base], cwd=paths[a], check=False)
                print(f"[ff] wt-{a}: {'ok' if r.returncode == 0 else 'skipped (diverged: ' + r.stderr.strip() + ')'}")
        print("[team] state:", json.dumps(team_mcp.read_state(message_limit=10), indent=1, default=str))
    finally:
        if server:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    main()
