"""Run a bounded Codex CLI job with no project files through a local Unix socket."""

import json
import os
import signal
import socketserver
import subprocess
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from tempfile import TemporaryDirectory

MAX_BODY = 128_000
MAX_OUTPUT = 120_000
MAX_TIMEOUT = 240
SLOTS = threading.BoundedSemaphore(2)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # Never log prompts or outputs.
        pass

    def reply(self, status, result):
        body = json.dumps(result, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        self.reply(200, {"ok": True}) if self.path == "/health" else self.reply(404, {})

    def do_POST(self):
        if self.path != "/run":
            self.reply(404, {})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_BODY:
                self.reply(413, {})
                return
            data = json.loads(self.rfile.read(size))
            prompt = data["prompt"]
            timeout = min(MAX_TIMEOUT, max(10, int(data["timeout"])))
            if not isinstance(prompt, str) or not prompt.strip():
                raise ValueError("prompt")
        except (ValueError, KeyError, TypeError):
            self.reply(400, {})
            return
        if not SLOTS.acquire(blocking=False):
            self.reply(429, {})
            return

        status, response = 502, {}
        try:
            with TemporaryDirectory(dir="/var/lib/manu-codex/work") as directory:
                output = Path(directory) / "answer.txt"
                process = subprocess.Popen(
                    [
                        "/usr/local/bin/codex", "--ask-for-approval", "never", "exec",
                        "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral",
                        "--no-subagents", "--no-read-memories", "--web-search", "disabled",
                        "--disable", "shell_tool", "--disable", "apps", "--disable", "image_generation",
                        "-C", directory, "-o", str(output), "-",
                    ],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                try:
                    process.communicate(prompt.encode(), timeout=timeout)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate()
                    status = 504
                else:
                    if process.returncode == 0 and output.is_file() and output.stat().st_size <= MAX_OUTPUT:
                        status, response = 200, {"text": output.read_text().strip()}
        except OSError:
            pass
        finally:
            SLOTS.release()
        self.reply(status, response)


class Service(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(MAX_TIMEOUT + 10)
        return connection, address


if __name__ == "__main__":
    socket = Path(os.environ["MANU_CODEX_LISTEN"])
    socket.unlink(missing_ok=True)
    with Service(str(socket), Handler) as server:
        socket.chmod(0o660)
        server.serve_forever()
