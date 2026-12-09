from utils import AES_Encrypt, generate_captcha_key, verify_param_seatengine
import datetime
import json
import logging
import random
import re
import time

import requests


class reserve:
    def __init__(self, sleep_time=0.2, max_attempt=10, enable_slider=True,
                 reserve_next_day=False, request_timeout=10):
        self.login_page = "https://passport2.chaoxing.com/mlogin?loginType=1&newversion=true&fid="
        self.url_tpl = "https://reserve.chaoxing.com/front/third/apps/seatengine/select?id={}&day={}&backLevel=2&seatId=3727&wfwEngineEnc="
        self.submit_url = "https://reserve.chaoxing.com/data/apps/seatengine/submit"
        self.login_url = "https://passport2.chaoxing.com/fanyalogin"
        self.requests = requests.session()
        self.captcha_headers = {"Referer": "https://reserve.chaoxing.com/", "Host": "captcha.chaoxing.com"}
        self.submit_headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Host": "reserve.chaoxing.com",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        }
        self.login_headers = {
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Host": "passport2.chaoxing.com",
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 10_3_1 like Mac OS X) AppleWebKit/603.1.3 (KHTML, like Gecko) Version/10.0 Mobile/14E304 Safari/602.1",
        }
        self.sleep_time = sleep_time
        self.max_attempt = max_attempt
        self.enable_slider = enable_slider
        self.reserve_next_day = reserve_next_day
        self.request_timeout = request_timeout
        self.captcha_cache_seconds = 20
        self.parameter_cache_seconds = 45
        self._captcha_cache = None
        self._parameter_cache = {}
        self._first_submit_logged = False
        self._last_rejection_reason = None

    @staticmethod
    def _expired(deadline):
        return deadline is not None and datetime.datetime.now(datetime.timezone.utc) >= deadline

    def _timeout(self, deadline=None):
        if deadline is None:
            return self.request_timeout
        remaining = (deadline - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
        if remaining <= 0:
            raise requests.Timeout("Request deadline reached")
        return min(self.request_timeout, remaining)

    @staticmethod
    def _fresh(cache, max_age):
        return cache is not None and 0 <= time.monotonic() - cache[1] < max_age

    @staticmethod
    def prepare_solver():
        # Load native libraries before the critical submission window.
        import numpy  # noqa: F401
        import cv2  # noqa: F401

    def prewarm_parameters(self, roomid, day, deadline=None):
        token = self._get_submit_enc(roomid, str(day), deadline=deadline)
        key = (str(roomid), str(day))
        if token:
            self._parameter_cache[key] = (token, time.monotonic())
        else:
            self._parameter_cache.pop(key, None)
        logging.info("预约参数预热%s", "成功" if token else "未完成，将在提交时重试")
        return bool(token)

    def prewarm_captcha(self, deadline=None):
        token = self._solve_captcha(deadline=deadline)
        self._captcha_cache = (token, time.monotonic()) if token else None
        logging.info("验证码预热%s", "成功" if token else "未完成，将在提交时重试")
        return bool(token)

    def _get_submit_enc(self, roomid, day, deadline=None):
        try:
            resp = self.requests.get(
                url=self.url_tpl.format(roomid, day), timeout=self._timeout(deadline)
            )
            resp.raise_for_status()
            content = resp.content.decode("utf-8")
        except (requests.RequestException, UnicodeDecodeError) as exc:
            logging.warning("获取预约参数失败: %s", type(exc).__name__)
            return ""
        m = re.findall(r'id="submit_enc"\s+value="([^"]*)"', content)
        return m[0] if m else ""

    def get_login_status(self):
        self.requests.headers = self.login_headers
        try:
            resp = self.requests.get(
                url=self.login_page, timeout=self.request_timeout
            )
            resp.raise_for_status()
            return True
        except requests.RequestException as exc:
            logging.warning("打开登录页失败: %s", type(exc).__name__)
            return False

    def login(self, username, password):
        uname = AES_Encrypt(username)
        pwd = AES_Encrypt(password)
        parm = {"fid": -1, "uname": uname, "password": pwd,
                "refer": "http%3A%2F%2Freserve.chaoxing.com%2Ffront%2Fapps%2Fseatengine%2Fselect%3Fid%3D11229%26backLevel%3D2%26seatId%3D3727", "t": True}
        try:
            resp = self.requests.post(
                url=self.login_url, params=parm, timeout=self.request_timeout
            )
            resp.raise_for_status()
            obj = resp.json()
        except (requests.RequestException, ValueError) as exc:
            logging.warning("登录请求失败: %s", type(exc).__name__)
            return (False, "")
        if obj.get("status"):
            logging.info("Login OK")
            return (True, "")
        logging.info(f"Login FAILED")
        return (False, "")

    def _solve_captcha(self, deadline=None):
        try:
            captcha_token, bg, tp = self._get_slide_captcha_data(deadline=deadline)
            x = self.x_distance(bg, tp, deadline=deadline) + random.randint(-2, 2)
            cb = f"jQuery{random.randint(100000000, 999999999)}_{int(time.time() * 1000)}"
            resp = self.requests.get("https://captcha.chaoxing.com/captcha/check/verification/result",
                params={"callback": cb, "captchaId": "42sxgHoTPTKbt0uZxPJ7ssOvtXr3ZgZ1", "type": "slide",
                        "token": captcha_token, "textClickArr": json.dumps([{"x": x}]), "coordinate": json.dumps([]),
                        "runEnv": "10", "version": "1.1.18", "_": int(time.time() * 1000)},
                headers=self.captcha_headers, timeout=self._timeout(deadline))
            resp.raise_for_status()
            return json.loads(json.loads(resp.text.replace(cb + "(", "").replace(")", ""))["extraData"])["validate"]
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as exc:
            logging.warning("滑块验证码识别失败: %s", type(exc).__name__)
            return ""

    def _get_slide_captcha_data(self, deadline=None):
        ts = int(time.time() * 1000)
        capture_key, token = generate_captcha_key(ts)
        cb = f"jQuery{random.randint(100000000, 999999999)}_{ts}"
        resp = self.requests.get("https://captcha.chaoxing.com/captcha/get/verification/image",
            params={"callback": cb, "captchaId": "42sxgHoTPTKbt0uZxPJ7ssOvtXr3ZgZ1", "type": "slide",
                    "version": "1.1.18", "captchaKey": capture_key, "token": token,
                    "referer": "https://reserve.chaoxing.com/front/apps/seatengine/select?id=11229&backLevel=2&seatId=3727",
                    "_": ts, "d": "a", "b": "a"}, headers=self.captcha_headers,
            timeout=self._timeout(deadline))
        resp.raise_for_status()
        data = json.loads(resp.text.replace(cb + "(", "").replace(")", ""))
        return data["token"], data["imageVerificationVo"]["shadeImage"], data["imageVerificationVo"]["cutoutImage"]

    def x_distance(self, bg, tp, deadline=None):
        import numpy as np, cv2
        def cut(s):
            a = np.frombuffer(s, np.uint8); img = cv2.imdecode(a, cv2.IMREAD_UNCHANGED)
            m = img[:,:,3]; m[m!=0]=255; x,y,w,h = cv2.boundingRect(m)
            return img[y:y+h,x:x+w,:3]
        ch = {"Referer":"https://reserve.chaoxing.com/","Host":"captcha-b.chaoxing.com"}
        bg_resp = self.requests.get(bg, headers=ch, timeout=self._timeout(deadline))
        tp_resp = self.requests.get(tp, headers=ch, timeout=self._timeout(deadline))
        bg_resp.raise_for_status()
        tp_resp.raise_for_status()
        bg2 = cv2.imdecode(np.frombuffer(bg_resp.content, np.uint8), cv2.IMREAD_COLOR)
        tp2 = cut(tp_resp.content)
        if bg2 is None or tp2 is None:
            raise ValueError("验证码图片无效")
        return cv2.minMaxLoc(cv2.matchTemplate(cv2.cvtColor(cv2.Canny(bg2,100,200),cv2.COLOR_GRAY2RGB),
                                                cv2.cvtColor(cv2.Canny(tp2,100,200),cv2.COLOR_GRAY2RGB),
                                                cv2.TM_CCOEFF_NORMED))[3][0]

    def submit(self, times, roomid, seatid, action, captcha_hint="", deadline=None,
               target_day=None, not_before=None):
        delta = 1 if self.reserve_next_day else 0
        beijing = datetime.timezone(datetime.timedelta(hours=8))
        day = target_day or (datetime.datetime.now(beijing).date() + datetime.timedelta(days=delta))
        day_str = str(day)
        key = (str(roomid), day_str)
        if captcha_hint and self._captcha_cache is None:
            self._captcha_cache = (captcha_hint, time.monotonic())
        if not_before is not None and datetime.datetime.now(beijing) < not_before:
            return False
        base_headers = {"Referer": self.url_tpl.format(roomid, day_str), **self.submit_headers}

        for seat in seatid:
            for _ in range(self.max_attempt):
                if self._expired(deadline):
                    return False
                if not self._fresh(self._parameter_cache.get(key), self.parameter_cache_seconds):
                    if not self.prewarm_parameters(roomid, day_str, deadline=deadline):
                        self._retry_sleep(deadline)
                        continue
                if self.enable_slider and not self._fresh(self._captcha_cache, self.captcha_cache_seconds):
                    if not self.prewarm_captcha(deadline=deadline):
                        self._retry_sleep(deadline)
                        continue
                if not self._fresh(self._parameter_cache.get(key), self.parameter_cache_seconds):
                    continue
                captcha = self._captcha_cache[0] if self.enable_slider else ""
                submit_enc = self._parameter_cache[key][0]

                par = {"roomId": roomid, "startTime": times[0], "endTime": times[1],
                       "day": day_str, "seatNum": seat, "captcha": captcha,
                       "wyToken": "", "wfwEngineEnc": ""}
                par["enc"] = verify_param_seatengine(par, submit_enc)
                if self._expired(deadline):
                    return False
                if not_before is not None and datetime.datetime.now(beijing) < not_before:
                    return False
                try:
                    timeout = self._timeout(deadline)
                    if not self._first_submit_logged:
                        submitted_at = datetime.datetime.now(beijing)
                        delay = (submitted_at - not_before).total_seconds() * 1000 if not_before else 0
                        logging.info("首次提交时间 %s，距开放 %.0f 毫秒", submitted_at.isoformat(timespec="milliseconds"), delay)
                        self._first_submit_logged = True
                    sent_at = time.monotonic()
                    response = self.requests.post(
                        self.submit_url, data=par, headers=base_headers,
                        timeout=timeout
                    )
                    response.raise_for_status()
                    result = response.json()
                    if not isinstance(result, dict):
                        raise ValueError("预约响应格式无效")
                except (requests.RequestException, ValueError) as exc:
                    # A timed-out request may already have consumed its captcha.
                    self._captcha_cache = None
                    logging.warning("提交预约请求失败: %s", type(exc).__name__)
                    self._retry_sleep(deadline)
                    continue

                if result.get("success", False):
                    logging.info("预约成功，响应耗时 %.0f 毫秒", (time.monotonic() - sent_at) * 1000)
                    return True
                msg = str(result.get("msg") or "")
                reason = self.rejection_reason(msg)
                if reason != self._last_rejection_reason:
                    logging.info("预约未成功，原因分类: %s", reason)
                    self._last_rejection_reason = reason
                if "303" in msg:
                    self._captcha_cache = None
                    self._parameter_cache.pop(key, None)
                elif "验证" in msg:
                    self._captcha_cache = None
                elif any(word in msg for word in ("签名", "参数", "enc失效", "enc无效")):
                    self._parameter_cache.pop(key, None)
                self._retry_sleep(deadline)
        return False

    @staticmethod
    def rejection_reason(message):
        if any(word in message for word in ("303", "验证", "captcha")):
            return "captcha_rejected"
        if any(word in message for word in ("签名", "参数", "enc失效", "enc无效")):
            return "parameters_rejected"
        if any(word in message for word in ("未到", "未开放", "开放时间")):
            return "not_open_yet"
        if any(word in message for word in ("已预约", "重复预约", "已有预约")):
            return "existing_reservation"
        if any(word in message for word in ("占用", "被预约", "不可用", "冲突")):
            return "seat_unavailable"
        if any(word in message for word in ("权限", "无权", "登录")):
            return "permission_or_login_required"
        return "unclassified_server_rejection"

    def _retry_sleep(self, deadline):
        remaining = (deadline - datetime.datetime.now(datetime.timezone.utc)).total_seconds() if deadline else self.sleep_time
        if remaining > 0:
            time.sleep(min(self.sleep_time, remaining))
