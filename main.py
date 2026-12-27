import argparse
import json
import logging
import os
import time
from datetime import date, datetime, timedelta, timezone

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
from utils import reserve, get_user_credentials

SLEEPTIME = 0.15
STARTTIME = "12:00:00"
ENDTIME = "12:01:00"
ENABLE_SLIDER = True
MAX_ATTEMPT = 100
RESERVE_NEXT_DAY = True
LOGIN_LEAD_SECONDS = 45
PARAMETER_LEAD_SECONDS = 25
CAPTCHA_LEAD_SECONDS = 15
BEIJING = timezone(timedelta(hours=8))
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def beijing_now():
    return datetime.now(BEIJING)


def wait_until(target):
    """Wait without busy spinning; use shorter sleeps near the opening time."""
    while True:
        remaining = (target - beijing_now()).total_seconds()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 0.5 if remaining > 2 else 0.01))


def get_current_time(action):
    return beijing_now().strftime("%H:%M:%S")


def get_current_weekday(action):
    return WEEKDAYS[beijing_now().weekday()]


def validate_times(times):
    if not isinstance(times, list) or len(times) != 2:
        raise ValueError("预约时段必须为 [开始时间, 结束时间]")
    try:
        start, end = (datetime.strptime(value, "%H:%M").time() for value in times)
    except (TypeError, ValueError):
        raise ValueError("预约时间必须使用 HH:MM 格式") from None
    if start >= end:
        raise ValueError("预约结束时间必须晚于开始时间")


def reservation_plan(user, now=None):
    now = now or beijing_now()
    day = now.date() + timedelta(days=int(RESERVE_NEXT_DAY))
    if "last_use_date" in user and day > date.fromisoformat(user["last_use_date"]):
        return day, None
    if day.isoformat() in user.get("date_times", {}):
        return day, user["date_times"][day.isoformat()]
    weekday = WEEKDAYS[day.weekday()]
    if weekday not in user["daysofweek"]:
        return day, None
    times = user.get("weekly_times", {}).get(weekday, user["time"])
    return day, times


def load_user(users, action):
    if len(users) != 1:
        raise ValueError("此脚本仅支持一个 reserve 用户配置")

    user = users[0].copy()
    required_fields = {"username", "password", "time", "roomid", "seatid", "daysofweek"}
    missing = required_fields - user.keys()
    if missing:
        raise ValueError(f"缺少配置项: {', '.join(sorted(missing))}")
    if len(user["time"]) != 2 or not user["seatid"] or not user["daysofweek"]:
        raise ValueError("time、seatid 或 daysofweek 配置无效")
    if any(day not in WEEKDAYS for day in user["daysofweek"]):
        raise ValueError("daysofweek 包含无效星期名称")
    validate_times(user["time"])
    weekly_times = user.get("weekly_times", {})
    if not isinstance(weekly_times, dict) or any(day not in WEEKDAYS for day in weekly_times):
        raise ValueError("weekly_times 必须为有效星期名称到时段的映射")
    for times in weekly_times.values():
        validate_times(times)
    last_day = date.fromisoformat(user["last_use_date"]) if "last_use_date" in user else None
    date_times = user.get("date_times", {})
    if not isinstance(date_times, dict):
        raise ValueError("date_times 必须为使用日期到时段的映射")
    for key, times in date_times.items():
        day = date.fromisoformat(key)
        if day.isoformat() != key or (last_day and day > last_day):
            raise ValueError("date_times 必须使用 YYYY-MM-DD，且不得晚于最后用座日")
        validate_times(times)

    if not action:
        if not user["username"].strip() or not user["password"]:
            raise ValueError("请填写账号密码，或使用 --action 从 GitHub Secrets 读取")
        return user

    usernames, passwords = get_user_credentials(action)
    username = usernames.strip()
    password = passwords
    if not username or not password:
        raise ValueError("USERNAMES 和 PASSWORDS 必须各提供一组非空凭据")
    user.update(username=username, password=password)
    return user


def main(user, action=False):
    logging.info("start %s action=%s", get_current_time(action), action)
    now = beijing_now()
    day, times = reservation_plan(user, now)
    if times is None:
        logging.info("目标使用日期 %s 不在预约日期，跳过", day)
        return True
    logging.info("预约使用日期 %s，时段 %s-%s，房间 %s，座位 %s", day, *times, user["roomid"], user["seatid"])
    start = datetime.combine(now.date(), datetime.strptime(STARTTIME, "%H:%M:%S").time(), BEIJING)
    deadline = datetime.combine(now.date(), datetime.strptime(ENDTIME, "%H:%M:%S").time(), BEIJING)
    if now >= deadline:
        logging.error("已超过今天的预约截止时间 %s", ENDTIME)
        return False

    s = reserve(SLEEPTIME, MAX_ATTEMPT, ENABLE_SLIDER, RESERVE_NEXT_DAY)
    wait_until(start - timedelta(seconds=LOGIN_LEAD_SECONDS))
    if not s.get_login_status() or not s.login(user["username"], user["password"])[0]:
        logging.error("登录失败，跳过本次预约")
        return False
    s.requests.headers.update({"Host": "reserve.chaoxing.com"})
    if ENABLE_SLIDER:
        s.prepare_solver()

    wait_until(start - timedelta(seconds=PARAMETER_LEAD_SECONDS))
    if beijing_now() < start:
        s.prewarm_parameters(user["roomid"], day, deadline=start)
    wait_until(start - timedelta(seconds=CAPTCHA_LEAD_SECONDS))
    for _ in range(3):
        if not ENABLE_SLIDER or beijing_now() >= start:
            break
        if s.prewarm_captcha(deadline=start):
            break
        remaining = (start - beijing_now()).total_seconds()
        if remaining > 0:
            time.sleep(min(SLEEPTIME, remaining))

    logging.info("等待北京时间 %s 提交预约", STARTTIME)
    wait_until(start)

    while beijing_now() < deadline:
        if s.submit(times, user["roomid"], user["seatid"], action,
                    deadline=deadline, target_day=day, not_before=start):
            logging.info("预约成功")
            return True
        time.sleep(SLEEPTIME)

    logging.info("本次预约结束，未成功")
    return False

if __name__ == "__main__":
    config_path = os.path.join(os.path.dirname(__file__), "config.json")
    parser = argparse.ArgumentParser()
    parser.add_argument("-u", "--user", default=config_path)
    parser.add_argument("-m", "--method", default="reserve", choices=["reserve", "debug", "room"])
    parser.add_argument("-a", "--action", action="store_true")
    parser.add_argument("--check", action="store_true", help="只检查配置和凭据是否齐全，不登录或提交预约")
    args = parser.parse_args()
    with open(args.user, encoding="utf-8-sig") as f:
        usersdata = json.load(f).get("reserve", [])
    try:
        userdata = load_user(usersdata, args.action)
    except (ValueError, TypeError) as exc:
        parser.error(str(exc))
    if args.check:
        logging.info("配置检查通过（未登录、未提交预约）")
        day, times = reservation_plan(userdata)
        logging.info("下次目标使用日期 %s，时段 %s", day, times)
    else:
        raise SystemExit(0 if main(userdata, args.action) else 1)
