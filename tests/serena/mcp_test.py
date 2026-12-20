"""Local stdio harness. No access to the user's running MCP servers."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERENA = Path(sys.executable).with_name("serena")
CONTEXT = ROOT / "examples/serena/navigation.yml"


def private_config(home, guarded):
    folder = "checkouts/$projectDir/.serena" if guarded else "projects/$projectFolderName"
    home.mkdir(parents=True, exist_ok=True)
    cache = home / "language_servers"
    if not cache.exists():
        cache.symlink_to(Path(os.environ.get("SERENA_HOME", Path.home() / ".serena")) / "language_servers")
    if (home / "serena_config.yml").exists():
        return
    (home / "serena_config.yml").write_text(f"""
web_dashboard: false
web_dashboard_open_on_launch: false
gui_log_window: false
agent_interface: tools
ls_specific_settings:
  cpp:
    ls_extra_args: [--background-index=false, -j=1, --pch-storage=disk, --log=error]
excluded_tools: [write_memory, read_memory, list_memories, delete_memory, rename_memory, edit_memory, onboarding]
base_modes: [interactive, editing]
default_modes: []
project_serena_folder_location: "{home}/{folder}"
projects: []
""")


class Server:
    def __init__(self, home, cwd, command=SERENA, context=CONTEXT, args=None):
        private_config(home, command != SERENA)
        self.home = home
        self.err = (home / "stderr.log").open("w")
        self.proc = subprocess.Popen(
            [
                *([sys.executable, str(command)] if command != SERENA else [str(command)]),
                *(
                    args
                    or [
                        "start-mcp-server",
                        "--context",
                        str(context),
                        "--mode",
                        "editing",
                        "--mode",
                        "no-memories",
                        "--agent-interface",
                        "tools",
                        "--enable-web-dashboard",
                        "false",
                        "--open-web-dashboard",
                        "false",
                    ]
                ),
            ],
            cwd=cwd,
            env=dict(
                os.environ,
                SERENA_HOME=str(home),
                UV_OFFLINE="1",
                npm_config_offline="true",
            ),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.err,
            text=True,
        )
        self.seq = 0
        self.rpc(
            "initialize",
            dict(
                protocolVersion="2025-06-18",
                capabilities={},
                clientInfo=dict(name="local-validation", version="1"),
            ),
        )
        self.rpc("notifications/initialized", {}, False)
        self.schemas = {t["name"]: t for t in self.rpc("tools/list", {})["tools"]}
        self.initial = self.call("initial_instructions")[1]
        import re

        self.session = re.search(r"session id is `([^`]+)", self.initial)[1]

    def rpc(self, method, params, wait=True):
        self.seq += 1
        msg = dict(jsonrpc="2.0", method=method, params=params)
        if wait:
            msg["id"] = self.seq
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        while wait:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError((self.home / "stderr.log").read_text()[-900:])
            r = json.loads(line)
            if "method" in r or r.get("id") != self.seq:
                continue
            if "error" in r:
                raise RuntimeError(str(r["error"])[:400])
            return r["result"]

    def call(self, name, **kw):
        r = self.rpc("tools/call", dict(name=name, arguments=kw))
        return r.get("isError", False), r.get("structuredContent", {}).get("result", r["content"][0]["text"])

    def overlap(self, calls):
        # Send all requests before reading any responses, then join by JSON-RPC id.
        pending = {}
        for name, kw in calls:
            self.seq += 1
            pending[self.seq] = None
            msg = dict(jsonrpc="2.0", id=self.seq, method="tools/call", params=dict(name=name, arguments=kw))
            self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        while None in pending.values():
            line = self.proc.stdout.readline()
            assert line
            r = json.loads(line)
            if "method" in r:
                continue
            assert r["id"] in pending and "error" not in r
            result = r["result"]
            pending[r["id"]] = (result.get("isError", False), result["content"][0]["text"])
        return list(pending.values())

    def activate(self, root):
        return self.call("activate_project", project=str(root), session=self.session)

    def close(self):
        self.proc.stdin.close()
        status = self.proc.wait()
        self.err.close()
        if status:
            raise RuntimeError("MCP exit " + str(status))

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
