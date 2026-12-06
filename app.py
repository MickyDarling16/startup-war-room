"""
Startup War Room — Live Event Feed & Web App Server (Render / Railway / Local)
Serves frontend/war_room_app.html and streams Guide 16 events via Server-Sent Events (SSE).

Run locally:
    uv run app.py
Then open http://127.0.0.1:8050 in your browser.
"""

import argparse
import json
import os
import queue
import re
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT_DIR = Path(__file__).resolve().parent
SRC_DIR = ROOT_DIR / "src"
TESTS_DIR = ROOT_DIR / "tests"
WEB_APP_TESTS_DIR = TESTS_DIR / "web_app"
TASK_12_TESTS_DIR = TESTS_DIR / "task_12_pipeline"
HTML_PATH = ROOT_DIR / "frontend" / "war_room_app.html"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from war_room import engine  # noqa: E402

CACHE_MAP = {
    "mealkit": "war_room_report_1_mealkit.json",
    "fitness": "war_room_report_2_fitness.json",
    "restaurant": "war_room_report_3_restaurant.json",
}


def load_cached_reports() -> dict:
    out = {}
    for key, fname in CACHE_MAP.items():
        for folder in (WEB_APP_TESTS_DIR, TASK_12_TESTS_DIR, TESTS_DIR):
            p = folder / fname
            if p.exists():
                out[key] = json.loads(p.read_text(encoding="utf-8"))
                break
    return out


def save_web_app_output(report: dict) -> Path:
    """Persists Web App simulation outputs into tests/web_app/ (or temp dir on read-only hosts)."""
    biz_name = re.sub(r"[^a-z0-9]+", "_", (report.get("business", {}).get("name") or "pitch").lower()).strip("_")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    fname = f"web_app_live_{biz_name}_{stamp}.json"
    payload = json.dumps(report, indent=2)
    try:
        WEB_APP_TESTS_DIR.mkdir(parents=True, exist_ok=True)
        out_path = WEB_APP_TESTS_DIR / fname
        out_path.write_text(payload, encoding="utf-8")
        return out_path
    except OSError:
        fallback_path = Path(tempfile.gettempdir()) / fname
        fallback_path.write_text(payload, encoding="utf-8")
        return fallback_path


def match_preset_for_industry(industry: str) -> str:
    low = (industry or "").lower()
    if "fit" in low or "gym" in low or "cycl" in low:
        return "fitness"
    if "meal" in low or "sub" in low or "kit" in low:
        return "mealkit"
    return "restaurant"


def find_matching_cached_key(name: str, industry: str, pitch_text: str, cached: dict) -> str | None:
    n = (name or "").strip().lower()
    ind = (industry or "").strip().lower()
    p = (pitch_text or "").strip().lower()
    for key, rep in cached.items():
        b = rep.get("business", {})
        if b.get("name", "").strip().lower() == n and b.get("industry", "").strip().lower() == ind:
            if not p or b.get("pitch", "").strip().lower() == p:
                return key
    return None


_ACTIVE_RUNS_LOCK = threading.Lock()
_ACTIVE_RUNS: dict[str, threading.Event] = {}


def _register_run(run_id: str) -> threading.Event:
    ev = threading.Event()
    with _ACTIVE_RUNS_LOCK:
        _ACTIVE_RUNS[run_id] = ev
    return ev


def _unregister_run(run_id: str):
    with _ACTIVE_RUNS_LOCK:
        _ACTIVE_RUNS.pop(run_id, None)


def _cancel_runs(run_id: str = "") -> int:
    with _ACTIVE_RUNS_LOCK:
        targets = [_ACTIVE_RUNS[run_id]] if (run_id and run_id in _ACTIVE_RUNS) else list(_ACTIVE_RUNS.values())
    for ev in targets:
        ev.set()
    return len(targets)


def _check_missing_keys(gemini_key: str, census_key: str, context_label: str) -> tuple[list[str], str]:
    """Enforces all-or-nothing key readiness: either both browser keys or both server keys."""
    g_req = (gemini_key or "").strip()
    c_req = (census_key or "").strip()
    if g_req or c_req:
        missing = [k for k, v in (("gemini", g_req), ("census", c_req)) if not v]
        labels = [
            "Gemini API key (GEMINI_API_KEY)" if k == "gemini" else "U.S. Census API key (CENSUS_API_KEY)"
            for k in missing
        ]
        if missing:
            return (
                missing,
                f"{context_label} uses all-or-nothing browser keys. Missing: {', '.join(labels)}. Enter both keys in 'API Keys' before running.",
            )
        return ([], "")

    missing = []
    labels = []
    if not engine.has_gemini_key(""):
        missing.append("gemini")
        labels.append("Gemini API key (GEMINI_API_KEY)")
    if not engine.has_census_key(""):
        missing.append("census")
        labels.append("U.S. Census API key (CENSUS_API_KEY)")
    if not missing:
        return ([], "")
    msg = (
        f"{context_label} requires both Gemini and U.S. Census API keys. Missing: {', '.join(labels)}. "
        "Click 'API Keys' at the top to enter both keys (or configure them on the server)."
    )
    return (missing, msg)


class WarRoomHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):  # noqa: A002
        print(f"[HTTP] {self.address_string()} - {format % args}", flush=True)

    def _send_json(self, code: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _send_sse(self, event_name: str, data_obj: dict):
        msg = f"event: {event_name}\ndata: {json.dumps(data_obj)}\n\n".encode("utf-8")
        self.wfile.write(msg)
        self.wfile.flush()

    def _send_sse_ping(self):
        self.wfile.write(b": keepalive\n\n")
        self.wfile.flush()

    def do_GET(self):  # noqa: N002
        parsed = urlparse(self.path)

        if parsed.path in ("/", "/index.html", "/war_room_app.html"):
            if not HTML_PATH.exists():
                self.send_error(404, "frontend/war_room_app.html not found")
                return
            body = HTML_PATH.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/favicon.ico":
            icon_bytes = (
                b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">'
                b'<rect x="4" y="4" width="112" height="112" rx="26" fill="#0b0d13" stroke="#252b3d" stroke-width="4"/>'
                b'<polygon points="18,26 40,36 40,84 18,94" fill="#38bdf8" fill-opacity="0.82"/>'
                b'<polygon points="34,20 53,33 53,87 34,100" fill="#d4f34a" fill-opacity="0.95"/>'
                b'<polygon points="102,26 80,36 80,84 102,94" fill="#a855f7" fill-opacity="0.82"/>'
                b'<polygon points="86,20 67,33 67,87 86,100" fill="#fb7185" fill-opacity="0.92"/>'
                b'<polygon points="60,26 65,60 60,94 55,60" fill="#ffffff"/>'
                b"</svg>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            self.send_header("Cache-Control", "public, max-age=86400")
            self.send_header("Content-Length", str(len(icon_bytes)))
            self.end_headers()
            self.wfile.write(icon_bytes)
            return

        if parsed.path == "/api/health":
            self._send_json(
                200,
                {
                    "status": "ok",
                    "cached_presets": list(load_cached_reports().keys()),
                    "server_has_gemini_key": bool(engine.GEMINI_API_KEY),
                    "server_has_census_key": bool(engine.CENSUS_API_KEY),
                    "server_keys_ready": bool(engine.GEMINI_API_KEY and engine.CENSUS_API_KEY),
                },
            )
            return

        if parsed.path == "/api/cache":
            self._send_json(200, load_cached_reports())
            return

        if parsed.path == "/api/stream":
            qs = parse_qs(parsed.query)
            flat = {k: (v[0] if v else "") for k, v in qs.items()}
            self._handle_war_stream(flat)
            return

        self.send_error(404, "Not found")

    def _handle_war_stream(self, params: dict):
        """Handles both GET /api/stream and POST /api/stream (keeps BYOK API keys out of URLs)."""
        mode = str(params.get("mode", "cached")).strip() or "cached"
        preset = str(params.get("preset", "mealkit")).strip() or "mealkit"
        speed = str(params.get("speed", "theater")).strip() or "theater"
        run_id = str(params.get("run_id", "")).strip() or f"stream-{int(time.time() * 1000)}"
        delay_map = {"theater": 0.85, "fast": 0.15, "instant": 0.0}
        delay = delay_map.get(speed, 0.85)
        stop_ev = _register_run(run_id)

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.close_connection = True
        self.end_headers()

        try:
            requested_name = str(params.get("name", "")).strip()
            requested_industry = str(params.get("industry", "")).strip()
            requested_pitch = str(params.get("pitch", "")).strip()
            gemini_key = str(params.get("gemini_api_key", "")).strip()
            census_key = str(params.get("census_api_key", "")).strip()

            if requested_industry:
                ok, err_msg = engine.validate_industry(requested_industry)
                if not ok:
                    self._send_sse(
                        "war_event",
                        {
                            "time": "00:00",
                            "round": 0,
                            "critic": "judge",
                            "type": "error",
                            "text": err_msg,
                            "source_url": "",
                        },
                    )
                    self._send_sse(
                        "error",
                        {
                            "message": err_msg,
                            "supported_industries": list(engine.SUPPORTED_INDUSTRIES),
                        },
                    )
                    return

            cached_all = load_cached_reports()

            if mode == "cached" and requested_name:
                matched_key = find_matching_cached_key(requested_name, requested_industry, requested_pitch, cached_all)
                if not matched_key:
                    cached_names = ", ".join(rep.get("business", {}).get("name", k) for k, rep in cached_all.items())
                    msg = (
                        f"You pitched '{requested_name}' ({requested_industry or 'Unspecified'}), which has no cached report "
                        f"or supporting citations in cache (cached demos: {cached_names}). "
                        f"Switch Execution Stream Mode to 'Live Gemini API Stream' to run '{requested_name}', "
                        f"or select one of the cached demo presets."
                    )
                    self._send_sse("war_event", {"time": "00:00", "round": 0, "critic": "judge", "type": "error", "text": msg, "source_url": ""})
                    self._send_sse("error", {"message": msg, "requested_business": requested_name})
                    return
                preset = matched_key

            fallback_reason = ""
            fallback_used = False

            if mode == "live":
                pitch = {
                    "name": requested_name or "Custom Startup",
                    "industry": requested_industry or engine.SUPPORTED_INDUSTRIES[2],
                    "target_customer": str(params.get("target_customer", "Local consumers")).strip() or "Local consumers",
                    "location": str(params.get("location", "Hartford County, CT")).strip() or "Hartford County, CT",
                    "price": str(params.get("price", "$20")).strip() or "$20",
                    "pitch": requested_pitch or "A new local business concept.",
                }
                missing_keys, missing_msg = _check_missing_keys(gemini_key, census_key, "Live Gemini API Stream")
                if missing_keys:
                    self._send_sse("war_event", {"time": "00:00", "round": 0, "critic": "judge", "type": "error", "text": missing_msg, "source_url": ""})
                    self._send_sse("error", {"message": missing_msg, "requested_business": pitch["name"], "missing_key": missing_keys[0], "missing_keys": missing_keys})
                    return

                ev_queue: queue.Queue = queue.Queue()
                result_box: dict = {}

                def worker():
                    try:
                        report = engine.run_war_room(
                            pitch,
                            max_rounds=3,
                            max_tool_calls_per_critic=2,
                            on_event=lambda ev: ev_queue.put(("war_event", ev)),
                            stop_event=stop_ev,
                            gemini_api_key=gemini_key,
                            census_api_key=census_key,
                        )
                        result_box["report"] = report
                    except Exception as exc:
                        result_box["error"] = str(exc)
                    finally:
                        ev_queue.put(("done", None))

                t = threading.Thread(target=worker, daemon=True)
                t.start()

                last_ping = time.monotonic()
                while True:
                    if stop_ev.is_set():
                        break
                    try:
                        kind, payload = ev_queue.get(timeout=0.35)
                    except queue.Empty:
                        if time.monotonic() - last_ping >= 15.0:
                            self._send_sse_ping()
                            last_ping = time.monotonic()
                        continue
                    if kind == "done":
                        break
                    self._send_sse("war_event", payload)
                    last_ping = time.monotonic()

                if stop_ev.is_set():
                    print(f"[Web App] Live run {run_id} cancelled by user.", flush=True)
                    return

                if "report" in result_box and result_box["report"].get("attacks"):
                    saved_file = save_web_app_output(result_box["report"])
                    print(f"[Web App] Saved live report -> {saved_file}", flush=True)
                    live_report = dict(result_box["report"])
                    live_report["execution_meta"] = {
                        "mode": "live",
                        "requested_business": pitch["name"],
                        "executed_business": live_report.get("business", {}).get("name", pitch["name"]),
                        "fallback_used": False,
                    }
                    self._send_sse("complete", live_report)
                    return

                fallback_reason = result_box.get("error", "Live API returned no attacks (possible quota or network limit).")
                fallback_used = True
                fallback_key = match_preset_for_industry(pitch["industry"])
                preset = fallback_key
                fb_biz_name = (cached_all.get(preset) or {}).get("business", {}).get("name", preset)
                notice = (
                    f"Fallback Notice: You pitched '{pitch['name']}', but Live Gemini API failed "
                    f"({fallback_reason[:85]}), so we ran Cached Demo '{fb_biz_name}' instead."
                )
                self._send_sse(
                    "war_event",
                    {
                        "time": "00:01",
                        "round": 0,
                        "critic": "judge",
                        "type": "warning",
                        "text": notice,
                        "source_url": "",
                    },
                )

            base_report = cached_all.get(preset) or next(iter(cached_all.values()), None)
            if not base_report:
                self._send_sse("error", {"message": "No cached reports found in tests/."})
                return

            report = dict(base_report)
            executed_name = report.get("business", {}).get("name", preset)
            report["execution_meta"] = {
                "mode": "cached_fallback" if fallback_used else "cached",
                "requested_business": requested_name or executed_name,
                "executed_business": executed_name,
                "fallback_used": fallback_used,
                "reason": fallback_reason[:120] if fallback_used else "",
            }

            for ev in report.get("event_log", []):
                if stop_ev.is_set():
                    print(f"[Web App] Cached run {run_id} cancelled by user.", flush=True)
                    return
                self._send_sse("war_event", ev)
                if delay > 0 and stop_ev.wait(delay):
                    print(f"[Web App] Cached run {run_id} cancelled by user.", flush=True)
                    return

            if not stop_ev.is_set():
                self._send_sse("complete", report)
        except (BrokenPipeError, ConnectionResetError):
            stop_ev.set()
        finally:
            stop_ev.set()
            _unregister_run(run_id)

    def do_OPTIONS(self):  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_POST(self):  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path not in ("/api/stream", "/api/rebuttal", "/api/rebuttal/stream", "/api/stop"):
            self.send_error(404, "Not found")
            return

        is_stop = parsed.path == "/api/stop"
        is_war_stream = parsed.path == "/api/stream"
        is_stream = parsed.path == "/api/rebuttal/stream" or is_war_stream

        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            if is_stream:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.close_connection = True
                self.end_headers()
                self._send_sse("error", {"message": "Invalid JSON request body."})
            else:
                self._send_json(400, {"error": "Invalid JSON request body."})
            return

        if is_war_stream:
            self._handle_war_stream(body if isinstance(body, dict) else {})
            return

        if is_stop:
            rid = str((body or {}).get("run_id", "")).strip()
            cancelled = _cancel_runs(rid)
            print(f"[Web App] Stop requested (run_id={rid or 'ALL'}) -> cancelled {cancelled} active run(s)", flush=True)
            self._send_json(200, {"stopped": True, "cancelled_runs": cancelled, "run_id": rid})
            return

        report = body.get("report")
        message = str(body.get("message", "")).strip()
        raw_target = body.get("target", "auto")
        if isinstance(raw_target, list):
            target = [str(x).strip().lower() for x in raw_target if str(x).strip()] or "auto"
        else:
            target = str(raw_target).strip() or "auto"
        history = body.get("rebuttal_history")
        mode = str(body.get("mode", "live")).strip().lower()
        run_id = str(body.get("run_id", "")).strip() or f"rebuttal-{int(time.time() * 1000)}"
        gemini_key = str(body.get("gemini_api_key", "")).strip()
        census_key = str(body.get("census_api_key", "")).strip()

        cached_err = (
            "Rebuttal Chat is disabled in Cached Mode because critics evaluate custom counter-arguments "
            "with Gemini and live tools. Switch Execution Mode to 'Live API' to run rebuttals (0 tokens used)."
        )
        missing_keys, missing_key_err = _check_missing_keys(gemini_key, census_key, "Live Rebuttal Chat")

        if not is_stream:
            if mode == "cached":
                self._send_json(400, {"error": cached_err})
                return
            if not isinstance(report, dict) or not message:
                self._send_json(400, {"error": "Both 'report' object and non-empty 'message' are required."})
                return
            if missing_keys:
                self._send_json(503, {"error": missing_key_err, "missing_key": missing_keys[0], "missing_keys": missing_keys})
                return

            stop_ev = _register_run(run_id)
            try:
                res = engine.run_rebuttal_round(
                    report,
                    message,
                    target_critic=target,
                    rebuttal_history=history,
                    stop_event=stop_ev,
                    gemini_api_key=gemini_key,
                    census_api_key=census_key,
                )
                saved_file = save_web_app_output(res["updated_report"])
                print(f"[Web App] Rebuttal Turn {res['turn_result']['turn_num']} saved -> {saved_file.name}", flush=True)
                self._send_json(200, res)
            except Exception as exc:
                self._send_json(500, {"error": f"Rebuttal failed: {exc}"})
            finally:
                stop_ev.set()
                _unregister_run(run_id)
            return

        # SSE Streaming endpoint: /api/rebuttal/stream
        stop_ev = _register_run(run_id)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.close_connection = True
        self.end_headers()

        try:
            if mode == "cached":
                self._send_sse("error", {"message": cached_err})
                return
            if not isinstance(report, dict) or not message:
                self._send_sse("error", {"message": "Both 'report' object and non-empty 'message' are required."})
                return
            if missing_keys:
                self._send_sse("error", {"message": missing_key_err, "missing_key": missing_keys[0], "missing_keys": missing_keys})
                return

            ev_queue: queue.Queue = queue.Queue()
            result_box: dict = {}

            def worker():
                try:
                    res = engine.run_rebuttal_round(
                        report,
                        message,
                        target_critic=target,
                        rebuttal_history=history,
                        on_event=lambda ev: ev_queue.put(("war_event", ev)),
                        stop_event=stop_ev,
                        gemini_api_key=gemini_key,
                        census_api_key=census_key,
                    )
                    result_box["res"] = res
                except Exception as exc:
                    result_box["error"] = str(exc)
                finally:
                    ev_queue.put(("done", None))

            t = threading.Thread(target=worker, daemon=True)
            t.start()

            while True:
                if stop_ev.is_set():
                    break
                try:
                    kind, payload = ev_queue.get(timeout=0.35)
                except queue.Empty:
                    continue
                if kind == "done":
                    break
                self._send_sse("war_event", payload)

            if stop_ev.is_set():
                print(f"[Web App] Rebuttal {run_id} cancelled by user.", flush=True)
                return

            if "res" in result_box:
                res = result_box["res"]
                saved_file = save_web_app_output(res["updated_report"])
                print(f"[Web App] Rebuttal Turn {res['turn_result']['turn_num']} (SSE) saved -> {saved_file.name}", flush=True)
                self._send_sse("complete", res)
            else:
                self._send_sse("error", {"message": f"Rebuttal failed: {result_box.get('error', 'Unknown error')}"})
        except (BrokenPipeError, ConnectionResetError):
            stop_ev.set()
        finally:
            stop_ev.set()
            _unregister_run(run_id)


def main():
    env_port = os.environ.get("PORT")
    default_host = "0.0.0.0" if env_port else "127.0.0.1"
    default_port = int(env_port) if env_port else 8050

    parser = argparse.ArgumentParser(description="Startup War Room Live SSE Server")
    parser.add_argument("--host", default=default_host)
    parser.add_argument("--port", type=int, default=default_port)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), WarRoomHandler)
    print(f"Startup War Room App running at: http://{args.host}:{args.port}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down War Room server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
