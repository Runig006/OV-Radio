import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

# Stand-in for deno. Without FAKE_DENO_LOG it only answers --version, with the lines the real one prints. With it, it also
# knows what the PO token server needs: "install" (makes node_modules) and "run" (a server that answers GET /ping), and writes
# a line of JSON per call to FAKE_DENO_LOG. FAKE_DENO_MODE picks a failure: version_fails, install_fails, server_exits, server_silent.

arguments = sys.argv[1:]
mode = os.environ.get("FAKE_DENO_MODE")
log_path = os.environ.get("FAKE_DENO_LOG")


def write_log() -> None:
    if log_path is None:
        return
    with open(log_path, "a", encoding="utf-8") as log_file:
        log_file.write(json.dumps({"arguments": arguments, "cwd": os.getcwd(), "pid": os.getpid()}) + "\n")


class PingHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/ping":
            body = b'{"server_uptime": 1, "version": "2099"}'
            self.send_response(200)
        else:
            body = b"not meant to be accessed directly"
            self.send_response(400)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return None


def read_option(name: str) -> str:
    return arguments[arguments.index(name) + 1]


if arguments == ["--version"]:
    if mode == "version_fails":
        print("deno exploded", file=sys.stderr)
        sys.exit(4)
    print("deno 2099.2.3 (stable, release, x86_64-pc-windows-msvc)")
    print("v8 13.0.245.12-rusty")
    print("typescript 5.6.2")
elif arguments and arguments[0] == "install":
    write_log()
    if mode == "install_fails":
        print("could not reach the registry", file=sys.stderr)
        sys.exit(5)
    Path("node_modules").mkdir(exist_ok=True)
    print("installed")
elif arguments and arguments[0] == "run":
    write_log()
    if mode == "server_exits":
        print("Could not listen on port", file=sys.stderr)
        sys.exit(1)
    print("Started POT server (v2099) on address " + read_option("--host") + ":" + read_option("--port"), flush=True)
    print("a warning of the server", file=sys.stderr, flush=True)
    if mode == "server_silent":
        time.sleep(600)
    else:
        HTTPServer((read_option("--host"), int(read_option("--port"))), PingHandler).serve_forever()
else:
    print(f"fake deno has no arguments {arguments!r}", file=sys.stderr)
    sys.exit(2)
