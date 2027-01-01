"""Register J.A.R.V.I.S. official standard MCP Server (http://127.0.0.1:18795/mcp)
into Antigravity's mcp_config.json files cleanly (cross-platform, no shell quoting issues)."""

from __future__ import annotations

import json
from pathlib import Path

MCP_URL = "http://127.0.0.1:18795/mcp"


def register() -> list[Path]:
    targets = [
        Path.home() / ".gemini" / "antigravity" / "mcp_config.json",
        Path.home() / ".gemini" / "config" / "mcp_config.json",
    ]
    entry = {"serverUrl": MCP_URL}
    updated: list[Path] = []
    for path in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            if not isinstance(data, dict):
                data = {}
        except Exception:
            data = {}
        servers = data.setdefault("mcpServers", {})
        if isinstance(servers, dict):
            servers["jarvis"] = entry
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[OK] Registered 'jarvis' ({MCP_URL}) -> {path}")
        updated.append(path)
    return updated


if __name__ == "__main__":
    register()
