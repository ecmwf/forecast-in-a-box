"""A fake artifact registry served from a thread of the runner."""

import json
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler

STORE_ID = "test_store"
MODEL_ARTIFACT_ID = "test_models_checkpoint"
BLUEPRINT_ARTIFACT_ID = "test_blueprint_checkpoint"


def _catalog(port: int) -> dict:
    def model(i: int) -> dict:
        return {
            "artifact_type": "AnemoiCheckpoint",
            "common": {
                "url": f"http://localhost:{port}/{MODEL_ARTIFACT_ID}{i}",
                "display_name": f"Test Model Checkpoint {i}",
                "display_author": "Test Author",
                "display_description": f"A test model checkpoint {i} for service tests",
                "comment": "",
                "disk_size_bytes": 1024,
                "supported_platforms": ["linux", "macos"],
                "tags": {"service-test": None, "index": str(i)},
            },
            "specific": {
                "pip_package_constraints": ["torch>=2.0.0"],
                "input_qube": {},
                "output_qube": {"test": "qube"},
                "input_characteristics": ["test_input"],
                "timestep": "1h",
            },
        }

    small = {
        "artifact_type": "AnemoiCheckpoint",
        "common": {
            "url": f"http://localhost:{port}/{BLUEPRINT_ARTIFACT_ID}",
            "display_name": "Small Test Checkpoint",
            "display_author": "Test Author",
            "display_description": "A small test checkpoint for artifact runtime dependency tests",
            "comment": "",
            "disk_size_bytes": 64,
            "supported_platforms": ["linux", "macos"],
            "tags": {},
        },
        "specific": {
            "pip_package_constraints": [],
            "input_qube": {},
            "output_qube": {},
            "input_characteristics": [],
            "timestep": "1h",
        },
    }
    return {
        "display_name": "Test Artifact Store",
        "artifacts": {**{f"{MODEL_ARTIFACT_ID}{i}": model(i) for i in range(4)}, BLUEPRINT_ARTIFACT_ID: small},
    }


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def _send(self, body: bytes, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        port = int(self.server.server_address[1])  # ty: ignore[not-subscriptable]
        if self.path == "/artifacts.json":
            self._send(json.dumps(_catalog(port)).encode("utf-8"), "application/json")
        elif self.path == f"/{BLUEPRINT_ARTIFACT_ID}":
            self._send(b"x" * 64, "application/octet-stream")
        elif self.path.startswith(f"/{MODEL_ARTIFACT_ID}"):
            time.sleep(0.4)
            self._send(b"x" * 1024, "application/octet-stream")
        else:
            self.send_error(404, f"Not Found: {self.path}")


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class FakeRegistry:
    """Serves `artifacts.json` and the artifact payloads on `port` until `stop` is called."""

    def __init__(self, port: int) -> None:
        self.port = port
        self._server = _Server(("127.0.0.1", port), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, name="fake-registry", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    @property
    def catalog_url(self) -> str:
        return f"http://localhost:{self.port}/artifacts.json"
