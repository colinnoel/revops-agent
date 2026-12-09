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


def ask_claude(question, model=None, use_tools=True, allowed=None, disallowed=None):
    """use_tools=True: only the two revops tools. use_tools=False: no tools at all (writing from given facts).
    allowed=[...]: only these tools from the account's connectors (e.g. Gmail create_draft); disallowed is enforced too."""
    cmd = ["claude", "-p", question, "--output-format", "stream-json", "--verbose", "--tools", "",
           "--no-session-persistence"]
    if allowed:
        cmd += ["--allowedTools", *allowed]
        if disallowed:
            cmd += ["--disallowedTools", *disallowed]
    elif use_tools:
        cmd += ["--mcp-config", os.path.join(ROOT, ".mcp.json"), "--strict-mcp-config", "--allowedTools", *TOOLS]
    else:
        cmd += ["--strict-mcp-config"]  # no MCP servers, no connectors
    if model:
        cmd[3:3] = ["--model", model]
    start = time.time()
    res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900)
    tools_used, calls, results, final = [], [], [], {}
    for line in res.stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "assistant":
            for c in ev["message"].get("content", []):
                if c.get("type") == "tool_use":
                    tools_used.append(c["name"].split("__")[-1])
                    calls.append({"name": c["name"], "input": c.get("input", {})})
        elif ev.get("type") == "user":  # tool results come back as user turns
            for c in (ev.get("message") or {}).get("content", []) or []:
                if isinstance(c, dict) and c.get("type") == "tool_result":
                    body = c.get("content")
                    if isinstance(body, list):
                        body = "".join(x.get("text", "") for x in body if isinstance(x, dict))
                    results.append({"text": body or "", "is_error": bool(c.get("is_error"))})
        elif ev.get("type") == "result":
            final = ev
    if not final or final.get("is_error"):
        raise RuntimeError(f"Claude run failed: {final.get('result') if final else res.stderr[-1000:]}")
    return {"answer": final.get("result", ""), "tools": tools_used, "calls": calls, "results": results,
            "cost": final.get("total_cost_usd") or 0,
            "seconds": round(time.time() - start)}
