from __future__ import annotations

import hmac
import json
import logging
import mimetypes
import os
import secrets
import sys
import threading
import time
import urllib.parse
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import VERSION, autostart, ocr, shortcut
from .categorize import CATEGORIES, COLORS
from .util import app_label, day_str, shift_day, today_str

log = logging.getLogger("server")

IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".svg": "image/svg+xml"}
STATIC_FILES = {"index.html", "app.js", "style.css", "favicon.svg"}


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _validate_day(value: str) -> str:
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return value
    except Exception:
        raise ApiError("日期格式不正确，应为 YYYY-MM-DD")


def _load_api_token(cfg) -> str:
    path = Path(cfg.data_dir) / "api_token"
    try:
        token = path.read_text("ascii").strip()
        if len(token) >= 32:
            return token
    except Exception:
        pass
    token = secrets.token_urlsafe(32)
    try:
        path.write_text(token, "ascii")
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass
    except Exception:
        log.warning("无法写入 API token 文件，本次运行使用临时 token")
    return token


def _settings_view(cfg) -> tuple[dict, bool]:
    data = cfg.all()
    has_key = bool(data.get("llm_api_key"))
    data["llm_api_key"] = ""
    return data, has_key


def make_handler(app, token: str = "", port: int = 8787):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    allowed_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = f"ScreenTrace/{VERSION}"

        def end_headers(self):
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                "connect-src 'self'; font-src 'self'; object-src 'none'; "
                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
            )
            super().end_headers()

        def _request_origin_ok(self) -> bool:
            host = (self.headers.get("Host") or "").strip().lower()
            if host not in allowed_hosts:
                return False
            origin = (self.headers.get("Origin") or "").strip().lower().rstrip("/")
            if origin and origin not in allowed_origins:
                return False
            site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if site and site not in ("same-origin", "none"):
                return False
            return True

        def _token_ok(self) -> bool:
            if not token:
                return True
            supplied = (self.headers.get("X-ST-Token") or "").strip()
            if supplied and hmac.compare_digest(supplied, token):
                return True
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get("Cookie") or "")
            except Exception:
                return False
            morsel = cookie.get("st_token")
            return bool(morsel and hmac.compare_digest(morsel.value, token))

        def log_message(self, fmt, *args):
            log.debug("%s - %s", self.address_string(), fmt % args)

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_HEAD(self):
            self._handle("HEAD")

        def _handle(self, method):
            parsed = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(parsed.path)
            query = urllib.parse.parse_qs(parsed.query)
            try:
                if not self._request_origin_ok():
                    return self._send_json({"ok": False, "error": "来源校验失败"}, status=403)
                if path.startswith("/api/"):
                    if path != "/api/health" and not self._token_ok():
                        return self._send_json({"ok": False, "error": "未授权的本机请求"}, status=403)
                    if method == "HEAD":
                        return self._send_json({"ok": True})
                    body = self._read_body() if method == "POST" else {}
                    result = handle_api(app, method, path, query, body)
                    if isinstance(result, tuple):
                        kind = result[0]
                        if kind == "image":
                            return self._send_image(result[1])
                        if kind == "download":
                            return self._send_download(result[1], result[2])
                        if kind == "text":
                            return self._send_bytes(result[1].encode("utf-8"), "text/plain; charset=utf-8")
                    return self._send_json(result)
                if method == "HEAD":
                    self.send_response(200)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._serve_static(path)
            except ApiError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=exc.status)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as exc:
                log.exception("请求处理失败 %s %s", method, path)
                self._send_json({"ok": False, "error": f"服务器内部错误：{exc}"}, status=500)

        def _read_body(self) -> dict:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0:
                return {}
            if length > 4 * 1024 * 1024:
                raise ApiError("请求体过大", 413)
            raw = self.rfile.read(length)
            if not raw:
                return {}
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                raise ApiError("请求体不是合法 JSON")
            if not isinstance(data, dict):
                raise ApiError("请求体必须是 JSON 对象")
            return data

        def _send_json(self, obj, status: int = 200):
            payload = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def _send_bytes(self, payload: bytes, ctype: str, extra: dict | None = None):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def _send_image(self, path: Path):
            path = Path(path)
            if not path.exists():
                return self._send_json({"ok": False, "error": "图片不存在"}, status=404)
            ctype = IMAGE_TYPES.get(path.suffix.lower(), "application/octet-stream")
            payload = path.read_bytes()
            self._send_bytes(payload, ctype, {"Cache-Control": "private, max-age=3600"})

        def _send_download(self, filename: str, obj):
            payload = json.dumps(obj, ensure_ascii=False, indent=2, default=str).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def _serve_static(self, path: str):
            if path in ("/", ""):
                name = "index.html"
            elif path.startswith("/"):
                name = path.lstrip("/")
            else:
                raise ApiError("路径不合法", 400)
            if name not in STATIC_FILES:
                return self._send_json({"ok": False, "error": "未找到"}, status=404)
            file_path = Path(app.cfg.web_dir) / name
            if not file_path.exists():
                return self._send_json({"ok": False, "error": "未找到页面"}, status=404)
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
            payload = file_path.read_bytes()
            extra = {"Cache-Control": "no-store"}
            if name == "index.html" and token:
                extra["Set-Cookie"] = f"st_token={token}; Path=/; HttpOnly; SameSite=Strict"
            self._send_bytes(payload, f"{ctype}; charset=utf-8" if ctype.startswith("text/") else ctype, extra)

    return Handler


class _QuietHTTPServer(ThreadingHTTPServer):
    """窗口/浏览器主动断开连接时不打印整段 traceback。"""

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        log.exception("请求处理异常：%s", client_address)


class Server(threading.Thread):
    def __init__(self, app):
        super().__init__(name="http", daemon=True)
        self.app = app
        port = int(app.cfg.get("port") or 8787)
        self.token = _load_api_token(app.cfg)
        app.api_token = self.token
        self.httpd = _QuietHTTPServer(("127.0.0.1", port), make_handler(app, self.token, port))
        self.httpd.daemon_threads = True

    def run(self):
        log.info("面板地址 http://127.0.0.1:%s/", self.httpd.server_address[1])
        self.httpd.serve_forever(poll_interval=0.5)

    def stop(self):
        try:
            self.httpd.shutdown()
        finally:
            self.httpd.server_close()


# ------------------------------------------------------------------ API

def handle_api(app, method: str, path: str, query: dict, body: dict):
    db = app.db
    cfg = app.cfg
    metrics = app.metrics

    if path == "/api/health":
        return {"ok": True, "version": VERSION, "pid": os.getpid(), "started_at": app.started_at}

    if path == "/api/meta":
        return {
            "app": "时迹", "en": "ScreenTrace", "version": VERSION,
            "categories": [{"name": n, "color": COLORS[n]} for n in CATEGORIES],
            "focus": ["开发", "阅读", "办公"],
            "leisure": ["娱乐", "游戏"],
            "port": int(cfg.get("port") or 8787),
            "url": app.url(),
            "started_at": app.started_at,
            "data_dir": str(cfg.data_dir),
        }

    if path == "/api/status":
        plugins = app.plugins.list_plugins()
        today = today_str()
        sess = db.q1("SELECT COUNT(*) AS c FROM sessions WHERE day = ?", (today,))
        shots = db.q1("SELECT COUNT(*) AS c FROM shots WHERE day = ?", (today,))
        return {
            "running": True, "version": VERSION, "started_at": app.started_at, "url": app.url(),
            "paused": bool(cfg.get("paused")), "autostart": autostart.is_enabled(),
            "demo": db.has_demo(), "data_dir": str(cfg.data_dir),
            "ui": bool(getattr(app, "ui_attached", False)
                       or getattr(app, "ui_client_pids", None)),
            "screenshots": app.shots.status(), "ocr": ocr.status(),
            "collection": app.collector.snapshot(),
            "counts": {
                "sessions": int(sess["c"] if sess else 0),
                "shots": int(shots["c"] if shots else 0),
            },
            "plugins": {
                "total": len(plugins),
                "running": sum(1 for p in plugins if p["status"] == "running"),
                "errors": sum(1 for p in plugins if p["status"] == "error"),
            },
            "digest_time": cfg.get("digest_time"),
            "llm_enabled": bool(cfg.get("llm_enabled")),
            "trusted": bool(cfg.get("plugins_trusted")),
        }

    if path == "/api/live":
        live = metrics.live_summary()
        snap = app.collector.snapshot()
        current = snap.get("current")
        if current:
            current = dict(current)
            current["label"] = app_label(current["app"])
            current["color"] = COLORS.get(current.get("category"), "#64748B")
        exists = db.q1("SELECT 1 FROM digests WHERE day = ?", (today_str(),))
        return {
            "paused": snap["paused"], "idle": snap["idle"], "idle_secs": snap["idle_secs"],
            "collection_ok": (time.time() - (snap.get("last_tick") or 0)) < 5,
            "current": current, "today": live,
            "demo": db.has_demo(), "digest_exists": bool(exists),
            "now": time.time(),
        }

    if path == "/api/day":
        day = _validate_day((query.get("date") or [today_str()])[0])
        stats = metrics.compute_day(day)
        from . import insights
        stats["one_liner"] = insights.one_liner(stats)
        stats["category_colors"] = COLORS
        return stats

    if path == "/api/report":
        from .report import build_report
        range_key = (query.get("range") or ["week"])[0]
        end_day = _validate_day((query.get("end") or [today_str()])[0])
        return build_report(metrics, range_key=range_key, end_day=end_day)

    if path == "/api/heatmap":
        try:
            days = int((query.get("days") or ["35"])[0])
        except ValueError:
            days = 35
        return metrics.heatmap(days)

    if path == "/api/apps":
        try:
            days = int((query.get("days") or ["14"])[0])
        except ValueError:
            days = 14
        return metrics.apps_summary(days)

    if path == "/api/app":
        name = (query.get("name") or [""])[0]
        if not name:
            raise ApiError("缺少应用名")
        try:
            days = int((query.get("days") or ["30"])[0])
        except ValueError:
            days = 30
        return metrics.app_detail(name, days)

    if path == "/api/shots":
        day = _validate_day((query.get("date") or [today_str()])[0])
        category = (query.get("category") or [""])[0]
        if category:
            rows = db.q("SELECT id, ts, app, title, category, keywords, thumb, path, is_demo FROM shots "
                        "WHERE day = ? AND category = ? ORDER BY ts DESC", (day, category))
        else:
            rows = db.q("SELECT id, ts, app, title, category, keywords, thumb, path, is_demo FROM shots "
                        "WHERE day = ? ORDER BY ts DESC", (day,))
        items = []
        for row in rows:
            try:
                keywords = json.loads(row["keywords"] or "[]")
            except Exception:
                keywords = []
            items.append({
                "id": row["id"], "ts": row["ts"], "app": row["app"],
                "label": app_label(row["app"]), "title": row["title"],
                "category": row["category"], "keywords": keywords,
                "demo": bool(row["is_demo"]),
                "image": f"/api/shot/image?id={row['id']}",
                "thumb": f"/api/shot/image?id={row['id']}&thumb=1",
                "has_thumb": bool(row["thumb"]),
            })
        return {"date": day, "count": len(items), "items": items}

    if path == "/api/shot":
        try:
            shot_id = int((query.get("id") or ["0"])[0])
        except ValueError:
            raise ApiError("id 不合法")
        row = db.q1("SELECT * FROM shots WHERE id = ?", (shot_id,))
        if not row:
            raise ApiError("截图不存在", 404)
        try:
            keywords = json.loads(row["keywords"] or "[]")
        except Exception:
            keywords = []
        return {
            "id": row["id"], "ts": row["ts"], "day": row["day"], "app": row["app"],
            "label": app_label(row["app"]), "title": row["title"], "category": row["category"],
            "keywords": keywords, "ocr_text": row["ocr_text"], "demo": bool(row["is_demo"]),
            "image": f"/api/shot/image?id={row['id']}",
        }

    if path == "/api/shot/image":
        try:
            shot_id = int((query.get("id") or ["0"])[0])
        except ValueError:
            raise ApiError("id 不合法")
        thumb = (query.get("thumb") or ["0"])[0] in ("1", "true", "yes")
        row = db.q1("SELECT path, thumb FROM shots WHERE id = ?", (shot_id,))
        if not row:
            raise ApiError("截图不存在", 404)
        target = Path(row["thumb"] if (thumb and row["thumb"]) else row["path"])
        base = Path(cfg.shots_dir).resolve()
        try:
            target = target.resolve()
            target.relative_to(base)
        except (OSError, ValueError):
            raise ApiError("图片不可用", 404)
        if not target.exists():
            raise ApiError("图片不可用", 404)
        return ("image", target)

    if path == "/api/digests" and method == "GET":
        rows = db.q("SELECT day, ts, trigger, one_liner, stats, is_demo FROM digests ORDER BY day DESC LIMIT 60")
        items = []
        for row in rows:
            try:
                stats = json.loads(row["stats"] or "{}")
            except Exception:
                stats = {}
            items.append({
                "day": row["day"], "ts": row["ts"], "trigger": row["trigger"],
                "one_liner": row["one_liner"], "demo": bool(row["is_demo"]),
                "score": (stats.get("score") or {}).get("total"),
                "active_sec": stats.get("active_sec", 0),
            })
        return {"items": items}

    if path == "/api/digest":
        day = _validate_day((query.get("date") or [today_str()])[0])
        payload = metrics.digest_payload(day)
        if not payload:
            return {"ok": False, "error": "这一天还没有复盘"}
        return payload

    if path == "/api/digest/generate" and method == "POST":
        day = _validate_day(body.get("date") or today_str())
        result = app.digest.generate(
            day, trigger=body.get("trigger") or "manual",
            allow_llm=body.get("llm", True), notify=body.get("notify", True),
        )
        return result

    if path == "/api/pause" and method == "POST":
        paused = bool(body.get("paused"))
        cfg.set("paused", paused)
        if paused:
            app.collector.stop_current("paused")
        return {"ok": True, "paused": paused}

    if path == "/api/settings":
        if method == "GET":
            settings, has_key = _settings_view(cfg)
            return {
                "settings": settings,
                "llm_api_key_set": has_key,
                "autostart": autostart.is_enabled(),
                "shortcut": shortcut.is_enabled(),
                "shortcut_path": str(shortcut.shortcut_path()),
                "ocr": ocr.status(),
                "data_dir": str(cfg.data_dir),
                "version": VERSION,
                "demo": db.has_demo(),
                "categories": CATEGORIES,
            }
        if body.get("clear_llm_key"):
            cfg.set("llm_api_key", "")
        raw = body.get("settings") if isinstance(body.get("settings"), dict) else body
        changes = _sanitize_settings(raw)
        if "desktop_shortcut" in changes:
            try:
                shortcut.sync(bool(changes["desktop_shortcut"]))
            except Exception as exc:
                log.exception("桌面快捷方式操作失败")
                raise ApiError(f"桌面快捷方式操作失败：{exc}")
        if changes:
            cfg.update(changes)
        settings, has_key = _settings_view(cfg)
        return {"ok": True, "settings": settings, "llm_api_key_set": has_key,
                "shortcut": shortcut.is_enabled(),
                "shortcut_path": str(shortcut.shortcut_path())}

    if path == "/api/rules":
        if method == "GET":
            rows = db.q("SELECT * FROM rules ORDER BY priority DESC, id ASC")
            return {"items": [dict(r) for r in rows]}
        pattern = str(body.get("pattern") or "").strip()
        category = str(body.get("category") or "")
        if not pattern:
            raise ApiError("规则内容不能为空")
        if category not in CATEGORIES:
            raise ApiError("分类不合法")
        try:
            priority = max(0, min(999, int(body.get("priority") or 100)))
        except (TypeError, ValueError):
            priority = 100
        enabled = 1 if body.get("enabled", True) else 0
        rule_id = body.get("id")
        if rule_id:
            try:
                rid = int(rule_id)
            except (TypeError, ValueError):
                raise ApiError("规则 id 不合法")
            db.ex("UPDATE rules SET pattern=?, category=?, priority=?, enabled=? WHERE id=?",
                  (pattern, category, priority, enabled, rid))
        else:
            db.ex("INSERT INTO rules(pattern, category, priority, enabled) VALUES (?,?,?,?)",
                  (pattern, category, priority, enabled))
        app.rules.reload()
        return {"ok": True}

    if path == "/api/rules/delete" and method == "POST":
        try:
            rule_id = int(body.get("id") or 0)
        except (TypeError, ValueError):
            raise ApiError("id 不合法")
        if not rule_id:
            raise ApiError("缺少 id")
        db.ex("DELETE FROM rules WHERE id = ?", (rule_id,))
        app.rules.reload()
        return {"ok": True}

    if path == "/api/budgets":
        if method == "GET":
            rows = db.q("SELECT * FROM budgets ORDER BY minutes DESC")
            return {"items": [dict(r) for r in rows], "categories": CATEGORIES}
        items = body.get("items") or []
        if not isinstance(items, list):
            raise ApiError("items 必须是数组")
        for item in items:
            category = item.get("category")
            if category not in CATEGORIES:
                continue
            try:
                minutes = int(item.get("minutes") or 0)
            except (TypeError, ValueError):
                minutes = 0
            minutes = max(0, min(1440, minutes))
            if minutes <= 0:
                db.ex("DELETE FROM budgets WHERE category = ?", (category,))
            else:
                db.ex("INSERT INTO budgets(category, minutes) VALUES (?,?) "
                      "ON CONFLICT(category) DO UPDATE SET minutes = excluded.minutes", (category, minutes))
        metrics.invalidate()
        return {"ok": True}

    if path == "/api/plugins" and method == "GET":
        return {
            "plugins": app.plugins.list_plugins(),
            "trusted": bool(cfg.get("plugins_trusted")),
            "dir": str(cfg.plugins_dir),
            "template": (Path(cfg.plugins_dir) / "_template.py").exists(),
        }

    if path == "/api/plugins/reload" and method == "POST":
        pid = body.get("id")
        ok = app.plugins.reload(pid)
        return {"ok": bool(ok), "plugins": app.plugins.list_plugins()}

    if path == "/api/plugins/toggle" and method == "POST":
        pid = str(body.get("id") or "")
        if not pid:
            raise ApiError("缺少插件 id")
        if not app.plugins.set_enabled(pid, bool(body.get("enabled"))):
            raise ApiError("插件 id 不合法")
        return {"ok": True, "plugins": app.plugins.list_plugins()}

    if path == "/api/plugins/create" and method == "POST":
        return app.plugins.create_plugin(
            str(body.get("id") or ""), str(body.get("name") or ""), str(body.get("description") or "")
        )

    if path == "/api/plugins/code":
        if method == "GET":
            pid = (query.get("id") or [""])[0]
            code = app.plugins.get_code(pid)
            if code is None:
                raise ApiError("插件不存在", 404)
            return {"id": pid, "code": code}
        pid = str(body.get("id") or "")
        code = body.get("code")
        if not pid or not isinstance(code, str):
            raise ApiError("参数不完整")
        return app.plugins.save_code(pid, code)

    if path == "/api/plugins/command" and method == "POST":
        return app.plugins.run_command(str(body.get("plugin") or ""), str(body.get("command") or ""))

    if path == "/api/plugins/logs":
        try:
            lines = int((query.get("lines") or ["200"])[0])
        except ValueError:
            lines = 200
        return ("text", app.plugins.read_logs(lines))

    if path == "/api/plugins/template":
        template = Path(cfg.plugins_dir) / "_template.py"
        if not template.exists():
            raise ApiError("模板不存在", 404)
        return ("text", template.read_text("utf-8"))

    if path == "/api/widgets":
        return {
            "widgets": app.plugins.widgets(),
            "commands": app.plugins.commands(),
            "trusted": bool(cfg.get("plugins_trusted")),
        }

    if path == "/api/autostart" and method == "POST":
        enabled = bool(body.get("enabled"))
        if enabled:
            autostart.enable()
        else:
            autostart.disable()
        return {"ok": True, "enabled": autostart.is_enabled(), "command": autostart.get_command()}

    if path == "/api/demo/clear" and method == "POST":
        rows = db.q("SELECT path, thumb FROM shots WHERE is_demo = 1")
        s = db.q1("SELECT COUNT(*) AS c FROM sessions WHERE is_demo = 1")
        d = db.q1("SELECT COUNT(*) AS c FROM digests WHERE is_demo = 1")
        for row in rows:
            for key in ("path", "thumb"):
                try:
                    p = Path(row[key])
                    if p and p.exists():
                        p.unlink()
                except Exception:
                    pass
        db.ex("DELETE FROM sessions WHERE is_demo = 1")
        db.ex("DELETE FROM digests WHERE is_demo = 1")
        db.ex("DELETE FROM shots WHERE is_demo = 1")
        try:
            for spec in json.loads(db.meta_get("demo_plugin_kv") or "[]"):
                plugin, _, key = str(spec).partition(":")
                if plugin and key:
                    db.ex("DELETE FROM plugin_kv WHERE plugin = ? AND key = ?", (plugin, key))
        except Exception:
            pass
        db.ex("DELETE FROM meta WHERE key = 'demo_plugin_kv'")
        db.meta_set("demo_seeded", "1")
        app.invalidate_demo()
        metrics.invalidate()
        return {"ok": True, "sessions": int(s["c"] if s else 0), "digests": int(d["c"] if d else 0),
                "shots": len(rows)}

    if path == "/api/shots/clear" and method == "POST":
        day = body.get("date")
        removed = 0
        if day:
            day = _validate_day(day)
            rows = db.q("SELECT path, thumb FROM shots WHERE day = ?", (day,))
            removed = len(rows)
            db.ex("DELETE FROM shots WHERE day = ?", (day,))
            folder = Path(cfg.shots_dir) / day
            if folder.exists():
                import shutil
                shutil.rmtree(folder, ignore_errors=True)
            metrics.invalidate(day)
        else:
            rows = db.q("SELECT path, thumb FROM shots")
            removed = len(rows)
            db.ex("DELETE FROM shots")
            base = Path(cfg.shots_dir)
            if base.exists():
                import shutil
                for child in base.iterdir():
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
            metrics.invalidate()
        return {"ok": True, "removed": removed}

    if path == "/api/shot/delete" and method == "POST":
        try:
            shot_id = int(body.get("id") or 0)
        except (TypeError, ValueError):
            shot_id = 0
        row = db.q1("SELECT path, thumb, day FROM shots WHERE id = ?", (shot_id,))
        if not row:
            raise ApiError("截图不存在", 404)
        base = Path(cfg.shots_dir).resolve()
        for key in ("path", "thumb"):
            try:
                p = Path(row[key]).resolve()
                p.relative_to(base)
                if p.exists():
                    p.unlink()
            except (OSError, ValueError):
                pass
        db.ex("DELETE FROM shots WHERE id = ?", (shot_id,))
        metrics.invalidate(row["day"])
        return {"ok": True}

    if path == "/api/shots/capture" and method == "POST":
        if app.demo_active():
            return {"ok": False, "error": "演示模式下不会截取真实屏幕。清除演示数据后即可截图。"}
        shot = app.shots.capture_once(force=True)
        if not shot:
            return {"ok": False, "error": "当前无法截图（可能已暂停、窗口敏感或系统限制）"}
        return {"ok": True, "shot": {k: shot[k] for k in ("id", "ts", "app", "category", "keywords")}}

    if path == "/api/data/clear" and method == "POST":
        db.ex("DELETE FROM sessions")
        db.ex("DELETE FROM shots")
        db.ex("DELETE FROM digests")
        db.ex("DELETE FROM events")
        db.ex("DELETE FROM plugin_kv")
        base = Path(cfg.shots_dir)
        if base.exists():
            import shutil
            for child in base.iterdir():
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
        for log_path in Path(cfg.logs_dir).rglob("*.log"):
            try:
                log_path.write_text("", "utf-8")
            except Exception:
                pass
        try:
            (Path(cfg.data_dir) / ".clear_webview").write_text("1", "utf-8")
        except Exception:
            pass
        db.meta_set("demo_seeded", "1")
        app.invalidate_demo()
        metrics.invalidate()
        try:
            app.plugins.access_log.reset()
        except Exception:
            pass
        return {"ok": True, "webview": "next_start"}

    if path == "/api/audit" and method == "GET":
        return _audit_payload(app)

    if path == "/api/audit/delete" and method == "POST":
        source = str(body.get("source") or "").strip()
        return _audit_delete(app, source)

    if path == "/api/export" and method == "GET":
        cutoff = shift_day(today_str(), -180)
        sessions = [dict(r) for r in db.q("SELECT * FROM sessions WHERE day >= ? ORDER BY start_ts", (cutoff,))]
        digests = [dict(r) for r in db.q("SELECT * FROM digests ORDER BY day")]
        rules = [dict(r) for r in db.q("SELECT * FROM rules ORDER BY priority DESC")]
        budgets = [dict(r) for r in db.q("SELECT * FROM budgets")]
        shots = [dict(r) for r in db.q(
            "SELECT id, ts, day, app, title, category, keywords, w, h FROM shots WHERE day >= ?", (cutoff,))]
        settings = cfg.all()
        if settings.get("llm_api_key"):
            settings["llm_api_key"] = "<hidden>"
        export = {
            "app": "时迹 ScreenTrace", "version": VERSION,
            "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "settings": settings, "rules": rules, "budgets": budgets,
            "sessions": sessions, "digests": digests, "shots": shots,
        }
        return ("download", f"timetrace-export-{today_str()}.json", export)

    if path == "/api/open-data" and method == "POST":
        try:
            os.startfile(str(cfg.data_dir))
            return {"ok": True}
        except Exception as exc:
            raise ApiError(f"无法打开目录：{exc}")

    if path == "/api/ui/attach" and method == "POST":
        try:
            pid = int(body.get("pid") or 0)
        except (TypeError, ValueError):
            pid = 0
        if pid > 0:
            app.ui_client_pids.add(pid)
        return {"ok": pid > 0}

    if path == "/api/ui/detach" and method == "POST":
        try:
            pid = int(body.get("pid") or 0)
        except (TypeError, ValueError):
            pid = 0
        app.ui_client_pids.discard(pid)
        return {"ok": True}

    if path == "/api/ui/show" and method == "POST":
        hook = getattr(app, "ui_show", None)
        if callable(hook):
            ok = hook()
            return {"ok": bool(ok), "reason": None if ok else "窗口未能唤起"}
        from .desktop import focus_existing_window

        pids = list(getattr(app, "ui_client_pids", ()) or ())
        if focus_existing_window(pids):
            return {"ok": True}
        if pids:
            app.ui_client_pids.clear()
        return {"ok": False, "reason": "当前没有可用的桌面窗口"}

    if path == "/api/shutdown" and method == "POST":
        threading.Timer(0.4, app.request_stop).start()
        return {"ok": True, "message": "正在退出，晚安。"}

    raise ApiError(f"未知接口：{method} {path}", 404)


def _path_bytes(path: Path) -> int:
    try:
        if path.is_file():
            return path.stat().st_size
        if path.is_dir():
            return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    except Exception:
        pass
    return 0


def _sanitize_settings(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ApiError("设置必须是 JSON 对象")
    changes = {}
    bool_keys = ["screenshots_enabled", "digest_on_shutdown", "digest_on_long_idle",
                 "open_browser_on_start", "plugins_trusted", "desktop_shortcut",
                 "llm_enabled", "llm_share_keywords"]
    int_ranges = {
        "idle_seconds": (30, 3600), "screenshot_interval": (30, 7200),
        "screenshot_retention_days": (1, 90), "screenshot_max_width": (640, 3840),
        "screenshot_jpeg_quality": (40, 92), "long_idle_minutes": (5, 180),
        "switch_tax_minutes": (0, 15), "deep_block_minutes": (5, 120),
        "ocr_retention_days": (1, 90), "title_retention_days": (1, 365),
    }
    for key in bool_keys:
        if key in raw:
            changes[key] = bool(raw[key])
    for key, (low, high) in int_ranges.items():
        if key in raw:
            try:
                changes[key] = max(low, min(high, int(raw[key])))
            except (TypeError, ValueError):
                pass
    if "sample_interval" in raw:
        try:
            changes["sample_interval"] = max(0.5, min(10.0, float(raw["sample_interval"])))
        except (TypeError, ValueError):
            pass
    if "digest_time" in raw:
        value = str(raw["digest_time"])
        try:
            datetime.strptime(value, "%H:%M")
            changes["digest_time"] = value
        except ValueError:
            pass
    if "shot_scope" in raw:
        scope = str(raw["shot_scope"])
        if scope in ("active_screen", "active_window", "all_screens"):
            changes["shot_scope"] = scope
    if "exclude_keywords" in raw:
        value = raw["exclude_keywords"]
        if isinstance(value, str):
            value = [x.strip() for x in value.replace("，", "\n").replace(",", "\n").splitlines()]
        if isinstance(value, list):
            cleaned = []
            for item in value:
                text = str(item).strip()
                if text and text not in cleaned:
                    cleaned.append(text)
            changes["exclude_keywords"] = cleaned[:80]
    if "llm_base_url" in raw:
        value = str(raw["llm_base_url"]).strip().rstrip("/")
        if value:
            parsed = urllib.parse.urlparse(value)
            local = parsed.hostname in ("127.0.0.1", "localhost", "::1")
            if parsed.scheme == "https" and parsed.netloc:
                changes["llm_base_url"] = value
            elif parsed.scheme == "http" and local:
                changes["llm_base_url"] = value
            else:
                raise ApiError("LLM 接口必须使用 https（本机地址可用 http）")
        else:
            changes["llm_base_url"] = ""
    if "llm_api_key" in raw:
        value = str(raw["llm_api_key"]).strip()
        if value:
            changes["llm_api_key"] = value
    if "llm_model" in raw:
        changes["llm_model"] = str(raw["llm_model"]).strip()
    return changes


def _plugin_json(db, plugin: str, key: str, default=None):
    row = db.q1("SELECT value FROM plugin_kv WHERE plugin = ? AND key = ?", (plugin, key))
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except Exception:
        return row["value"]


def _audit_payload(app) -> dict:
    db = app.db
    cfg = app.cfg
    sess = db.q1("SELECT COUNT(*) AS c, COALESCE(SUM(is_demo),0) AS demo FROM sessions")
    shots = db.q1(
        "SELECT COUNT(*) AS c, COALESCE(SUM(is_demo),0) AS demo, "
        "COALESCE(SUM(LENGTH(ocr_text)),0) AS ocr_chars, "
        "COALESCE(SUM(CASE WHEN LENGTH(ocr_text) > 0 THEN 1 ELSE 0 END),0) AS ocr_rows "
        "FROM shots"
    )
    digests = db.q1("SELECT COUNT(*) AS c, COALESCE(SUM(is_demo),0) AS demo FROM digests")
    kv = db.q1("SELECT COUNT(*) AS c, COALESCE(SUM(LENGTH(value)),0) AS bytes FROM plugin_kv")
    kv_by_plugin = {r["plugin"]: int(r["c"]) for r in db.q(
        "SELECT plugin, COUNT(*) AS c FROM plugin_kv GROUP BY plugin")}
    shots_bytes = _path_bytes(Path(cfg.shots_dir))
    logs_bytes = _path_bytes(Path(cfg.logs_dir))
    db_bytes = sum(_path_bytes(Path(str(cfg.db_path) + suffix)) for suffix in ("", "-wal", "-shm"))
    log_files = [p for p in Path(cfg.logs_dir).rglob("*") if p.is_file()] if Path(cfg.logs_dir).exists() else []

    plugins = app.plugins.list_plugins()
    access = {item["plugin"]: item for item in app.plugins.access_snapshot()}
    media_ids = {"camera_presence", "voice_ambience", "voice_command"}
    for item in plugins:
        item["media"] = item["id"] in media_ids
        item["kv_rows"] = int(kv_by_plugin.get(item["id"], 0))
        item["access"] = access.get(item["id"])

    cam_enabled = bool(_plugin_json(db, "camera_presence", "enabled", False))
    cam_stats = _plugin_json(db, "camera_presence", "stats", {}) or {}
    voice_enabled = bool(_plugin_json(db, "voice_ambience", "enabled", False))
    voice_stats = _plugin_json(db, "voice_ambience", "stats", {}) or {}
    voice_cmd_enabled = bool(_plugin_json(db, "voice_command", "enabled", False))
    voice_cmd_state = _plugin_json(db, "voice_command", "state", {}) or {}
    media = {
        "camera": {"enabled": cam_enabled, "samples": cam_stats.get("samples", 0),
                   "updated": cam_stats.get("last_ts") or cam_stats.get("updated"),
                   "detail": "镜头前秒数、画面活动、离开次数"},
        "voice": {"enabled": voice_enabled, "samples": voice_stats.get("samples", 0),
                  "updated": voice_stats.get("last_ts") or voice_stats.get("updated"),
                  "detail": "人声秒数、发声次数、环境 dBFS"},
        "voice_commands": {"enabled": voice_cmd_enabled, "count": voice_cmd_state.get("count", 0),
                           "updated": voice_cmd_state.get("updated"),
                           "detail": "本机固定语音命令，不保存音频"},
    }

    sources = [
        {"id": "sessions", "name": "窗口会话", "count": int(sess["c"] if sess else 0),
         "demo": int(sess["demo"] if sess else 0), "bytes": None,
         "detail": "应用名、窗口标题、分类、起止时间"},
        {"id": "shots", "name": "屏幕截图与缩略图", "count": int(shots["c"] if shots else 0),
         "demo": int(shots["demo"] if shots else 0), "bytes": shots_bytes,
         "detail": "原图与缩略图文件；可能包含屏幕内容"},
        {"id": "ocr", "name": "OCR 文本与关键词", "count": int(shots["ocr_rows"] if shots else 0),
         "bytes": int(shots["ocr_chars"] if shots else 0), "chars": int(shots["ocr_chars"] if shots else 0),
         "detail": "截图里识别出的文字与关键词；可单独清空"},
        {"id": "digests", "name": "每日复盘", "count": int(digests["c"] if digests else 0),
         "demo": int(digests["demo"] if digests else 0), "bytes": None,
         "detail": "一句话、分析、建议与当日统计"},
        {"id": "camera", "name": "摄像头聚合", "count": int(kv_by_plugin.get("camera_presence", 0)),
         "bytes": None, "detail": media["camera"]["detail"]},
        {"id": "voice", "name": "声场聚合", "count": int(kv_by_plugin.get("voice_ambience", 0)),
         "bytes": None, "detail": media["voice"]["detail"]},
        {"id": "voice_commands", "name": "语音指令记录", "count": int(kv_by_plugin.get("voice_command", 0)),
         "bytes": None, "detail": media["voice_commands"]["detail"]},
        {"id": "plugin_kv", "name": "全部插件数据", "count": int(kv["c"] if kv else 0),
         "bytes": int(kv["bytes"] if kv else 0), "detail": "所有插件自己的 KV（含预算/斋戒/语音等）"},
        {"id": "logs", "name": "运行日志", "count": len(log_files), "bytes": logs_bytes,
         "detail": "主程序与插件日志；可清空文件内容"},
    ]

    warnings = []
    if cfg.get("plugins_trusted"):
        warnings.append("插件与主程序同进程运行，可以访问数据库、文件、网络；本页记录的是本次运行中通过 ctx.db 读取/写入了哪些表，不是安全沙箱，也无法阻止插件绕过代理直接访问 ctx.app.db。")
    if cfg.get("llm_enabled"):
        warnings.append("LLM 已开启：生成复盘时聚合统计会发送到你配置的服务商。")
    if cam_enabled or voice_enabled or voice_cmd_enabled:
        warnings.append("摄像头/麦克风/语音指令正在使用硬件；关闭对应插件后会立即释放。")
    warnings.append("数据库与截图未加密；能登录此 Windows 账户的人可以读取。媒体插件不保存原始画面/音频。")

    return {
        "data_dir": str(cfg.data_dir),
        "db_bytes": db_bytes,
        "shots_bytes": shots_bytes,
        "logs_bytes": logs_bytes,
        "total_bytes": db_bytes + shots_bytes + logs_bytes,
        "trusted": bool(cfg.get("plugins_trusted")),
        "llm_enabled": bool(cfg.get("llm_enabled")),
        "has_llm_key": bool(cfg.get("llm_api_key")),
        "totals": {
            "sessions": int(sess["c"] if sess else 0),
            "sessions_demo": int(sess["demo"] if sess else 0),
            "shots": int(shots["c"] if shots else 0),
            "shots_demo": int(shots["demo"] if shots else 0),
            "ocr_rows": int(shots["ocr_rows"] if shots else 0),
            "ocr_chars": int(shots["ocr_chars"] if shots else 0),
            "digests": int(digests["c"] if digests else 0),
            "plugin_rows": int(kv["c"] if kv else 0),
        },
        "sources": sources,
        "media": media,
        "plugins": plugins,
        "access": list(access.values()),
        "warnings": warnings,
    }


def _audit_delete(app, source: str) -> dict:
    db = app.db
    cfg = app.cfg
    if source == "sessions":
        app.collector.stop_current("audit-delete")
        row = db.q1("SELECT COUNT(*) AS c FROM sessions")
        db.ex("DELETE FROM sessions")
        app.metrics.invalidate()
        return {"ok": True, "source": source, "removed": int(row["c"] if row else 0)}
    if source == "shots":
        import shutil
        rows = db.q("SELECT path, thumb FROM shots")
        db.ex("DELETE FROM shots")
        base = Path(cfg.shots_dir)
        if base.exists():
            for child in base.iterdir():
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
        app.metrics.invalidate()
        return {"ok": True, "source": source, "removed": len(rows)}
    if source == "ocr":
        row = db.q1("SELECT COUNT(*) AS c FROM shots WHERE LENGTH(ocr_text) > 0")
        db.ex("UPDATE shots SET ocr_text = '', keywords = '[]'")
        return {"ok": True, "source": source, "removed": int(row["c"] if row else 0)}
    if source == "digests":
        row = db.q1("SELECT COUNT(*) AS c FROM digests")
        db.ex("DELETE FROM digests")
        app.metrics.invalidate()
        return {"ok": True, "source": source, "removed": int(row["c"] if row else 0)}
    if source in ("camera", "voice", "voice_commands"):
        pid = {"camera": "camera_presence", "voice": "voice_ambience",
               "voice_commands": "voice_command"}[source]
        enabled = bool(_plugin_json(db, pid, "enabled", False))
        reset_ok = False
        try:
            reset_ok = bool(app.plugins.run_command(pid, "reset_data").get("ok"))
        except Exception:
            reset_ok = False
        if not reset_ok and enabled:
            try:
                app.plugins.run_command(pid, "toggle")
            except Exception:
                pass
        row = db.q1("SELECT COUNT(*) AS c FROM plugin_kv WHERE plugin = ?", (pid,))
        db.ex("DELETE FROM plugin_kv WHERE plugin = ?", (pid,))
        return {"ok": True, "source": source, "removed": int(row["c"] if row else 0)}
    if source == "plugin_kv":
        for pid in ("camera_presence", "voice_ambience", "voice_command"):
            try:
                app.plugins.run_command(pid, "reset_data")
            except Exception:
                pass
        row = db.q1("SELECT COUNT(*) AS c FROM plugin_kv")
        db.ex("DELETE FROM plugin_kv")
        return {"ok": True, "source": source, "removed": int(row["c"] if row else 0)}
    if source == "logs":
        removed = 0
        for path in Path(cfg.logs_dir).rglob("*.log"):
            try:
                removed += path.stat().st_size
                path.write_text("", "utf-8")
            except Exception:
                pass
        return {"ok": True, "source": source, "removed": 0, "freed_bytes": removed}
    raise ApiError(f"不支持清理来源：{source}")