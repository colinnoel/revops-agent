"""Run Claude Code headless, locked down to the two read-only revops tools.

No built-in tools (it can't read files or run commands), only the revops MCP server, and no saved session.
Used by the answer eval and the scheduled brief.
"""
import json
import os
import subprocess
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TOOLS = ["mcp__revops__get_renewal_risk", "mcp__revops__get_renewal_detail"]


def ask_claude(question, model=None):
    cmd = ["claude", "-p", question, "--output-format", "stream-json", "--verbose",
           "--tools", "", "--mcp-config", os.path.join(ROOT, ".mcp.json"), "--strict-mcp-config",
           "--no-session-persistence", "--allowedTools", *TOOLS]
    if model:
        cmd[3:3] = ["--model", model]
    start = time.time()
    res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900)
    tools_used, final = [], {}
    for line in res.stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "assistant":
            tools_used += [c["name"].split("__")[-1] for c in ev["message"].get("content", [])
                           if c.get("type") == "tool_use"]
        elif ev.get("type") == "result":
            final = ev
    if not final or final.get("is_error"):
        raise RuntimeError(f"Claude run failed: {final.get('result') if final else res.stderr[-1000:]}")
    return {"answer": final.get("result", ""), "tools": tools_used, "cost": final.get("total_cost_usd") or 0,
            "seconds": round(time.time() - start)}
