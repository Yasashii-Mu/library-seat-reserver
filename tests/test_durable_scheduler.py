import os
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import Mock, patch

from scripts import durable_scheduler as scheduler


class DurableSchedulerTests(unittest.TestCase):
    def test_long_wait_uses_server_timer_without_running_reservation(self):
        now = datetime(2026, 12, 9, 13, 30, tzinfo=scheduler.BEIJING)
        result = scheduler.plan(date(2026, 12, 10), now)
        self.assertFalse(result["ready"])
        self.assertEqual(result["next"][:2], (date(2026, 12, 10), "timer-720m"))

    def test_ready_cycle_enqueues_following_day_before_booking(self):
        now = datetime(2026, 12, 10, 11, 40, tzinfo=scheduler.BEIJING)
        result = scheduler.plan(now.date(), now)
        self.assertTrue(result["ready"])
        self.assertEqual(result["next"][:3], (date(2026, 12, 11), "timer-1380m", False))

    def test_missed_window_only_recovers_future_date(self):
        now = datetime(2026, 12, 10, 13, 30, tzinfo=scheduler.BEIJING)
        result = scheduler.plan(now.date(), now)
        self.assertFalse(result["ready"])
        self.assertEqual(result["next"][0], date(2026, 12, 11))

    def test_old_date_recovers_to_tomorrow_without_booking_today(self):
        now = datetime(2026, 12, 10, 10, tzinfo=scheduler.BEIJING)
        result = scheduler.plan(date(2026, 12, 8), now)
        self.assertFalse(result["ready"])
        self.assertEqual(result["next"][0], date(2026, 12, 11))

    def test_probe_stops_after_two_cycles(self):
        now = datetime(2026, 12, 10, 13, tzinfo=scheduler.BEIJING)
        first = scheduler.plan(now.date(), now, True, 2)
        self.assertEqual(first["next"][2:], (True, 1))
        self.assertIsNone(scheduler.plan(now.date(), now, True, 1)["next"])
        with self.assertRaises(ValueError):
            scheduler.plan(now.date(), now, True, 3)

    def test_dispatch_uses_ephemeral_api_auth_and_only_scheduler_inputs(self):
        responses = [{"workflow_runs": []}, {}]
        with patch.dict(os.environ, {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_RUN_ID": "1"}), patch.object(scheduler, "api", side_effect=responses) as api:
            scheduler.dispatch(date(2026, 12, 10), "timer-720m", False, 1)
        payload = api.call_args.args[2]
        self.assertEqual(set(payload["inputs"]), {"service_date", "delay_environment", "probe_mode", "probe_remaining"})
        self.assertEqual(payload["inputs"]["probe_mode"], "false")

    def test_existing_active_child_prevents_duplicate_dispatch(self):
        day = date(2026, 12, 10)
        run = {"display_title": scheduler.title(day, "timer-720m", False, 1), "status": "waiting", "id": 2, "html_url": "https://example.test/run/2"}
        with patch.dict(os.environ, {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_RUN_ID": "1"}), patch.object(scheduler, "api", return_value={"workflow_runs": [run]}) as api:
            scheduler.dispatch(day, "timer-720m", False, 1)
        self.assertEqual(api.call_count, 1)

    def test_failed_next_dispatch_cannot_release_reservation_job(self):
        with patch.dict(os.environ, {"SERVICE_DATE": "2026-12-10", "PROBE_MODE": "true", "PROBE_REMAINING": "2"}), patch.object(scheduler, "dispatch", side_effect=RuntimeError("dispatch failed")), patch.object(scheduler, "output") as output:
            with self.assertRaises(RuntimeError):
                scheduler.coordinate()
        output.assert_not_called()


if __name__ == "__main__":
    unittest.main()
