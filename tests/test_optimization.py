import importlib
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import main
import requests
from utils.reserve import reserve

reserve_module = importlib.import_module("utils.reserve")


class OpeningTests(unittest.TestCase):
    def test_prepares_before_opening_and_first_submission_has_no_setup_delay(self):
        start = datetime(2026, 12, 9, 12, tzinfo=main.BEIJING)
        clock = [start - timedelta(minutes=10)]
        events = []
        user = json.loads((Path(main.__file__).parent / "config.json").read_text(encoding="utf-8"))["reserve"][0]
        client = Mock()

        def record(name, delay=0, result=True):
            def call(*args, **kwargs):
                events.append((name, clock[0]))
                clock[0] += timedelta(seconds=delay)
                return result
            return call

        def sleep(seconds):
            clock[0] += timedelta(seconds=seconds)

        client.get_login_status.side_effect = record("login_page", 0.1)
        client.login.side_effect = record("login", 0.1, (True, ""))
        client.prepare_solver.side_effect = record("import_solver", 0.1)
        client.prewarm_parameters.side_effect = record("parameters", 0.5)
        client.prewarm_captcha.side_effect = record("captcha", 1.0)
        client.submit.side_effect = record("submit")
        with patch.object(main, "beijing_now", side_effect=lambda: clock[0]), patch.object(main.time, "sleep", side_effect=sleep), patch.object(main, "reserve", return_value=client):
            self.assertTrue(main.main(user, action=True))

        recorded = dict(events)
        self.assertEqual(recorded["login_page"], start - timedelta(seconds=45))
        self.assertEqual(recorded["parameters"], start - timedelta(seconds=25))
        self.assertEqual(recorded["captcha"], start - timedelta(seconds=15))
        self.assertEqual(recorded["submit"], start)
        self.assertEqual(client.submit.call_args.kwargs["not_before"], start)
        self.assertEqual(str(client.submit.call_args.kwargs["target_day"]), "2026-12-10")

    def test_failed_preparation_falls_back_to_submission_after_opening(self):
        start = datetime(2026, 12, 9, 12, tzinfo=main.BEIJING)
        clock = [start - timedelta(seconds=20)]
        client = Mock()
        client.login.return_value = (True, "")
        client.prewarm_parameters.return_value = False
        client.prewarm_captcha.return_value = False
        client.submit.return_value = True
        user = json.loads((Path(main.__file__).parent / "config.json").read_text(encoding="utf-8"))["reserve"][0]
        def sleep(seconds):
            clock[0] += timedelta(seconds=seconds)
        with patch.object(main, "beijing_now", side_effect=lambda: clock[0]), patch.object(main.time, "sleep", side_effect=sleep), patch.object(main, "reserve", return_value=client):
            self.assertTrue(main.main(user, True))
        self.assertEqual(clock[0], start)
        client.submit.assert_called_once()


class PreparedRequestTests(unittest.TestCase):
    def setUp(self):
        self.client = reserve(sleep_time=0, max_attempt=2, enable_slider=True)
        self.client.requests = Mock()
        self.client._get_submit_enc = Mock(return_value="prepared-signature")
        self.client._solve_captcha = Mock(return_value="prepared-captcha")
        self.client.requests.post.return_value.json.return_value = {"success": True}
        self.day = "2026-12-10"

    def prepare(self):
        self.client.prewarm_parameters("11228", self.day)
        self.client.prewarm_captcha()

    def submit(self, **kwargs):
        return self.client.submit(["10:00", "22:00"], "11228", ["053"], True, target_day=self.day, **kwargs)

    def test_warm_first_submission_does_not_fetch_parameters_or_captcha(self):
        self.prepare()
        self.client._get_submit_enc.reset_mock()
        self.client._solve_captcha.reset_mock()
        self.assertTrue(self.submit())
        self.client._get_submit_enc.assert_not_called()
        self.client._solve_captcha.assert_not_called()
        self.client.requests.post.assert_called_once()
        payload = self.client.requests.post.call_args.kwargs["data"]
        self.assertEqual(payload["captcha"], "prepared-captcha")
        self.assertEqual(payload["day"], self.day)
        self.assertEqual(payload["seatNum"], "053")

    def test_expired_captcha_is_refreshed_without_fetching_fresh_parameters(self):
        with patch.object(reserve_module.time, "monotonic", return_value=100):
            self.prepare()
        self.client._get_submit_enc.reset_mock()
        self.client._solve_captcha.return_value = "fresh-captcha"
        with patch.object(reserve_module.time, "monotonic", return_value=121):
            self.assertTrue(self.submit())
        self.client._get_submit_enc.assert_not_called()
        self.assertEqual(self.client.requests.post.call_args.kwargs["data"]["captcha"], "fresh-captcha")

    def test_rejected_captcha_and_parameters_are_replaced_on_retry(self):
        self.prepare()
        self.client._get_submit_enc.return_value = "replacement-signature"
        self.client._solve_captcha.return_value = "replacement-captcha"
        self.client.requests.post.return_value.json.side_effect = [
            {"success": False, "msg": "303 验证失败"}, {"success": True},
        ]
        self.assertTrue(self.submit())
        self.assertEqual(self.client._get_submit_enc.call_count, 2)
        self.assertEqual(self.client._solve_captcha.call_count, 2)
        self.assertEqual(self.client.requests.post.call_args.kwargs["data"]["captcha"], "replacement-captcha")

    def test_before_opening_cannot_send_any_request(self):
        future = datetime.now(main.BEIJING) + timedelta(seconds=30)
        self.assertFalse(self.submit(not_before=future))
        self.client._solve_captcha.assert_not_called()
        self.client._get_submit_enc.assert_not_called()
        self.client.requests.post.assert_not_called()

    def test_after_deadline_cannot_send_any_request(self):
        past = datetime.now(main.BEIJING) - timedelta(seconds=1)
        self.assertFalse(self.submit(deadline=past))
        self.client._solve_captcha.assert_not_called()
        self.client._get_submit_enc.assert_not_called()
        self.client.requests.post.assert_not_called()

    def test_network_timeout_is_limited_to_remaining_window(self):
        deadline = datetime.now(main.BEIJING) + timedelta(seconds=2)
        self.assertLessEqual(self.client._timeout(deadline), 2)
        with self.assertRaises(requests.Timeout):
            self.client._timeout(datetime.now(main.BEIJING) - timedelta(seconds=1))

    def test_old_parameters_are_refetched(self):
        with patch.object(reserve_module.time, "monotonic", return_value=100):
            self.prepare()
        with patch.object(reserve_module.time, "monotonic", return_value=146):
            self.assertTrue(self.submit())
        self.assertEqual(self.client._get_submit_enc.call_count, 2)

    def test_deadline_reached_during_preparation_prevents_submission(self):
        real_datetime = datetime
        clock = [datetime.now(main.BEIJING)]
        deadline = clock[0] + timedelta(seconds=1)
        class ClockDateTime(real_datetime):
            @classmethod
            def now(cls, tz=None):
                return clock[0].astimezone(tz)
        def slow_captcha(**kwargs):
            clock[0] += timedelta(seconds=2)
            return "captcha-arrived-too-late"
        self.client._solve_captcha.side_effect = slow_captcha
        with patch.object(reserve_module.datetime, "datetime", ClockDateTime):
            self.assertFalse(self.submit(deadline=deadline))
        self.client.requests.post.assert_not_called()

    def test_parameters_expiring_during_captcha_preparation_are_refreshed(self):
        clock = [100]
        def slow_captcha(**kwargs):
            clock[0] += 46
            return "fresh-captcha"
        self.client._solve_captcha.side_effect = slow_captcha
        with patch.object(reserve_module.time, "monotonic", side_effect=lambda: clock[0]):
            self.assertTrue(self.submit())
        self.assertEqual(self.client._get_submit_enc.call_count, 2)
        self.client.requests.post.assert_called_once()


if __name__ == "__main__":
    unittest.main()
