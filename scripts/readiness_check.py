"""Verify live login and preparation while blocking all reservation writes."""

import json
import logging
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from main import CAPTCHA_LEAD_SECONDS, load_user, reservation_plan
from utils.reserve import reserve


def install_read_only_guard(session, diagnostics):
    request = session.request

    def guarded_request(method, url, *args, **kwargs):
        parsed = urlsplit(url)
        login = parsed.hostname == "passport2.chaoxing.com" and parsed.path == "/fanyalogin"
        if method.upper() not in ("GET", "HEAD") and not (method.upper() == "POST" and login):
            raise RuntimeError("Readiness mode blocks all writes except account login")
        kwargs["verify"] = True
        response = request(method, url, *args, **kwargs)
        if parsed.hostname == "captcha.chaoxing.com" and "/verification/" in parsed.path:
            try:
                body = response.text.strip()
                if not body.startswith("{"):
                    body = body.split("(", 1)[1].rsplit(")", 1)[0]
                data = json.loads(body)
                kind = "check" if "/check/" in parsed.path else "image"
                diagnostics[kind + "_keys"] = ",".join(sorted(data.keys()))
                if isinstance(data.get("result"), bool):
                    diagnostics[kind + "_result"] = str(data["result"])
            except (ValueError, IndexError, TypeError, AttributeError):
                diagnostics["response_format"] = "unrecognized"
        return response

    session.request = guarded_request


class SafeDiagnostics(logging.Handler):
    def __init__(self, diagnostics):
        super().__init__()
        self.diagnostics = diagnostics

    def emit(self, record):
        # Do not emit original messages: failed login URLs may contain credentials.
        if record.args and isinstance(record.args, tuple) and isinstance(record.args[-1], Exception):
            self.diagnostics["last_error_type"] = type(record.args[-1]).__name__
        elif record.msg in ("滑块验证码识别失败: %s", "获取预约参数失败: %s", "登录请求失败: %s", "打开登录页失败: %s") and record.args:
            self.diagnostics["last_error_type"] = str(record.args[-1])


def main():
    diagnostics = {}
    logger = logging.getLogger()
    old_handlers, old_level = logger.handlers[:], logger.level
    logger.handlers, logger.level = [SafeDiagnostics(diagnostics)], logging.INFO
    client = None
    try:
        data = json.loads((Path(__file__).parent.parent / "config.json").read_text(encoding="utf-8-sig"))
        user = load_user(data["reserve"], True)
        day, times = reservation_plan(user)
        client = reserve(enable_slider=True, reserve_next_day=True, request_timeout=15)
        install_read_only_guard(client.requests, diagnostics)
        if not client.get_login_status() or not client.login(user["username"], user["password"])[0]:
            print("READINESS_RESULT=login_failed")
            return 1
        print("LOGIN_RESULT=success")
        print("TARGET_DATE=" + str(day))
        print("ROOM=" + str(user["roomid"]))
        client.requests.headers.update({"Host": "reserve.chaoxing.com"})
        client.prepare_solver()
        deadline = datetime.now(timezone.utc) + timedelta(seconds=60)
        started = time.monotonic()
        parameters_ready = client.prewarm_parameters(user["roomid"], day, deadline=deadline)
        print("PARAMETERS_READY=" + str(parameters_ready))
        print("PARAMETER_PREPARATION_MS=" + str(round((time.monotonic() - started) * 1000)))
        if not parameters_ready:
            page = client.requests.get(client.url_tpl.format(user["roomid"], day), timeout=15)
            print("PAGE_HTTP_STATUS=" + str(page.status_code))
            print("PAGE_FINAL_HOST=" + str(urlsplit(page.url).hostname))
            print("PAGE_LOOKS_LIKE_LOGIN=" + str("登录" in page.text or "fanyalogin" in page.text))
            print("READINESS_RESULT=parameters_unavailable")
            return 1
        for attempt in range(1, 4):
            if client._expired(deadline):
                break
            started = time.monotonic()
            attempt_deadline = min(deadline, datetime.now(timezone.utc) + timedelta(seconds=CAPTCHA_LEAD_SECONDS))
            ready = client.prewarm_captcha(deadline=attempt_deadline)
            print("CAPTCHA_ATTEMPT=" + str(attempt))
            print("CAPTCHA_READY=" + str(ready))
            print("CAPTCHA_PREPARATION_MS=" + str(round((time.monotonic() - started) * 1000)))
            print("CAPTCHA_WARMUP_BUDGET_SECONDS=" + str(CAPTCHA_LEAD_SECONDS))
            if ready:
                print("READINESS_RESULT=success")
                print("RESERVATION_SUBMITTED=no")
                return 0
            time.sleep(0.5)
        print("READINESS_RESULT=captcha_preparation_failed")
        return 1
    except Exception as exc:
        print("READINESS_RESULT=error")
        print("ERROR_TYPE=" + type(exc).__name__)
        return 1
    finally:
        if client is not None:
            client.requests.close()
        for key in sorted(diagnostics):
            print("DIAGNOSTIC_" + key.upper() + "=" + diagnostics[key])
        logger.handlers, logger.level = old_handlers, old_level


if __name__ == "__main__":
    sys.exit(main())
