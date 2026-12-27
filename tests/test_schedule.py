import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import main
from utils.reserve import reserve


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.user = json.loads((Path(main.__file__).parent / "config.json").read_text(encoding="utf-8"))["reserve"][0]

    def test_all_seven_target_weekdays_use_next_days_hours(self):
        # Trigger Sunday through Saturday, targeting Monday through Sunday.
        first_trigger = datetime(2026, 12, 6, 12, tzinfo=main.BEIJING)
        expected = ["14:00", "14:00", "14:00", "10:00", "18:00", "08:00", "08:00"]
        for offset, start in enumerate(expected):
            with self.subTest(weekday=offset):
                trigger = first_trigger + timedelta(days=offset)
                day, times = main.reservation_plan(self.user, trigger)
                self.assertEqual(day, trigger.date() + timedelta(days=1))
                self.assertEqual(times, [start, "22:00"])

    def test_date_times_apply_to_use_day_across_new_year(self):
        trigger = datetime(2026, 12, 27, 12, tzinfo=main.BEIJING)
        expected = [13, 8, 13, 13, 8, 12, 8, 13, 12, 8]
        for offset, hour in enumerate(expected):
            with self.subTest(offset=offset):
                now = trigger + timedelta(days=offset)
                day, times = main.reservation_plan(self.user, now)
                self.assertEqual(day, now.date() + timedelta(days=1))
                self.assertEqual(times, [f"{hour:02d}:00", "14:00" if offset == 9 else "22:00"])

    def test_no_weekly_fallback_or_login_after_last_use(self):
        now = datetime(2027, 1, 6, 12, tzinfo=main.BEIJING)
        with patch.object(main, "beijing_now", return_value=now), patch.object(main, "reserve") as factory:
            self.assertTrue(main.main(self.user, action=True))
            factory.assert_not_called()
        for offset in range(8):
            self.assertIsNone(main.reservation_plan(self.user, now + timedelta(days=offset))[1])

    def test_date_times_validation(self):
        self.user.update(username="test", password="test")
        for day, times in [("2027-02-30", ["08:00", "22:00"]), ("2027-01-07", ["08:00", "22:00"]),
                           ("2027-01-06", ["14:00", "08:00"])]:
            with self.subTest(day=day), self.assertRaises(ValueError):
                main.load_user([dict(self.user, date_times={day: times})], False)

    def test_day_filter_applies_to_target_day(self):
        self.user["daysofweek"] = ["Thursday"]
        self.assertIsNotNone(main.reservation_plan(self.user, datetime(2026, 12, 9, tzinfo=main.BEIJING))[1])
        self.assertIsNone(main.reservation_plan(self.user, datetime(2026, 12, 10, tzinfo=main.BEIJING))[1])

    def test_invalid_weekly_time_is_rejected_before_login(self):
        self.user["weekly_times"]["Friday"] = ["22:00", "18:00"]
        with self.assertRaises(ValueError):
            main.load_user([self.user], False)

    def test_main_uses_target_time_in_submission(self):
        now = datetime(2026, 12, 9, 12, 0, 0, tzinfo=main.BEIJING)
        client = Mock()
        client.login.return_value = (True, "")
        client.submit.return_value = True
        with patch.object(main, "beijing_now", return_value=now), patch.object(main, "reserve", return_value=client):
            self.assertTrue(main.main(self.user, action=True))
        self.assertEqual(client.submit.call_args.args[:3], (["10:00", "22:00"], "11228", ["053"]))

    def test_after_deadline_does_not_login(self):
        with patch.object(main, "beijing_now", return_value=datetime(2026, 12, 9, 12, 2, tzinfo=main.BEIJING)), patch.object(main, "reserve") as factory:
            self.assertFalse(main.main(self.user, action=True))
            factory.assert_not_called()

    def test_cloud_and_local_submit_same_next_day(self):
        client = reserve(enable_slider=False, reserve_next_day=True)
        client._get_submit_enc = Mock(return_value="test-enc")
        client.requests = Mock()
        client.requests.post.return_value.json.return_value = {"success": True}
        for action in (False, True):
            self.assertTrue(client.submit(["10:00", "22:00"], "11228", ["053"], action))
        calls = client.requests.post.call_args_list
        self.assertEqual(calls[0].kwargs["data"]["day"], calls[1].kwargs["data"]["day"])
        self.assertEqual(calls[0].kwargs["data"]["day"], str(main.beijing_now().date() + timedelta(days=1)))
        self.assertEqual(calls[0].kwargs["data"]["seatNum"], "053")


if __name__ == "__main__":
    unittest.main()
