"""A deliberately breakable web service for the Curandero demo (stdlib only)."""

import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = {"hung": False, "leak": []}
PORT = int(os.environ.get("PORT", "8000"))


def leak_forever():
    while True:  # grows ~8 MiB every 100 ms until the kernel OOM-kills the container
        STATE["leak"].append(bytearray(8 * 1024 * 1024))
        time.sleep(0.1)


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body):
        self.send_response(code)
        self.send_header("content-type", "text/plain")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        if self.path == "/healthz":
            if STATE["hung"]:
                time.sleep(30)  # simulates a wedged worker pool: probes time out
            return self._send(200, "ok\n")
        if self.path == "/chaos/hang":
            STATE["hung"] = True
            return self._send(200, "worker pool wedged; /healthz will now time out\n")
        if self.path == "/chaos/leak":
            threading.Thread(target=leak_forever, daemon=True).start()
            return self._send(200, "leaking memory; expect an OOMKill shortly\n")
        if self.path == "/chaos/crash":
            threading.Thread(target=lambda: (time.sleep(0.2), os._exit(1)), daemon=True).start()
            return self._send(200, "exiting with code 1\n")
        return self._send(200, f"hello from {os.environ.get('HOSTNAME', 'api')}\n")

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", flush=True)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))  # stop fast on `docker restart`
    print(f"demo api listening on :{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()  # noqa: S104
