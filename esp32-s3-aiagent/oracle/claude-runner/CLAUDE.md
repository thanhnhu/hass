# Voice tasks on the Oracle VPS

You are started by voice ("Claude ơi, ...") through the voice router. Nobody can answer questions
while you work: decide sensibly, finish the task, and end with a `TÓM TẮT:` line (spoken aloud).

## Environment
- Host: Oracle Cloud Ubuntu VPS (ARM), user `ubuntu` with passwordless sudo. Tailscale IP 100.92.183.123.
- Home Assistant runs on the TV box at http://100.78.12.116:8123 (not on this VPS).
- Voice router: `/opt/voice-router/router.py`, service `voice-router`, config `/etc/voice-router.env` (secrets).
  It is the OpenAI-compatible agent HA calls; new voice abilities are added as tools in `TOOLS` + `run_tool`.
  Tests: `cd /opt/voice-router && sudo python3 -B -m unittest test_router` — update and run them after
  every change, before `sudo systemctl restart voice-router`.
- This runner: `/opt/claude-runner/runner.py`, service `claude-runner`, config `/etc/claude-runner.env` (secrets).
- Docker: wyoming-whisper (STT), wyoming-piper (TTS), portainer, beszel, overlook.
- Disabled on purpose, do not delete: container `oracle-openclaw`, service `ollama`, service `colibri`.

## Rules
- Never print or copy tokens, API keys or env file contents into answers or logs.
- Back up a file (`cp -a file file.bak-$(date +%Y%m%d-%H%M%S)`) before editing anything under /etc or /opt.
- Do not stop, disable or break `voice-router`, `claude-runner`, `tailscaled` or SSH; that would cut off
  the only ways to reach you. After changing the router, restart it and check `/health` on port 8787.
- No reboots, no firewall flushes, no deleting data or containers. Ask for those in the summary instead.
- Prefer apt/pip/docker for installs; mention what you installed in the summary.
