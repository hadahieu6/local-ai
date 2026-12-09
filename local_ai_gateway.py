import argparse
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


MODEL = os.environ.get("LOCAL_AI_MODEL", "gemma4:latest")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
PORT = int(os.environ.get("LOCAL_AI_PORT", "8765"))
MAX_BODY_BYTES = 2 * 1024 * 1024
REQUEST_SLOTS = threading.BoundedSemaphore(2)
TUNNEL_URL_PATTERN = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)


class GatewayHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, format_string, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), format_string % args))

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _authorized(self):
        supplied = self.headers.get("Authorization", "")
        prefix = "Bearer "
        if not supplied.startswith(prefix):
            return False
        return hmac.compare_digest(
            supplied[len(prefix):].encode("utf-8"),
            API_KEY.encode("utf-8"),
        )

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._send_json(411, {"error": {"message": "Content-Length is required."}})
            return None
        if length < 0:
            self._send_json(400, {"error": {"message": "Invalid Content-Length."}})
            return None
        if length > MAX_BODY_BYTES:
            self._send_json(413, {"error": {"message": "Request body is too large."}})
            return None
        body = self.rfile.read(length)
        if len(body) != length:
            self._send_json(400, {"error": {"message": "Incomplete request body."}})
            return None
        try:
            payload = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": {"message": "Request body must be valid JSON."}})
            return None
        if not isinstance(payload, dict):
            self._send_json(400, {"error": {"message": "Request body must be a JSON object."}})
            return None
        if payload.get("model") != MODEL:
            self._send_json(
                400,
                {"error": {"message": "Use model '%s'." % MODEL}},
            )
            return None
        return body

    def _forward_chat(self, body):
        request = urllib.request.Request(
            OLLAMA_URL + "/v1/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": self.headers.get("Accept", "application/json"),
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=600) as response:
                self._copy_response(response)
        except urllib.error.HTTPError as error:
            with error:
                self._copy_response(error)
        except urllib.error.URLError as error:
            self._send_json(
                502,
                {"error": {"message": "Could not reach the local Ollama service: %s" % error.reason}},
            )

    def _copy_response(self, response):
        self.send_response(response.status)
        content_type = response.headers.get("Content-Type")
        if content_type:
            self.send_header("Content-Type", content_type)
        cache_control = response.headers.get("Cache-Control")
        if cache_control:
            self.send_header("Cache-Control", cache_control)
        content_length = response.headers.get("Content-Length")
        if content_length:
            self.send_header("Content-Length", content_length)
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            while True:
                chunk = response.read1(64 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except BrokenPipeError:
            return

    def do_GET(self):
        if not self._authorized():
            self._send_json(401, {"error": {"message": "Missing or invalid bearer API key."}})
            return
        if urlsplit(self.path).path != "/v1/models":
            self._send_json(404, {"error": {"message": "Endpoint not found."}})
            return
        self._send_json(
            200,
            {
                "object": "list",
                "data": [
                    {
                        "id": MODEL,
                        "object": "model",
                        "created": int(time.time()),
                        "owned_by": "local",
                    }
                ],
            },
        )

    def do_POST(self):
        if not self._authorized():
            self._send_json(401, {"error": {"message": "Missing or invalid bearer API key."}})
            return
        if urlsplit(self.path).path != "/v1/chat/completions":
            self._send_json(404, {"error": {"message": "Endpoint not found."}})
            return
        body = self._read_body()
        if body is None:
            return
        if not REQUEST_SLOTS.acquire(blocking=False):
            self._send_json(429, {"error": {"message": "Too many active requests; try again shortly."}})
            return
        try:
            self._forward_chat(body)
        finally:
            REQUEST_SLOTS.release()

    def do_HEAD(self):
        self._send_json(405, {"error": {"message": "Method not allowed."}})


def check_ollama():
    request = urllib.request.Request(OLLAMA_URL + "/api/tags")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            models = json.loads(response.read().decode("utf-8")).get("models", [])
    except (urllib.error.URLError, json.JSONDecodeError, UnicodeDecodeError) as error:
        raise RuntimeError("Cannot connect to Ollama at %s: %s" % (OLLAMA_URL, error))
    if not any(model.get("name") == MODEL for model in models):
        raise RuntimeError("Model '%s' is not installed in Ollama." % MODEL)


def print_api_details(base_url):
    endpoint = base_url.rstrip("/") + "/v1/chat/completions"
    payload = json.dumps(
        {
            "model": MODEL,
            "messages": [
                {"role": "user", "content": "Xin chào! Trả lời ngắn gọn."}
            ],
            "stream": False,
        },
        ensure_ascii=True,
        separators=(",", ":"),
    )
    powershell_payload = payload.replace("'", "''")
    body_file = "local-ai-test-%s.json" % secrets.token_hex(4)

    label = "Public" if base_url.startswith("https://") else "Local"
    print("\n%s API base URL: %s/v1" % (label, base_url), flush=True)
    print("Chat completions:    %s" % endpoint, flush=True)
    print("Model:               %s" % MODEL, flush=True)
    print("API key:             %s" % API_KEY, flush=True)
    print("PowerShell test command (copy this line):", flush=True)
    print(
        "$bodyFile = Join-Path $env:TEMP '%s'; "
        "[System.IO.File]::WriteAllText($bodyFile, '%s', [System.Text.Encoding]::ASCII); "
        "curl.exe -sS \"%s\" -H \"Authorization: Bearer %s\" "
        "-H \"Content-Type: application/json\" --data-binary \"@$bodyFile\"; "
        "Remove-Item -LiteralPath $bodyFile"
        % (body_file, powershell_payload, endpoint, API_KEY),
        flush=True,
    )
    print("The command contains your API key. Keep it private.", flush=True)
    print("The URL and key change when the gateway restarts.\n", flush=True)


def read_tunnel_output(process):
    for line in process.stdout:
        match = TUNNEL_URL_PATTERN.search(line)
        if match:
            print_api_details(match.group(0))


def find_cloudflared():
    executable = shutil.which("cloudflared")
    if executable:
        return executable

    install_dirs = (
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("LOCALAPPDATA"),
    )
    for install_dir in install_dirs:
        if install_dir:
            candidate = os.path.join(install_dir, "cloudflared", "cloudflared.exe")
            if os.path.isfile(candidate):
                return candidate
    return None


def main():
    parser = argparse.ArgumentParser(
        description="Expose the local Ollama model through an authenticated OpenAI-compatible API."
    )
    parser.add_argument(
        "--local-only",
        action="store_true",
        help="Run the authenticated API on this computer without creating a public tunnel.",
    )
    args = parser.parse_args()

    global API_KEY
    API_KEY = os.environ.get("LOCAL_AI_API_KEY") or secrets.token_urlsafe(32)

    try:
        check_ollama()
    except RuntimeError as error:
        print("Error: %s" % error, file=sys.stderr)
        return 1

    cloudflared = None
    if not args.local_only:
        cloudflared = find_cloudflared()
        if not cloudflared:
            print(
                "Could not find cloudflared.exe. If you just installed it, "
                "restart PowerShell and try again.",
                file=sys.stderr,
            )
            return 1

    server = ThreadingHTTPServer(("127.0.0.1", PORT), GatewayHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    print("Local AI gateway is running on 127.0.0.1:%d" % PORT)
    print("Model: %s" % MODEL)
    if args.local_only:
        print_api_details("http://127.0.0.1:%d" % PORT)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            server.server_close()
        return 0

    tunnel = subprocess.Popen(
        [
            cloudflared,
            "tunnel",
            "--url",
            "http://127.0.0.1:%d" % PORT,
            "--no-autoupdate",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    output_thread = threading.Thread(target=read_tunnel_output, args=(tunnel,), daemon=True)
    output_thread.start()
    try:
        while tunnel.poll() is None:
            time.sleep(0.5)
        print("Cloudflare Tunnel stopped (exit code %s)." % tunnel.returncode, file=sys.stderr)
        return tunnel.returncode or 0
    except KeyboardInterrupt:
        print("\nStopping gateway and tunnel...")
        return 0
    finally:
        if tunnel.poll() is None:
            tunnel.terminate()
            try:
                tunnel.wait(timeout=5)
            except subprocess.TimeoutExpired:
                tunnel.kill()
                tunnel.wait()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
