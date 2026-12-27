"""Advance date-based reservation jobs using preconfigured environment timers."""

import argparse
import json
import os
import socket
import time
from datetime import date, datetime, time as wall_time, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BEIJING = timezone(timedelta(hours=8))
TIMERS = (1, 5, 15, 30, 60, 120, 360, 720, 1380)
ACTIVE = {"queued", "waiting", "pending", "requested", "in_progress"}
WORKFLOW = "durable-reserve.yml"


def timer_for(day, now):
    target = datetime.combine(day, wall_time(11, 45), BEIJING)
    minutes = int((target - now).total_seconds() // 60) - 10
    eligible = [value for value in TIMERS if value <= minutes]
    return "timer-" + str(max(eligible)) + "m" if eligible else None


def last_service_date():
    config = Path(__file__).resolve().parents[1] / "config.json"
    user, = json.loads(config.read_text(encoding="utf-8-sig"))["reserve"]
    if "last_use_date" in user:
        return date.fromisoformat(user["last_use_date"]) - timedelta(days=1)
    return None


def plan(day, now, probe=False, remaining=1, last_service=None):
    if probe:
        if remaining not in (1, 2):
            raise ValueError("Probe must have one or two bounded cycles")
        return {"ready": True, "next": (day, "timer-1m", True, remaining - 1) if remaining > 1 else None, "state": "probe"}
    finished = {"ready": False, "next": None, "state": "finished"}
    if last_service and day > last_service:
        return finished
    if day < now.date() or (day == now.date() and now.time() >= wall_time(12, 1)):
        following = now.date() + timedelta(days=1)
        if last_service and following > last_service:
            return finished
        return {"ready": False, "next": (following, timer_for(following, now) or "timer-1m", False, 1), "state": "missed_window"}
    delay = timer_for(day, now)
    if delay:
        return {"ready": False, "next": (day, delay, False, 1), "state": "deferred"}
    if day == last_service:
        return {"ready": True, "next": None, "state": "final"}
    following = day + timedelta(days=1)
    return {"ready": True, "next": (following, timer_for(following, now) or "timer-1m", False, 1), "state": "ready"}


def title(day, environment, probe, remaining):
    mode = "probe-" + str(remaining) if probe else "live"
    return f"Seat timer | {day} | {environment} | {mode}"


def api(method, path, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request("https://api.github.com/" + path, data=data, method=method, headers={
        "Authorization": "Bearer " + os.environ["GH_TOKEN"],
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "library-seat-scheduler",
    })
    try:
        with urlopen(request, timeout=20) as response:
            body = response.read()
            return json.loads(body) if body else {}
    except HTTPError as exc:
        raise RuntimeError("GitHub API HTTP " + str(exc.code)) from None


def active_child(day, environment, probe, remaining):
    repository = os.environ["GITHUB_REPOSITORY"]
    expected = title(day, environment, probe, remaining)
    runs = api("GET", f"repos/{repository}/actions/workflows/{WORKFLOW}/runs?event=workflow_dispatch&per_page=100")
    return next((run for run in runs["workflow_runs"]
                 if run["display_title"] == expected and run["status"] in ACTIVE
                 and str(run["id"]) != os.environ.get("GITHUB_RUN_ID")), None)


def dispatch(day, environment, probe=False, remaining=1):
    if environment not in {f"timer-{value}m" for value in TIMERS}:
        raise ValueError("Unconfigured timer")
    child = active_child(day, environment, probe, remaining)
    if child:
        print("NEXT_ALREADY_QUEUED=" + child["html_url"])
        return
    payload = {"ref": "main", "inputs": {
        "service_date": str(day), "delay_environment": environment,
        "probe_mode": str(probe).lower(), "probe_remaining": str(remaining),
    }}
    repository = os.environ["GITHUB_REPOSITORY"]
    try:
        api("POST", f"repos/{repository}/actions/workflows/{WORKFLOW}/dispatches", payload)
    except (URLError, TimeoutError, socket.timeout):
        # A dispatch timeout is ambiguous; look for the child rather than posting
        # the same dispatch repeatedly and creating duplicate reservation runs.
        for _ in range(3):
            time.sleep(5)
            if active_child(day, environment, probe, remaining):
                return
        raise RuntimeError("Dispatch outcome could not be verified") from None
    print("NEXT_TIMER_ENQUEUED=yes")
    print("NEXT_SERVICE_DATE=" + str(day))
    print("NEXT_DELAY_ENVIRONMENT=" + environment)


def output(name, value):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        stream.write(name + "=" + str(value).lower() + "\n")


def coordinate():
    now = datetime.now(BEIJING)
    day = date.fromisoformat(os.environ["SERVICE_DATE"])
    if day > now.date() + timedelta(days=30):
        raise ValueError("Service date is too far in the future")
    probe = os.environ.get("PROBE_MODE", "true").lower() == "true"
    result = plan(day, now, probe, int(os.environ.get("PROBE_REMAINING", "1")), last_service_date())
    print("TIMER_RELEASED_AT=" + now.isoformat(timespec="seconds"))
    print("TIMER_ACTOR=" + os.environ.get("GITHUB_ACTOR", "unknown"))
    print("CYCLE_STATE=" + result["state"])
    if result["next"]:
        dispatch(*result["next"])
    # The next timer is enqueued before any login, dependency installation, or
    # reservation work, so a booking failure cannot interrupt future scheduling.
    output("ready", result["ready"])


def check_completed():
    repository = os.environ["GITHUB_REPOSITORY"]
    day = date.fromisoformat(os.environ["SERVICE_DATE"])
    prefix = f"Seat timer | {day} | "
    runs = api("GET", f"repos/{repository}/actions/workflows/{WORKFLOW}/runs?event=workflow_dispatch&per_page=100")
    for run in runs["workflow_runs"]:
        if (run["display_title"].startswith(prefix) and run["display_title"].endswith(" | live")
                and run["status"] == "completed" and str(run["id"]) != os.environ.get("GITHUB_RUN_ID")):
            jobs = api("GET", f"repos/{repository}/actions/runs/{run['id']}/jobs?per_page=100")
            if any(job["name"] == "reserve" and job["conclusion"] == "success" for job in jobs["jobs"]):
                output("completed", True)
                print("SERVICE_DATE_ALREADY_COMPLETED=yes")
                return
    output("completed", False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("coordinate", "check-completed"))
    args = parser.parse_args()
    try:
        coordinate() if args.mode == "coordinate" else check_completed()
    except Exception as exc:
        print("SCHEDULER_ERROR_TYPE=" + type(exc).__name__)
        raise SystemExit(1) from None
