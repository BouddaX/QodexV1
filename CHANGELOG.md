# Changelog

## V1

- **Fix:** the agent would sometimes keep acting on an old, unrelated task
  after a new one started — e.g. editing an earlier session's file instead
  of answering the current request. Caused by memory replaying raw tool-call
  messages (including some reconstructed from the text-fallback parser) back
  into new tasks, which the model occasionally mistook for ongoing work.
- **Change:** memory now stores a one-line summary per finished task instead
  of the raw transcript, and injects it into the system prompt as read-only
  context the model is told not to act on. See [README.md](README.md#memory).
- **Added:** explicit system-prompt rule that the agent must not call tools
  for anything beyond the current task, and must ask a clarifying question
  (no tool call) instead of improvising when a request is unclear or refused.
- **Added:** `/history` and `/forget` commands.
- Initial public structure: `config.json`/`config.example.json` split so no
  personal paths or IPs are ever committed, `.gitignore`, `LICENSE`, `docs/ssh-setup.md`.
