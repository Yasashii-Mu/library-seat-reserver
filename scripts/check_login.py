"""Single login attempt using Actions Secrets; never calls a reservation API."""

import os
import sys

import requests

from utils import AES_Encrypt


def check_login():
    username = os.environ.get("USERNAMES", "").strip()
    password = os.environ.get("PASSWORDS", "")
    if not username or not password:
        print("LOGIN_RESULT=missing_secrets")
        return 1

    session = requests.Session()
    session.headers.update({
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 10_3_1 like Mac OS X) AppleWebKit/603.1.3 (KHTML, like Gecko) Version/10.0 Mobile/14E304 Safari/602.1",
    })
    try:
        page = session.get(
            "https://passport2.chaoxing.com/mlogin?loginType=1&newversion=true&fid=",
            timeout=20,
        )
        page.raise_for_status()
        # Match the deployed script's login request. Never print URLs, payloads,
        # response bodies, cookies, or exceptions containing credential data.
        response = session.post(
            "https://passport2.chaoxing.com/fanyalogin",
            params={
                "fid": -1,
                "uname": AES_Encrypt(username),
                "password": AES_Encrypt(password),
                "refer": "http%3A%2F%2Freserve.chaoxing.com%2Ffront%2Fapps%2Fseatengine%2Fselect%3Fid%3D11229%26backLevel%3D2%26seatId%3D3727",
                "t": True,
            },
            timeout=20,
        )
        response.raise_for_status()
        result = response.json()
    except requests.RequestException as exc:
        print("LOGIN_RESULT=network_error")
        print("ERROR_TYPE=" + type(exc).__name__)
        return 1
    except ValueError:
        print("LOGIN_RESULT=non_json_response")
        return 1
    finally:
        session.close()

    if not isinstance(result, dict):
        print("LOGIN_RESULT=unexpected_response")
        return 1
    if result.get("status") is True:
        print("LOGIN_RESULT=success")
        print("CAPTCHA_REQUIRED_THIS_ATTEMPT=no")
        return 0

    message = " ".join(str(result.get(key, "")) for key in ("msg", "message", "mes", "errorMsg")).lower()
    captcha_hint = any(word in message for word in ("验证码", "captcha", "图形", "短信", "二次验证", "滑块"))
    captcha_hint = captcha_hint or any(
        result.get(key) in (True, 1, "true", "1")
        for key in ("needCaptcha", "captchaRequired", "needCode", "isNeedCode", "showCode")
    )
    if captcha_hint:
        print("LOGIN_RESULT=captcha_required")
    elif any(word in message for word in ("密码", "账号", "用户名", "不存在", "password", "credential")):
        print("LOGIN_RESULT=account_or_password_rejected")
    else:
        print("LOGIN_RESULT=rejected_unknown_reason")
    # Only a fixed diagnostic category is logged; the server message may contain
    # an account identifier and must stay private.
    return 1


if __name__ == "__main__":
    sys.exit(check_login())
