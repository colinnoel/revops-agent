"""Minimal Slack client for the RevOps Agent bot.

The bot token is read from the macOS Keychain (service 'revops-agent-slack') or SLACK_BOT_TOKEN.
It is never stored in this repo.
"""
import json
import os
import subprocess

import httpx


def _token() -> str:
    tok = os.environ.get("SLACK_BOT_TOKEN")
    if not tok:
        res = subprocess.run(["security", "find-generic-password", "-a", os.environ.get("USER", ""),
                              "-s", "revops-agent-slack", "-w"], capture_output=True, text=True)
        tok = res.stdout.strip()
    if not tok.startswith("xoxb-"):
        raise RuntimeError("No Slack bot token found (Keychain service 'revops-agent-slack' or SLACK_BOT_TOKEN).")
    return tok


def _owner_id() -> str | None:
    """Slack member ID of the person reviewing previews, from config/local.json (gitignored)."""
    path = os.path.join(os.path.dirname(__file__), "..", "config", "local.json")
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f).get("owner_slack_id")
    return None


class Slack:
    def __init__(self):
        self._tok = _token()
        self._channels = None

    def api(self, method: str, **params) -> dict:
        # Form-encoded works for every Web API method (some read methods reject JSON bodies).
        form = {k: json.dumps(v) if isinstance(v, (list, dict)) else str(v).lower() if isinstance(v, bool) else v
                for k, v in params.items()}
        r = httpx.post(f"https://slack.com/api/{method}", headers={"Authorization": f"Bearer {self._tok}"},
                       data=form, timeout=30)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"Slack {method} failed: {data.get('error')}")
        return data

    def channels(self) -> dict:
        if self._channels is None:
            self._channels, cursor = {}, None
            while True:
                d = self.api("conversations.list", types="public_channel", limit=200,
                             exclude_archived=True, **({"cursor": cursor} if cursor else {}))
                self._channels.update({c["name"]: c["id"] for c in d["channels"]})
                cursor = d.get("response_metadata", {}).get("next_cursor")
                if not cursor:
                    break
        return self._channels

    def ensure_channel(self, name: str, purpose: str = "") -> str:
        chans = self.channels()
        if name not in chans:
            cid = self.api("conversations.create", name=name)["channel"]["id"]
            if purpose:
                self.api("conversations.setPurpose", channel=cid, purpose=purpose)
            chans[name] = cid
        self.api("conversations.join", channel=chans[name])
        owner = _owner_id()
        if owner:  # add the reviewer so the channel shows up in their sidebar
            try:
                self.api("conversations.invite", channel=chans[name], users=owner)
            except RuntimeError as e:
                if "already_in_channel" not in str(e):
                    raise
        return chans[name]

    def post(self, channel: str, text: str, blocks: list | None = None) -> str:
        """Post to a channel (name or id). Returns a permalink to the message."""
        cid = self.channels().get(channel, channel)
        msg = self.api("chat.postMessage", channel=cid, text=text, unfurl_links=False, unfurl_media=False,
                       **({"blocks": blocks} if blocks else {}))
        return self.api("chat.getPermalink", channel=cid, message_ts=msg["ts"])["permalink"]
