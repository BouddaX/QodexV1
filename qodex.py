"""Qodex V1 (by BD7X) — a local Codex-style agent running on Ollama (Qwen models).
Windows PC = brain (GPU inference), remote machine (e.g. Mac) = worker over SSH.
No extra packages needed (Python 3.9+). Run: python qodex.py
Type a task. Special commands: /model NAME  /auto on|off  /history  /forget  /exit
"""
import json
import re
import shlex
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

# ============ DEFAULTS (safe to publish; real values live in config.json) ============
DEFAULTS = {
    "model": "qwen2.5-coder:7b",
    "ollama_url": "http://localhost:11434/api/chat",
    "num_ctx": 32768,            # lower to 16384 if `ollama ps` shows CPU usage
    "keep_alive": "30m",         # keeps the model loaded between requests
    "think": False,              # False = no slow "thinking" tokens (ignored if unsupported)
    "max_steps": 20,
    "workspace": "./agent-workspace",   # PC files the agent may touch
    "ssh_key": "",               # path to your SSH private key, e.g. C:\\Users\\you\\.ssh\\id_ed25519
    "mac_user_host": "",         # e.g. user@192.168.1.25  — leave blank to disable Mac tools
    "mac_dir": "",               # remote project folder, e.g. /Users/you/Desktop/project
    "auto_approve": False,       # True = never ask before writing/running (not recommended)
    "memory_enabled": True,      # remember past tasks across runs of this script
    "memory_max_messages": 60,   # trim stored history to the last N messages (keeps context sane)
}
CONFIG_PATH = Path(__file__).with_name("config.json")


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    else:
        print(f"[setup] No config.json found. Copy config.example.json to config.json "
              f"and fill in your paths. Using defaults for now.")
    return cfg


CFG = load_config()
MODEL = CFG["model"]
OLLAMA_URL = CFG["ollama_url"]
NUM_CTX = CFG["num_ctx"]
KEEP_ALIVE = CFG["keep_alive"]
THINK = CFG["think"]
MAX_STEPS = CFG["max_steps"]

WORKSPACE = Path(CFG["workspace"])
SSH_KEY = CFG["ssh_key"]
MAC = CFG["mac_user_host"]
MAC_DIR = CFG["mac_dir"]
MAC_ENABLED = bool(MAC and MAC_DIR)

AUTO_APPROVE = CFG["auto_approve"]   # toggle live with /auto on
MEMORY_ENABLED = CFG["memory_enabled"]
MEMORY_MAX_MESSAGES = CFG["memory_max_messages"]
MEMORY_PATH = Path(__file__).with_name("memory.json")
# ============================================

WORKSPACE.mkdir(parents=True, exist_ok=True)
WORKSPACE = WORKSPACE.resolve()


# ---------- memory (persists across restarts as short task SUMMARIES, not raw transcripts) ----------
# Bug fix (v1): earlier versions replayed the full raw message list — including
# half-formed tool-call messages produced by the text-fallback parser — back
# into new tasks. The model sometimes picked up that leftover state as if it
# were still mid-task and kept "finishing" old, unrelated work. Storing a
# one-line summary per finished task instead avoids feeding it anything it
# could act on by mistake.
def load_memory() -> list:
    """Return saved task-summary entries: [{"task": ..., "summary": ..., "time": ...}, ...]."""
    if not MEMORY_ENABLED or not MEMORY_PATH.exists():
        return []
    try:
        data = json.loads(MEMORY_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        print("[memory] Couldn't read memory.json — starting fresh.")
        return []


def append_memory(task: str, summary: str) -> None:
    if not MEMORY_ENABLED:
        return
    entries = load_memory()
    entries.append({
        "time": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "task": task[:500],
        "summary": summary[:1000],
    })
    entries = entries[-MEMORY_MAX_MESSAGES:]
    try:
        MEMORY_PATH.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as e:
        print(f"[memory] Couldn't save: {e}")


def memory_as_context() -> str:
    """A short block for the system prompt — past task summaries ONLY, never raw
    tool calls, so the model can reference past work without being tempted to
    silently resume or repeat it."""
    entries = load_memory()
    if not entries:
        return ""
    lines = [f'- "{e["task"]}" -> {e["summary"]}' for e in entries[-10:]]
    return ("\n\nPast completed tasks in this project (for reference only — do NOT "
            "act on these again unless the user explicitly asks you to):\n" + "\n".join(lines))


def forget_memory() -> None:
    if MEMORY_PATH.exists():
        MEMORY_PATH.unlink()
    print("[memory] Cleared. Next task starts with no prior history.")


def show_history() -> None:
    entries = load_memory()
    if not entries:
        print("[memory] Nothing saved yet.")
        return
    for e in entries:
        print(f"  [{e.get('time', '?')}] TASK: {e.get('task', '')}")
        print(f"      -> {e.get('summary', '')}")

_MAC_LINE = (f"- Remote folder (Mac/Linux over SSH): {MAC_DIR}. "
             "Use mac_list / mac_read to inspect it, mac_run to execute there, "
             "mac_copy to move files between it and the workspace."
             if MAC_ENABLED else
             "- No remote machine is configured (config.json has no mac_user_host/mac_dir).")


def build_system_prompt() -> str:
    return f"""You are a coding agent like Codex. You work by calling tools.
Rules:
- Only take actions that directly serve the CURRENT task below. Never invent,
  continue, or "finish" a different or earlier task on your own initiative.
- If the current task is unclear, impossible, or something you must refuse,
  do NOT call any tool. Reply in plain text explaining why, or asking a
  short clarifying question, and stop there.
- Look before you change: list_dir, search_code, read_file first.
- Prefer edit_file for small changes. Use write_file only for new files.
- After changing code, run it or test it and fix errors.
- PC workspace: {WORKSPACE}.
{_MAC_LINE}
- Be brief. When done, answer with a short summary and no tool call.{memory_as_context()}"""


# ---------- helpers ----------
def approve(action: str) -> bool:
    if AUTO_APPROVE:
        print(f"\n[auto] {action}")
        return True
    return input(f"\n[APPROVE?] {action}\n  y/n > ").strip().lower() == "y"


def pc_path(rel: str) -> Path:
    p = (WORKSPACE / rel).resolve()
    if p != WORKSPACE and WORKSPACE not in p.parents:
        raise ValueError("Path is outside the PC workspace")
    return p


def mac_path(rel: str) -> str:
    rel = (rel or ".").replace("\\", "/")
    if rel.startswith("/") or ".." in rel.split("/"):
        raise ValueError("Mac path must be relative and inside the project folder")
    return f"{MAC_DIR}/{rel}"


def ssh(remote_cmd: str, timeout=120) -> str:
    try:
        r = subprocess.run(["ssh", "-i", SSH_KEY, "-o", "BatchMode=yes", MAC, remote_cmd],
                           capture_output=True, text=True, timeout=timeout)
        return (r.stdout + r.stderr)[-8000:] or "(no output)"
    except subprocess.TimeoutExpired:
        return "ERROR: command timed out"


# ---------- PC tools ----------
def list_dir(path: str = ".") -> str:
    p = pc_path(path)
    items = sorted(x.name + ("/" if x.is_dir() else "") for x in p.iterdir())
    return "\n".join(items) or "(empty)"


def read_file(path: str) -> str:
    return pc_path(path).read_text(encoding="utf-8", errors="replace")[:20000]


def write_file(path: str, content: str) -> str:
    if not approve(f"PC write {path} ({len(content)} chars)"):
        return "User denied."
    p = pc_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"Wrote {path}"


def edit_file(path: str, old: str, new: str) -> str:
    p = pc_path(path)
    text = p.read_text(encoding="utf-8")
    n = text.count(old)
    if n == 0:
        return "ERROR: 'old' text not found. Read the file again and copy it exactly."
    if n > 1:
        return f"ERROR: 'old' text appears {n} times. Include more surrounding lines."
    if not approve(f"PC edit {path}: replace {len(old)} chars with {len(new)} chars"):
        return "User denied."
    p.write_text(text.replace(old, new, 1), encoding="utf-8")
    return f"Edited {path}"


def search_code(pattern: str, path: str = ".") -> str:
    base = pc_path(path)
    rx = re.compile(pattern, re.IGNORECASE)
    hits = []
    for f in base.rglob("*"):
        if not f.is_file() or f.stat().st_size > 1_000_000 or ".git" in f.parts:
            continue
        try:
            for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{f.relative_to(WORKSPACE)}:{i}: {line.strip()[:200]}")
                    if len(hits) >= 60:
                        return "\n".join(hits) + "\n(truncated)"
        except (UnicodeDecodeError, OSError):
            continue
    return "\n".join(hits) or "No matches."


def run_command(command: str) -> str:
    if not approve(f"PC command: {command}"):
        return "User denied."
    try:
        r = subprocess.run(command, shell=True, cwd=WORKSPACE, capture_output=True,
                           text=True, timeout=120)
        return (r.stdout + r.stderr)[-8000:] or "(no output)"
    except subprocess.TimeoutExpired:
        return "ERROR: command timed out"


# ---------- remote (Mac/Linux over SSH) tools ----------
def _require_mac():
    if not MAC_ENABLED:
        raise RuntimeError("No remote machine configured. Set mac_user_host and mac_dir in config.json.")


def mac_list(path: str = ".") -> str:
    _require_mac()
    return ssh(f"ls -la {shlex.quote(mac_path(path))}")


def mac_read(path: str) -> str:
    _require_mac()
    return ssh(f"head -c 20000 {shlex.quote(mac_path(path))}")


def mac_run(command: str) -> str:
    _require_mac()
    if not approve(f"Remote command (in project folder): {command}"):
        return "User denied."
    return ssh(f"cd {shlex.quote(MAC_DIR)} && {command}")


def mac_copy(direction: str, pc_file: str, mac_file: str) -> str:
    """direction: 'push' (PC -> remote) or 'pull' (remote -> PC)."""
    _require_mac()
    if direction not in ("push", "pull"):
        return "ERROR: direction must be 'push' or 'pull'"
    local, remote = str(pc_path(pc_file)), f"{MAC}:{mac_path(mac_file)}"
    if not approve(f"scp {direction}: {pc_file} <-> {mac_file}"):
        return "User denied."
    args = [local, remote] if direction == "push" else [remote, local]
    try:
        r = subprocess.run(["scp", "-i", SSH_KEY, "-r", *args],
                           capture_output=True, text=True, timeout=300)
        return (r.stdout + r.stderr) or "Copied."
    except subprocess.TimeoutExpired:
        return "ERROR: copy timed out"


FUNCS = {f.__name__: f for f in (list_dir, read_file, write_file, edit_file, search_code,
                                  run_command, mac_list, mac_read, mac_run, mac_copy)}

S = {"type": "string"}


def tool(name, desc, props, required):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": required}}}


TOOLS = [
    tool("list_dir", "List files in the local workspace folder", {"path": S}, []),
    tool("read_file", "Read a text file from the local workspace", {"path": S}, ["path"]),
    tool("write_file", "Create or overwrite a local workspace file", {"path": S, "content": S}, ["path", "content"]),
    tool("edit_file", "Replace one exact text block in a local workspace file", {"path": S, "old": S, "new": S}, ["path", "old", "new"]),
    tool("search_code", "Regex search through local workspace files", {"pattern": S, "path": S}, ["pattern"]),
    tool("run_command", "Run a shell command locally (cwd = workspace)", {"command": S}, ["command"]),
]

if MAC_ENABLED:
    TOOLS += [
        tool("mac_list", "List a folder on the remote machine (relative to its project folder)", {"path": S}, []),
        tool("mac_read", "Read a file on the remote machine (relative to its project folder)", {"path": S}, ["path"]),
        tool("mac_run", "Run a shell command on the remote machine, in its project folder", {"command": S}, ["command"]),
        tool("mac_copy", "Copy a file between the local workspace and the remote project folder",
             {"direction": {"type": "string", "enum": ["push", "pull"]}, "pc_file": S, "mac_file": S},
             ["direction", "pc_file", "mac_file"]),
    ]


# ---------- model loop ----------
def chat(messages):
    payload = {"model": MODEL, "messages": messages, "tools": TOOLS, "stream": False,
               "keep_alive": KEEP_ALIVE, "options": {"num_ctx": NUM_CTX}}
    if THINK is not None:
        payload["think"] = THINK
    for attempt in range(2):
        req = urllib.request.Request(OLLAMA_URL, json.dumps(payload).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=900) as resp:
                return json.loads(resp.read())["message"]
        except urllib.error.HTTPError as e:
            if attempt == 0 and "think" in payload:
                payload.pop("think")      # model doesn't support the think option
                continue
            raise RuntimeError(f"Ollama error {e.code}: {e.read().decode()[:300]}")


def parse_text_tool_calls(content: str):
    """Fallback: this model's chat template wraps calls in <tool_call>...</tool_call>
    tags, which Ollama should parse into structured tool_calls automatically. If it
    doesn't (e.g. an older Ollama build), parse the tags here. Falls back to a bare
    JSON scan for models that skip the tags entirely."""
    calls = []
    tagged = re.findall(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", content, re.DOTALL)
    blocks = tagged or re.findall(r'(\{\s*"name"\s*:\s*"\w+"\s*,\s*"arguments"\s*:\s*\{.*?\}\s*\})',
                                  content, re.DOTALL)
    for block in blocks:
        try:
            parsed = json.loads(block)
        except json.JSONDecodeError:
            continue
        name = parsed.get("name")
        if name not in FUNCS:
            continue
        calls.append({"function": {"name": name, "arguments": parsed.get("arguments", {})}})
    return calls


def run_task(task: str):
    # Fresh system prompt every task: picks up the latest memory_as_context()
    # and never carries forward raw tool-call messages from earlier tasks.
    messages = [{"role": "system", "content": build_system_prompt()},
                {"role": "user", "content": task}]
    for _ in range(MAX_STEPS):
        msg = chat(messages)
        messages.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            text_calls = parse_text_tool_calls(msg.get("content", ""))
            if not text_calls:
                final = msg.get("content", "")
                print("\nAGENT:", final)
                append_memory(task, final or "(no tool calls; no text reply)")
                return
            print("\n[note] model printed tool calls as text instead of using real tool calling; parsed them anyway")
            calls = text_calls
        for c in calls:
            name = c["function"]["name"]
            args = c["function"].get("arguments") or {}
            if isinstance(args, str):
                args = json.loads(args)
            print(f"\n> {name}({json.dumps(args)[:300]})")
            try:
                result = FUNCS[name](**args) if name in FUNCS else f"ERROR: unknown tool {name}"
            except Exception as e:
                result = f"ERROR: {e}"
            print(str(result)[:600])
            messages.append({"role": "tool", "tool_name": name, "content": str(result)})
    print("\nStopped: reached MAX_STEPS.")
    append_memory(task, "(stopped: reached MAX_STEPS without a final answer)")


BANNER = """
\033[96m   ___  ___  ____  _______  __
  / _ \\/ _ \\/ __ \\/ __/ _ \\/ /
 / // / // / /_/ / _// // /__
/____/____/\\____/___/\\___/____/\033[0m
"""

if __name__ == "__main__":
    import os
    os.system("")  # enables ANSI colors in Windows terminals (Windows Terminal/PowerShell)

    remote = MAC if MAC_ENABLED else "none configured"
    mem_note = f"{len(load_memory())} saved tasks" if MEMORY_ENABLED else "off"
    print(BANNER)
    print(f"\033[92mQodex V1 by BD7X ready\033[0m | model={MODEL} | ctx={NUM_CTX} | "
          f"auto-approve={AUTO_APPROVE} | remote={remote} | memory={mem_note}")
    print("Commands: /model NAME   /auto on|off   /history   /forget   /exit")
    while True:
        t = input("\nTASK > ").strip()
        if not t:
            continue
        if t in ("/exit", "exit", "quit"):
            break
        if t.startswith("/model "):
            MODEL = t.split(maxsplit=1)[1]
            print("Model set to", MODEL)
            continue
        if t.startswith("/auto "):
            AUTO_APPROVE = t.endswith("on")
            print("Auto-approve:", AUTO_APPROVE)
            continue
        if t == "/history":
            show_history()
            continue
        if t == "/forget":
            forget_memory()
            continue
        try:
            run_task(t)
        except Exception as e:
            print("ERROR:", e)