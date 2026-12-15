#!/bin/sh
# Check the worker image without a network: in production mode its compiled classifier loads, and the
# installed DSPy and litellm can make a Groq call (to a server inside the container).
# Usage: scripts/check_worker_image.sh <image>
set -eu

docker run --rm -i --network none -e APP_ENV=production -e LANGCHAIN_TRACING_V2=false \
  -e API_SECRET_KEY=image-check-only-not-a-real-secret -e DATABASE_URL=postgresql://x:x@localhost/x "$1" python - <<'PY'
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib.metadata import version

import dspy

import worker.app  # noqa: F401 -- everything the worker imports
from dspy_modules.triage import classify, load_classifier

ANSWER = "[[ ## category ## ]]\naccount_lock\n\n[[ ## confidence ## ]]\n0.9\n\n[[ ## reasoning ## ]]\nx\n\n[[ ## completed ## ]]"


class Groq(BaseHTTPRequestHandler):
    """Answers every chat request the same way."""

    def do_POST(self) -> None:
        """Answer a chat completion."""
        self.rfile.read(int(self.headers["content-length"]))
        body = json.dumps({"id": "x", "object": "chat.completion", "created": 1, "model": "m",
                           "choices": [{"index": 0, "finish_reason": "stop",
                                        "message": {"role": "assistant", "content": ANSWER}}],
                           "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = HTTPServer(("127.0.0.1", 0), Groq)
threading.Thread(target=server.serve_forever, daemon=True).start()
assert load_classifier()
dspy.configure(lm=dspy.LM("groq/m", api_key="x", api_base=f"http://127.0.0.1:{server.server_port}/v1", num_retries=0))
assert classify("Please lock this account") == ("account_lock", 0.9)
print(f"classifier loaded; Groq call works; dspy {version('dspy')}, litellm {version('litellm')}")
PY
