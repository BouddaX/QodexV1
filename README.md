# -> Qodex by BD7X

A small, local, Codex-style coding agent that runs entirely on your own machine
through [Ollama](https://ollama.com). No API keys, no cloud calls, no cost per
token. It reads and edits files, runs shell commands, and — if you give it an
SSH target — can act on a second machine too (for example, a Mac on the same
network).

## Why

Codex-style agents are usually tied to a paid cloud API. Qodex is a single
Python file that gives a local model (Qwen 2.5 Coder, Qwen 3.5, or anything
else Ollama can run) the same basic loop: read the task → call a tool → see
the result → decide the next step → repeat until done.

## What it can do

- `list_dir`, `read_file` — inspect the workspace
- `write_file` — create or fully overwrite a file
- `edit_file` — replace one exact block of a file (cheaper and safer than a
  full rewrite for small changes)
- `search_code` — regex search across the workspace
- `run_command` — run a shell command in the workspace

With a remote machine configured in `config.json`:

- `mac_list`, `mac_read` — inspect the remote folder (read-only, no prompt)
- `mac_run` — run a command there
- `mac_copy` — push/pull files between the local workspace and the remote
  folder

Every file write, edit, and command asks for a `y/n` confirmation by default.
Despite the name, "Mac" tools work with any SSH target (Linux boxes included).

## Requirements

- Python 3.9+
- [Ollama](https://ollama.com) installed and running
- A tool-calling-capable model, e.g.:
  ```
  ollama pull qwen2.5-coder:7b
  ```
- (Optional, for the remote tools) SSH key-based login already working to the
  target machine — see [docs/ssh-setup.md](docs/ssh-setup.md)

## Setup

```bash
git clone https://github.com/<your-username>/qodex.git
cd qodex
cp config.example.json config.json
```

Edit `config.json`:

```json
{
  "model": "qwen2.5-coder:7b",
  "workspace": "./agent-workspace",
  "ssh_key": "C:\\Users\\you\\.ssh\\id_ed25519",
  "mac_user_host": "you@192.168.1.25",
  "mac_dir": "/Users/you/Desktop/your-project",
  "auto_approve": false
}
```

Leave `mac_user_host` and `mac_dir` empty to run purely local, no SSH needed.

`config.json` is git-ignored on purpose — it's where your real IP, username,
and key path live, and it should never be pushed.

## Run

```bash
python qodex.py
```

```
Qodex by BD7X ready | model=qwen2.5-coder:7b | ctx=32768 | auto-approve=False | remote=you@192.168.1.25

TASK > create hello.py that prints hello, then run it
```

In-session commands:

- `/model qwen3.5:4b` — switch models without restarting
- `/auto on` / `/auto off` — toggle whether actions need your approval
- `/exit` — quit

## How it works

1. Your task goes to the model along with a list of tools it can call.
2. If the model calls a tool, Qodex runs it (asking you to approve writes,
   edits, and commands) and feeds the result back to the model.
3. This repeats — up to `max_steps` times — until the model answers with no
   further tool call, which it's told to do once the task is finished.

Some models (including `qwen2.5-coder:7b` on some Ollama versions) sometimes
print a tool call as plain `<tool_call>{...}</tool_call>` text instead of
using Ollama's structured tool-calling field. Qodex has a fallback parser that
catches this and runs the call anyway, so the agent still works even when
that happens.

## Safety notes

- File tools (`read_file`, `write_file`, `edit_file`, `search_code`,
  `list_dir`) are restricted to the `workspace` folder in `config.json`.
  They cannot read or write outside it.
- `run_command` and `mac_run` can run **any** shell command. The workspace
  restriction does not limit them. Read each approval prompt before typing
  `y`.
- `mac_run` only starts inside `mac_dir`, but a command there (e.g.
  `cd .. && rm -rf *`) can still leave that folder. Treat it the same as
  `run_command`.
- Keep `auto_approve: false` unless you fully trust the task you're giving
  it and have reviewed what it's likely to do.
- Never commit `config.json` or any SSH private key to this repo.

## Roadmap / ideas

- [ ] Persist conversation / task history across runs
- [ ] Dry-run mode: show every planned tool call before asking for approval
- [ ] Git-aware tools (diff, commit, branch)
- [ ] Package install helper (pip/npm) with an allow-list

Contributions and issues welcome.

## License

MIT — see [LICENSE](LICENSE).
