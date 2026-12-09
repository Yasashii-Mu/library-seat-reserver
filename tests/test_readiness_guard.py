import unittest
from unittest.mock import Mock

from scripts.readiness_check import install_read_only_guard


class ReadOnlyGuardTests(unittest.TestCase):
    def test_blocks_reservation_post_before_network(self):
        session = Mock()
        original = session.request
        install_read_only_guard(session, {})
        with self.assertRaises(RuntimeError):
            session.request("POST", "https://reserve.chaoxing.com/data/apps/seatengine/submit")
        original.assert_not_called()

    def test_only_login_post_is_allowed_and_tls_verification_is_enforced(self):
        session = Mock()
        original = session.request
        install_read_only_guard(session, {})
        session.request("POST", "https://passport2.chaoxing.com/fanyalogin", verify=False)
        self.assertTrue(original.call_args.kwargs["verify"])
        with self.assertRaises(RuntimeError):
            session.request("POST", "https://other.example/fanyalogin")


if __name__ == "__main__":
    unittest.main()
