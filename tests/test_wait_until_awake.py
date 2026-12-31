"""python3 -m unittest tests.test_wait_until_awake"""
import socket
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import wait_until_awake as wa

SCRIPT = Path(wa.__file__)


class Mac:
    """A pretend Mac: `naps` maps the n-th pause (from 1) to how long it slept during it."""

    def __init__(self, naps=None, offline=()):
        self.naps, self.offline = naps or {}, set(offline)
        self.clock, self.uptime, self.pauses = 1_000_000.0, 500.0, 0

    def sleep(self, seconds):
        self.pauses += 1
        self.uptime += seconds
        self.clock += seconds + self.naps.get(self.pauses, 0)

    def reachable(self):
        return self.pauses not in self.offline

    def wait(self, **kw):
        return wa.wait_for_steady_minute(self.reachable, sleep=self.sleep, clock=lambda: self.clock,
                                         uptime=lambda: self.uptime, **kw)


class SteadyMinuteTests(unittest.TestCase):
    def test_awake_and_online_takes_one_minute(self):
        mac = Mac()
        self.assertTrue(mac.wait())
        self.assertEqual(mac.pauses * wa.STEP_S, 60)

    def test_a_nap_starts_the_minute_again(self):
        # Lid closed: awake for a few seconds every 15 minutes, all night long.
        mac = Mac(naps={n: 900 for n in range(1, 41)})
        self.assertTrue(mac.wait())
        self.assertEqual(mac.pauses, 40 + 6)

    def test_a_nap_in_the_last_ten_seconds_counts_too(self):
        mac = Mac(naps={6: 900})
        self.assertTrue(mac.wait())
        self.assertEqual(mac.pauses, 6 + 6)

    def test_no_internet_yet(self):
        # 2026-12-28 08:37: just woken up, Wi-Fi not connected yet.
        mac = Mac(offline=range(1, 5))
        self.assertTrue(mac.wait())
        self.assertEqual(mac.pauses, 4 + 6)

    def test_connection_that_comes_and_goes(self):
        mac = Mac(offline=[3, 6])
        self.assertTrue(mac.wait())
        self.assertEqual(mac.pauses, 6 + 6)

    def test_small_clock_corrections_are_not_naps(self):
        mac = Mac(naps={2: 0.8, 4: -1.5})
        self.assertTrue(mac.wait())
        self.assertEqual(mac.pauses, 6)

    def test_gives_up_after_three_hours_awake_without_internet(self):
        mac = Mac(offline=range(1, 10_000))
        self.assertFalse(mac.wait())
        self.assertEqual(mac.pauses * wa.STEP_S, 3 * 3600)

    def test_time_asleep_does_not_count_towards_giving_up(self):
        mac = Mac(naps={n: 900 for n in range(1, 101)})  # 25 hours
        self.assertTrue(mac.wait())


class ReachableTests(unittest.TestCase):
    def test_a_port_that_answers_and_one_that_does_not(self):
        with socket.create_server(('127.0.0.1', 0)) as server:
            port = server.getsockname()[1]
            self.assertTrue(wa.is_reachable('127.0.0.1', port))
        self.assertFalse(wa.is_reachable('127.0.0.1', port))

    def test_a_name_that_does_not_exist(self):
        self.assertFalse(wa.is_reachable('no-such-host.invalid'))


class MainTests(unittest.TestCase):
    def _main(self, mac):
        lines = []
        code = wa.main(['x.com'], wait=lambda reachable: mac.wait(), clock=lambda: mac.clock, out=lines.append)
        return code, lines

    def test_says_nothing_when_there_was_nothing_to_wait_for(self):
        self.assertEqual(self._main(Mac()), (0, []))

    def test_says_how_long_it_waited(self):
        code, lines = self._main(Mac(naps={n: 900 for n in range(1, 41)}))
        self.assertEqual(code, 0)
        self.assertRegex(lines[0], r'^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] The Mac was asleep or offline - waited 608 min for x\.com\.$')

    def test_giving_up_is_said_and_is_not_an_error(self):
        # The run goes ahead and reports its own failures, as it did before.
        code, lines = self._main(Mac(offline=range(1, 10_000)))
        self.assertEqual(code, 0)
        self.assertIn('[WARN] x.com could not be reached for 180 min', lines[0])

    def test_runs_as_a_script(self):
        done = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)
        self.assertIn('usage', done.stderr)


if __name__ == '__main__':
    unittest.main()
