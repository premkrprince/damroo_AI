"""Build the Mini Clinical Data Platform and run its research question."""

import argparse
import csv
import json
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from clinical_store import build_warehouse, open_warehouse
from demo_checks import demo_checks
from research import public_count, read_metadata


PROJECT_DIR = Path(__file__).resolve().parent
STATIC = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript")}


def run_server(state_dir, port):
    class Handler(BaseHTTPRequestHandler):
        def respond(self, code, content_type, payload):
            self.send_response(code)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(payload)

        def json_response(self, code, data):
            self.respond(code, "application/json", json.dumps(data).encode("utf-8"))

        def do_GET(self):
            if self.path in STATIC:
                name, content_type = STATIC[self.path]
                self.respond(200, content_type, (PROJECT_DIR / "web" / name).read_bytes())
            elif self.path == "/api/quality":
                with closing(open_warehouse(state_dir)) as db:
                    self.json_response(200, read_metadata(db, "receipt"))
            elif self.path == "/api/demo":
                self.json_response(200, demo_checks())
            else:
                self.json_response(404, {"message": "Page not found"})

        def do_POST(self):
            if self.path != "/api/count":
                self.json_response(404, {"message": "Page not found"})
                return
            origin = self.headers.get("Origin")
            if origin and origin not in {f"http://127.0.0.1:{self.server.server_port}",
                                        f"http://localhost:{self.server.server_port}"}:
                self.json_response(403, {"message": "Use the local research interface"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 0 < length <= 4096:
                    raise ValueError("Send a JSON filter object of at most 4096 bytes")
                filters = json.loads(self.rfile.read(length))
                with closing(open_warehouse(state_dir)) as db:
                    result = public_count(db, filters)
            except (UnicodeError, json.JSONDecodeError):
                self.json_response(400, {"message": "Send a valid JSON filter object"})
                return
            except ValueError as error:
                self.json_response(400, {"message": str(error)})
                return
            self.json_response(200, result)

        def log_message(self, *_args):
            return

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"Research interface: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=PROJECT_DIR / "coherent-clinical-data-csv")
    parser.add_argument("--state-dir", type=Path, default=PROJECT_DIR / ".clinical")
    parser.add_argument("--reuse", action="store_true", help="Query a previously built warehouse")
    parser.add_argument("--serve", action="store_true", help="Open a local HTTP API and browser interface")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--threshold", type=float)
    parser.add_argument("--age", type=int)
    parser.add_argument("--days", type=int)
    parser.add_argument("--demo", action="store_true", help="Run reproducible synthetic bad-input checks")
    args = parser.parse_args()
    if args.demo:
        results = demo_checks()
        for result in results:
            status = "PASS" if result["passed"] else "FAIL"
            print(f"{status} {result['label']} - {result['result']}")
        return 0 if all(result["passed"] for result in results) else 1

    try:
        if not args.reuse:
            print("Building the private local warehouse...", flush=True)
            receipt = build_warehouse(args.data_dir, args.state_dir)
            for source, stats in receipt.items():
                print(f"{source}.csv: {stats['accepted']:,} kept, {stats['rejected']:,} rejected")
        with closing(open_warehouse(args.state_dir)) as database:
            result = public_count(database, {"age": args.age, "threshold": args.threshold, "days": args.days})
    except (OSError, ValueError, csv.Error, sqlite3.Error) as error:
        parser.exit(1, f"Pipeline error: {error}\n")

    if result["status"] == "ok":
        print(f"Matching patients: {result['count']}", flush=True)
    else:
        print(result["message"], flush=True)
    if args.serve:
        run_server(args.state_dir, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
