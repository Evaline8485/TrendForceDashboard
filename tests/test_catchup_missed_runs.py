"""Tests for catchup_missed_runs.py (run: python3 -m unittest tests.test_catchup_missed_runs)."""
import dataclasses
import datetime as dt
import plistlib
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import catchup_missed_runs as cm  # noqa: E402

T = dt.datetime


class LastSlotTests(unittest.TestCase):
    def test_daily_slot_today_after_its_time(self):
        self.assertEqual(cm.last_slot([{'Hour': 7, 'Minute': 0}], T(2026, 12, 3, 9, 3)), T(2026, 12, 3, 7, 0))

    def test_daily_slot_is_yesterday_before_its_time(self):
        self.assertEqual(cm.last_slot([{'Hour': 7, 'Minute': 0}], T(2026, 12, 3, 6, 59)), T(2026, 12, 2, 7, 0))

    def test_picks_latest_of_several_slots(self):
        slots = [{'Hour': 0, 'Minute': 0}, {'Hour': 8, 'Minute': 0}, {'Hour': 16, 'Minute': 0}]
        self.assertEqual(cm.last_slot(slots, T(2026, 12, 3, 9, 3)), T(2026, 12, 3, 8, 0))
        self.assertEqual(cm.last_slot(slots, T(2026, 12, 3, 7, 59)), T(2026, 12, 3, 0, 0))
        self.assertEqual(cm.last_slot(slots, T(2026, 12, 3, 23, 0)), T(2026, 12, 3, 16, 0))

    def test_slot_exactly_now_counts(self):
        self.assertEqual(cm.last_slot([{'Hour': 7, 'Minute': 0}], T(2026, 12, 3, 7, 0)), T(2026, 12, 3, 7, 0))

    def test_hourly_entry_without_hour(self):
        self.assertEqual(cm.last_slot([{'Minute': 30}], T(2026, 12, 3, 9, 10)), T(2026, 12, 3, 8, 30))

    def test_single_dict_is_accepted(self):
        self.assertEqual(cm.last_slot({'Hour': 7, 'Minute': 0}, T(2026, 12, 3, 9, 0)), T(2026, 12, 3, 7, 0))

    def test_unsupported_keys_are_refused(self):
        for entry in ({'Weekday': 1, 'Hour': 7, 'Minute': 0}, {'Hour': 7}, {'Day': 1, 'Minute': 0}):
            with self.assertRaises(ValueError):
                cm.last_slot([entry], T(2026, 12, 3, 9, 0))


class NextSlotTests(unittest.TestCase):
    X = [{'Hour': h, 'Minute': 30} for h in (0, 8, 12, 16)]

    def test_later_today_and_tomorrow(self):
        self.assertEqual(cm.next_slot(self.X, T(2026, 12, 8, 8, 27)), T(2026, 12, 8, 8, 30))
        self.assertEqual(cm.next_slot(self.X, T(2026, 12, 8, 17, 0)), T(2026, 12, 9, 0, 30))

    def test_a_slot_that_is_now_is_the_last_one_not_the_next(self):
        self.assertEqual(cm.last_slot(self.X, T(2026, 12, 8, 8, 30)), T(2026, 12, 8, 8, 30))
        self.assertEqual(cm.next_slot(self.X, T(2026, 12, 8, 8, 30)), T(2026, 12, 8, 12, 30))

    def test_hourly(self):
        self.assertEqual(cm.next_slot([{'Minute': 5}], T(2026, 12, 8, 23, 40)), T(2026, 12, 9, 0, 5))


class LastRunsTests(unittest.TestCase):
    def test_latest_start_and_end_per_job(self):
        log = (
            "[2026-12-02 09:53:14] Starting 'daily' pipeline run...\n"
            "noise line\n"
            "[2026-12-02 10:20:00] 'daily' pipeline run complete.\n"
            "[2026-12-02 16:19:20] Starting 'scan' pipeline run...\n"
            "[2026-12-02 16:40:00] 'scan' pipeline run finished with failures: publish\n"
            "[2026-12-03 16:00:05] Starting 'scan' pipeline run...\n"
            "[2026-12-03 16:00:30] Queued 'core' pipeline run.\n"
            "[2026-12-03 16:01:00] Skipping this 'core' trigger - another 'core' run is already queued\n"
            "\xff\xfe garbage\n"
        )
        self.assertEqual(cm.last_runs(log.splitlines()), {
            'daily': cm.LastRun(T(2026, 12, 2, 9, 53, 14), T(2026, 12, 2, 10, 20)),
            'scan': cm.LastRun(T(2026, 12, 3, 16, 0, 5), T(2026, 12, 2, 16, 40)),
            'core': cm.LastRun(queued=T(2026, 12, 3, 16, 0, 30)),
        })

    def test_reads_log_file_with_bad_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'pipeline.log'
            p.write_bytes(b"\xff\xfe\n[2026-12-03 07:00:02] Starting 'daily' pipeline run...\n")
            self.assertEqual(cm.last_runs(cm.read_lines([p])), {'daily': cm.LastRun(T(2026, 12, 3, 7, 0, 2))})

    def test_missing_log_means_no_runs(self):
        self.assertEqual(cm.last_runs(cm.read_lines([Path('/nonexistent/pipeline.log')])), {})


class LostToRestartTests(unittest.TestCase):
    """A run that was going, or waiting its turn, when the Mac was shut down is not a finished run."""
    BOOT = T(2026, 12, 30, 21, 31, 40)

    def test_started_before_the_start_up_and_never_finished(self):
        cut_off = 'was cut off by a restart (its 12-30 17:59 run)'
        self.assertEqual(cm.LastRun(T(2026, 12, 30, 17, 59, 23)).lost_to_restart(self.BOOT), cut_off)
        # the end that is there belongs to the run before it
        self.assertEqual(cm.LastRun(T(2026, 12, 30, 17, 59, 23), T(2026, 12, 30, 17, 35, 38)).lost_to_restart(self.BOOT), cut_off)

    def test_finished_run_is_not_lost(self):
        self.assertIsNone(cm.LastRun(T(2026, 12, 30, 16, 47, 46), T(2026, 12, 30, 17, 35, 38)).lost_to_restart(self.BOOT))

    def test_run_from_after_the_start_up_may_still_be_going(self):
        self.assertIsNone(cm.LastRun(T(2026, 12, 30, 21, 40)).lost_to_restart(self.BOOT))
        self.assertIsNone(cm.LastRun(T(2026, 12, 30, 17), T(2026, 12, 30, 17, 30), queued=T(2026, 12, 30, 21, 40)).lost_to_restart(self.BOOT))

    def test_run_still_in_line_when_the_mac_went_off(self):
        # 2026-12-28: X and Facebook had just been read, 'core' was waiting for
        # 'accounts' to finish, and the Mac was shut down.
        waiting = cm.LastRun(T(2026, 12, 28, 13, 1, 8), T(2026, 12, 28, 13, 40), queued=T(2026, 12, 28, 17, 19, 13))
        self.assertEqual(waiting.lost_to_restart(T(2026, 12, 28, 19, 20)),
                         'was still in line when the Mac was shut down (since 12-28 17:19)')
        # it got its turn: whether it finished is what counts
        ran = cm.LastRun(T(2026, 12, 28, 17, 40), T(2026, 12, 28, 18, 20), queued=T(2026, 12, 28, 17, 19, 13))
        self.assertIsNone(ran.lost_to_restart(T(2026, 12, 28, 19, 20)))
        # no wait at all: both lines carry the same second
        at_once = cm.LastRun(T(2026, 12, 28, 17, 40), T(2026, 12, 28, 18, 20), queued=T(2026, 12, 28, 17, 40))
        self.assertIsNone(at_once.lost_to_restart(T(2026, 12, 28, 19, 20)))

    def test_unknown_start_up_time_or_no_run_at_all(self):
        self.assertIsNone(cm.LastRun(T(2026, 12, 30, 17, 59, 23)).lost_to_restart(None))
        self.assertIsNone(cm.LastRun().lost_to_restart(self.BOOT))


class DueJobsTests(unittest.TestCase):
    SCHEDULES = {
        'core': [{'Hour': 0, 'Minute': 0}, {'Hour': 12, 'Minute': 0}],
        'scan': [{'Hour': 0, 'Minute': 0}, {'Hour': 8, 'Minute': 0}, {'Hour': 16, 'Minute': 0}],
        'accounts': [{'Hour': 0, 'Minute': 0}, {'Hour': 8, 'Minute': 0}, {'Hour': 16, 'Minute': 0}],
        'daily': [{'Hour': 7, 'Minute': 0}],
    }

    @staticmethod
    def started(**times):
        return {job: cm.LastRun(start=t) for job, t in times.items()}

    def test_morning_boot_after_overnight_shutdown(self):
        # 2026-12-03: shut down 12/2 23:19, booted 09:03 - every slot since was missed.
        runs = self.started(core=T(2026, 12, 2, 12, 0, 3), scan=T(2026, 12, 2, 16, 19, 20),
                            accounts=T(2026, 12, 2, 16, 0, 1), daily=T(2026, 12, 2, 9, 53, 14))
        due = cm.due_jobs(self.SCHEDULES, runs, T(2026, 12, 3, 9, 8))
        self.assertEqual([j for j, _, _ in due], ['core', 'scan', 'accounts', 'daily'])
        self.assertEqual(due[-1], ('daily', T(2026, 12, 3, 7, 0), 'has not run since its 12-03 07:00 slot'))

    def test_nothing_due_when_each_job_started_after_its_last_slot(self):
        runs = self.started(core=T(2026, 12, 3, 12, 0, 2), scan=T(2026, 12, 3, 16, 0, 5),
                            accounts=T(2026, 12, 3, 16, 0, 0), daily=T(2026, 12, 3, 14, 54, 0))
        self.assertEqual(cm.due_jobs(self.SCHEDULES, runs, T(2026, 12, 3, 17, 0)), [])

    def test_never_started_job_is_due(self):
        due = cm.due_jobs({'daily': [{'Hour': 7, 'Minute': 0}]}, {}, T(2026, 12, 3, 9, 0))
        self.assertEqual([(j, s) for j, s, _ in due], [('daily', T(2026, 12, 3, 7, 0))])

    def test_slot_inside_grace_period_is_left_to_launchd(self):
        # launchd has just fired (or is firing) this slot; its run may still be
        # waiting for the pipeline lock and not have logged "Starting" yet.
        due = cm.due_jobs({'daily': [{'Hour': 7, 'Minute': 0}]}, {}, T(2026, 12, 3, 7, 1))
        self.assertEqual(due, [])

    def test_job_without_schedule_is_skipped(self):
        self.assertEqual(cm.due_jobs({'daily': None}, {}, T(2026, 12, 3, 9, 0)), [])

    def test_run_started_by_a_scraper_after_the_slot_counts(self):
        # 'core' is also started by the scrapers' chains - any start after the
        # slot means the data is already fresh.
        due = cm.due_jobs({'core': [{'Hour': 0, 'Minute': 0}]}, self.started(core=T(2026, 12, 3, 0, 40)),
                          T(2026, 12, 3, 9, 0))
        self.assertEqual(due, [])

    def test_run_cut_off_by_a_shutdown_is_due_although_it_started_after_its_slot(self):
        # 2026-12-30: 'core' (17:59, started by the X scraper) was going when the
        # Mac was shut down at 18:16. Its 12:00 slot looked done, so nothing
        # rebuilt the page until the next morning.
        runs = {'core': cm.LastRun(T(2026, 12, 30, 17, 59, 23), T(2026, 12, 30, 17, 35, 38)),
                'scan': cm.LastRun(T(2026, 12, 30, 16, 0, 1), T(2026, 12, 30, 16, 24, 18)),
                'accounts': cm.LastRun(T(2026, 12, 30, 17, 35, 38), T(2026, 12, 30, 17, 59, 18)),
                'daily': cm.LastRun(T(2026, 12, 30, 11, 1), T(2026, 12, 30, 11, 30))}
        due = cm.due_jobs(self.SCHEDULES, runs, T(2026, 12, 30, 21, 36), boot=T(2026, 12, 30, 21, 31, 40))
        self.assertEqual(due, [('core', T(2026, 12, 30, 12, 0), 'was cut off by a restart (its 12-30 17:59 run)')])

    def test_run_that_only_finished_after_the_slot(self):
        # Asleep through the 08:30 slot: a pipeline job worked with the data it
        # copied at its start, but a scraper has just read everything.
        runs = {'x': cm.LastRun(T(2026, 12, 30, 0, 39), T(2026, 12, 30, 9, 41))}
        x = {'x': [{'Hour': 0, 'Minute': 30}, {'Hour': 8, 'Minute': 30}]}
        now = T(2026, 12, 30, 9, 43)
        self.assertEqual(len(cm.due_jobs(x, runs, now, order=('x',))), 1)
        self.assertEqual(cm.due_jobs(x, runs, now, order=('x',), end_counts=True), [])


class ScheduleFromPlistTests(unittest.TestCase):
    def test_reads_calendar_interval(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'com.elainekao.trendforcedash-daily.plist'
            p.write_bytes(plistlib.dumps({'Label': 'x', 'StartCalendarInterval': {'Hour': 7, 'Minute': 0}}))
            self.assertEqual(cm.read_schedule(p), [{'Hour': 7, 'Minute': 0}])

    def test_missing_plist_or_interval_gives_none(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(cm.read_schedule(Path(d) / 'nope.plist'))
            p = Path(d) / 'x.plist'
            p.write_bytes(plistlib.dumps({'Label': 'x', 'StartInterval': 300}))
            self.assertIsNone(cm.read_schedule(p))


class SettleAfterBootTests(unittest.TestCase):
    def test_wait_needed_right_after_boot(self):
        boot = T(2026, 12, 3, 9, 3, 2)
        self.assertEqual(cm.settle_seconds(boot, T(2026, 12, 3, 9, 4, 2)), 240)

    def test_no_wait_long_after_boot(self):
        boot = T(2026, 12, 3, 9, 3, 2)
        self.assertEqual(cm.settle_seconds(boot, T(2026, 12, 3, 12, 0)), 0)

    def test_unknown_boot_time_means_no_wait(self):
        self.assertEqual(cm.settle_seconds(None, T(2026, 12, 3, 12, 0)), 0)

    def test_parses_sysctl_boottime(self):
        out = '{ sec = 1796259782, usec = 89177 } Thu Dec  3 09:03:02 2026\n'
        self.assertEqual(cm.parse_boottime(out), dt.datetime.fromtimestamp(1796259782))
        self.assertIsNone(cm.parse_boottime('garbage'))


class RunTests(unittest.TestCase):
    """main()'s decisions without touching launchd: kickstart is injected."""

    def _setup(self, d, log_text):
        agents = Path(d) / 'LaunchAgents'
        agents.mkdir()
        for job, cal in DueJobsTests.SCHEDULES.items():
            (agents / f'com.elainekao.trendforcedash-{job}.plist').write_bytes(
                plistlib.dumps({'Label': f'com.elainekao.trendforcedash-{job}', 'StartCalendarInterval': cal}))
        log = Path(d) / 'pipeline.log'
        log.write_text(log_text)
        return agents, log

    def test_kickstarts_only_missed_jobs_in_order(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, (
                "[2026-12-03 00:40:00] Starting 'core' pipeline run...\n"
                "[2026-12-02 16:19:20] Starting 'scan' pipeline run...\n"
                "[2026-12-02 16:00:01] Starting 'accounts' pipeline run...\n"
                "[2026-12-02 09:53:14] Starting 'daily' pipeline run...\n"
            ))
            calls, lines = [], []
            n = cm.run(T(2026, 12, 3, 9, 8), agents, log, kickstart=lambda label: calls.append(label) or (0, ''),
                       out=lines.append, pause=lambda s: None)
            self.assertEqual(n, 3)
            self.assertEqual(calls, ['com.elainekao.trendforcedash-scan',
                                     'com.elainekao.trendforcedash-accounts',
                                     'com.elainekao.trendforcedash-daily'])
            self.assertTrue(any("'daily'" in l and '07:00' in l and 'starting it now' in l for l in lines))

    def test_silent_when_nothing_missed(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, (
                "[2026-12-03 12:00:02] Starting 'core' pipeline run...\n"
                "[2026-12-03 16:00:05] Starting 'scan' pipeline run...\n"
                "[2026-12-03 16:00:00] Starting 'accounts' pipeline run...\n"
                "[2026-12-03 14:54:00] Starting 'daily' pipeline run...\n"
            ))
            lines = []
            n = cm.run(T(2026, 12, 3, 17, 0), agents, log, kickstart=lambda label: (0, ''),
                       out=lines.append, pause=lambda s: None)
            self.assertEqual((n, lines), (0, []))

    def test_dry_run_kickstarts_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, "[2026-11-01 00:00:00] Starting 'scan' pipeline run...\n")
            calls, lines = [], []
            n = cm.run(T(2026, 12, 3, 9, 8), agents, log, kickstart=lambda label: calls.append(label) or (0, ''),
                       out=lines.append, pause=lambda s: None, dry_run=True)
            self.assertEqual((n, calls), (4, []))
            self.assertTrue(all('dry run' in l for l in lines))

    def test_failed_kickstart_is_reported_and_others_continue(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, "[2026-11-01 00:00:00] Starting 'scan' pipeline run...\n")
            calls, lines = [], []

            def kick(label):
                calls.append(label)
                return (113, 'Could not find service') if label.endswith('-scan') else (0, '')

            n = cm.run(T(2026, 12, 3, 9, 8), agents, log, kickstart=kick, out=lines.append, pause=lambda s: None)
            self.assertEqual(len(calls), 4)
            self.assertEqual(n, 3)
            self.assertTrue(any('[ERROR]' in l and 'scan' in l and 'Could not find service' in l for l in lines))

    def test_job_already_running_is_left_alone(self):
        # launchd fired it on time and it is waiting for the pipeline lock:
        # nothing was missed, so no kickstart and nothing logged.
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, "[2026-11-01 00:00:00] Starting 'scan' pipeline run...\n")
            calls, lines = [], []
            n = cm.run(T(2026, 12, 3, 9, 8), agents, log, kickstart=lambda label: calls.append(label) or (0, ''),
                       out=lines.append, pause=lambda s: None,
                       running=lambda label: label.endswith(('-core', '-scan', '-accounts')))
            self.assertEqual((n, calls), (1, ['com.elainekao.trendforcedash-daily']))
            self.assertEqual(len(lines), 1)

    def test_pauses_between_kicks_only(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, "[2026-11-01 00:00:00] Starting 'scan' pipeline run...\n")
            pauses = []
            cm.run(T(2026, 12, 3, 9, 8), agents, log, kickstart=lambda label: (0, ''),
                   out=lambda l: None, pause=pauses.append)
            self.assertEqual(pauses, [cm.PAUSE_BETWEEN_KICKS_S] * 3)

    def test_each_slot_is_kicked_only_once(self):
        # A kick that bows out (a detached run already holds the job's queue
        # slot) or fails before "Starting" must not be repeated every hour.
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, "[2026-11-01 00:00:00] Starting 'scan' pipeline run...\n")
            state = Path(d) / 'kicked.json'
            calls = []
            kick = lambda label: calls.append(label) or (0, '')
            quiet = dict(out=lambda l: None, pause=lambda s: None, state_path=state)
            self.assertEqual(cm.run(T(2026, 12, 3, 9, 8), agents, log, kickstart=kick, **quiet), 4)
            self.assertEqual(cm.run(T(2026, 12, 3, 10, 8), agents, log, kickstart=kick, **quiet), 0)
            self.assertEqual(len(calls), 4)
            # 12:00 is core's next slot - a new slot gets its own kick
            self.assertEqual(cm.run(T(2026, 12, 3, 12, 30), agents, log, kickstart=kick, **quiet), 1)
            self.assertEqual(calls[-1], 'com.elainekao.trendforcedash-core')

    def test_kick_from_before_a_restart_is_redone(self):
        # 2026-12-04: the 00:00 'core' kick bowed out to a queued run, then a
        # 09:24 restart killed that run - core must be kicked again after boot.
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, "[2026-11-01 00:00:00] Starting 'scan' pipeline run...\n")
            state = Path(d) / 'kicked.json'
            calls = []
            kick = lambda label: calls.append(label) or (0, '')
            quiet = dict(out=lambda l: None, pause=lambda s: None, state_path=state)
            cm.run(T(2026, 12, 4, 3, 55), agents, log, kickstart=kick, boot=T(2026, 12, 3, 9, 3), **quiet)
            self.assertIn('com.elainekao.trendforcedash-core', calls)
            calls.clear()
            # same boot, later check: nothing again
            self.assertEqual(cm.run(T(2026, 12, 4, 4, 55), agents, log, kickstart=kick,
                                    boot=T(2026, 12, 3, 9, 3), **quiet), 0)
            # after the restart: core (00:00) and scan/accounts (still the 00:00 slot
            # before 08:00) are redone
            n = cm.run(T(2026, 12, 4, 7, 30), agents, log, kickstart=kick, boot=T(2026, 12, 4, 7, 20), **quiet)
            self.assertEqual(n, 4)
            self.assertIn('com.elainekao.trendforcedash-core', calls)

    # 2026-12-30: shut down at 18:16 with 'core' going, switched on at 21:31.
    EVENING = (
        "[2026-12-30 11:01:00] Starting 'daily' pipeline run...\n"
        "[2026-12-30 11:30:00] 'daily' pipeline run complete.\n"
        "[2026-12-30 16:00:01] Starting 'scan' pipeline run...\n"
        "[2026-12-30 16:24:18] 'scan' pipeline run complete.\n"
        "[2026-12-30 16:47:46] Starting 'core' pipeline run...\n"
        "[2026-12-30 17:35:38] 'core' pipeline run complete.\n"
        "[2026-12-30 17:35:38] Starting 'accounts' pipeline run...\n"
        "[2026-12-30 17:59:18] 'accounts' pipeline run finished with failures: publish\n"
        "[2026-12-30 17:59:23] Starting 'core' pipeline run...\n"
    )

    def test_run_cut_off_by_a_shutdown_is_redone_once_after_start_up(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, self.EVENING)
            calls, lines = [], []
            kw = dict(kickstart=lambda label: calls.append(label) or (0, ''), out=lines.append,
                      pause=lambda s: None, state_path=Path(d) / 'kicked.json', boot=T(2026, 12, 30, 21, 31, 40))
            # only 'core': 'accounts' failed, but it finished and said so itself
            self.assertEqual(cm.run(T(2026, 12, 30, 21, 36), agents, log, **kw), 1)
            self.assertEqual(calls, ['com.elainekao.trendforcedash-core'])
            self.assertEqual(lines, ["[2026-12-30 21:36:00] [catchup] 'core' was cut off by a restart"
                                     " (its 12-30 17:59 run) - starting it now."])
            # an hour later it still waits in the queue, or has bowed out to another run
            self.assertEqual(cm.run(T(2026, 12, 30, 22, 36), agents, log, **kw), 0)
            # it ran, and the next start-up finds nothing to redo
            log.write_text(self.EVENING + "[2026-12-30 21:36:05] Starting 'core' pipeline run...\n"
                                          "[2026-12-30 22:20:00] 'core' pipeline run complete.\n")
            kw['boot'] = T(2026, 12, 30, 23, 0)
            self.assertEqual(cm.run(T(2026, 12, 30, 23, 6), agents, log, **kw), 0)

    def test_redone_run_that_is_cut_off_too_gets_another_try(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, self.EVENING)
            calls = []
            kw = dict(kickstart=lambda label: calls.append(label) or (0, ''), out=lambda l: None,
                      pause=lambda s: None, state_path=Path(d) / 'kicked.json')
            cm.run(T(2026, 12, 30, 21, 36), agents, log, boot=T(2026, 12, 30, 21, 31, 40), **kw)
            log.write_text(self.EVENING + "[2026-12-30 21:36:05] Starting 'core' pipeline run...\n")
            self.assertEqual(cm.run(T(2026, 12, 30, 22, 6), agents, log, boot=T(2026, 12, 30, 22, 1), **kw), 1)
            self.assertEqual(calls, ['com.elainekao.trendforcedash-core'] * 2)

    def test_run_stopped_without_a_restart_is_left_alone(self):
        # Someone stopped it by hand: the Mac has been on since the morning.
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, self.EVENING)
            calls = []
            n = cm.run(T(2026, 12, 30, 21, 36), agents, log, kickstart=lambda label: calls.append(label) or (0, ''),
                       out=lambda l: None, pause=lambda s: None, boot=T(2026, 12, 30, 9, 50))
            self.assertEqual((n, calls), (0, []))

    def test_first_format_state_is_not_trusted(self):
        # 12/03 files held only the slot, no kick time: redo the kick once.
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, "[2026-11-01 00:00:00] Starting 'scan' pipeline run...\n")
            state = Path(d) / 'kicked.json'
            state.write_text('{"core": "2026-12-04 00:00", "daily": "2026-12-03 07:00"}')
            calls = []
            cm.run(T(2026, 12, 4, 9, 29), agents, log, kickstart=lambda label: calls.append(label) or (0, ''),
                   out=lambda l: None, pause=lambda s: None, state_path=state, boot=T(2026, 12, 4, 9, 24))
            self.assertEqual(len(calls), 4)
            self.assertEqual(cm.load_kicked(state)['core'], ('2026-12-04 00:00', T(2026, 12, 4, 9, 29)))

    def test_failed_kick_is_retried_next_time(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, "[2026-11-01 00:00:00] Starting 'scan' pipeline run...\n")
            state = Path(d) / 'kicked.json'
            quiet = dict(out=lambda l: None, pause=lambda s: None, state_path=state)
            cm.run(T(2026, 12, 3, 9, 8), agents, log, kickstart=lambda label: (113, 'nope'), **quiet)
            self.assertEqual(cm.load_kicked(state), {})
            self.assertEqual(cm.run(T(2026, 12, 3, 10, 8), agents, log, kickstart=lambda label: (0, ''), **quiet), 4)

    def test_corrupt_state_file_is_treated_as_empty(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / 'kicked.json'
            state.write_text('{not json')
            self.assertEqual(cm.load_kicked(state), {})
            state.write_text('[1, 2]')
            self.assertEqual(cm.load_kicked(state), {})
            self.assertEqual(cm.load_kicked(Path(d) / 'missing.json'), {})

    def test_log_without_any_start_line_starts_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, '')
            calls, lines = [], []
            n = cm.run(T(2026, 12, 3, 9, 8), agents, log, kickstart=lambda label: calls.append(label) or (0, ''),
                       out=lines.append, pause=lambda s: None)
            self.assertEqual((n, calls), (0, []))
            self.assertTrue(any('[WARN]' in l for l in lines))

    def test_unsupported_schedule_is_reported_not_guessed(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log = self._setup(d, "[2026-11-01 00:00:00] Starting 'scan' pipeline run...\n")
            (agents / 'com.elainekao.trendforcedash-daily.plist').write_bytes(plistlib.dumps(
                {'Label': 'x', 'StartCalendarInterval': {'Weekday': 1, 'Hour': 7, 'Minute': 0}}))
            calls, lines = [], []
            cm.run(T(2026, 12, 3, 9, 8), agents, log, kickstart=lambda label: calls.append(label) or (0, ''),
                   out=lines.append, pause=lambda s: None)
            self.assertNotIn('com.elainekao.trendforcedash-daily', calls)
            self.assertTrue(any('[WARN]' in l and 'daily' in l for l in lines))


FB_LABEL = 'com.elainekao.trendforce-facebook-full'
UP_TO_DATE_PIPELINE = "".join(
    f"[2026-12-05 08:30:00] Starting '{job}' pipeline run...\n[2026-12-05 08:50:00] '{job}' pipeline run complete.\n"
    for job in ('core', 'scan', 'accounts', 'daily'))
SCRAPERS = {job.name: job for job in cm.LOG_JOBS}


def log_job(d, name='facebook-full'):
    """A real LOG_JOBS entry, with its logs moved into the temp dir."""
    return dataclasses.replace(SCRAPERS[name], logs=(Path(d) / 'cron.log.old', Path(d) / 'cron.log'))


class LogJobTests(unittest.TestCase):
    def test_latest_run_across_rotated_logs(self):
        with tempfile.TemporaryDirectory() as d:
            job = log_job(d)
            job.logs[0].write_bytes(b"[2026-10-28 04:56:38] Starting Facebook scrape run (full)...\n\xff\n")
            job.logs[1].write_text(
                "[2026-12-02 04:57:01] Starting Facebook scrape run (full)...\n"
                "[2026-12-02 06:10:29] Facebook scrape run (full) complete.\n"
                "[2026-12-04 16:45:05] Starting Facebook scrape run (light)...\n"
                "[2026-12-04 17:06:16] Facebook scrape run (light) complete.\n")
            self.assertEqual(job.history()[0], cm.LastRun(T(2026, 12, 2, 4, 57, 1), T(2026, 12, 2, 6, 10, 29)))

    def test_missing_logs_or_no_matching_line_give_an_empty_run(self):
        with tempfile.TemporaryDirectory() as d:
            job = log_job(d)
            self.assertEqual(job.history()[0], cm.LastRun())
            job.logs[1].write_text("[2026-12-04 16:45:05] Starting Facebook scrape run (light)...\n")
            self.assertEqual(job.history()[0], cm.LastRun())

    def test_impossible_timestamp_is_skipped_not_fatal(self):
        with tempfile.TemporaryDirectory() as d:
            job = log_job(d)
            job.logs[1].write_text(
                "[2026-12-02 04:57:01] Starting Facebook scrape run (full)...\n"
                "[2026-13-45 99:99:99] Starting Facebook scrape run (full)...\n")
            self.assertEqual(job.history()[0].start, T(2026, 12, 2, 4, 57, 1))
        self.assertEqual(cm.last_runs(["[2026-13-45 99:99:99] Starting 'core' pipeline run..."]), {})

    def test_the_two_linkedin_jobs_share_a_log_but_not_their_lines(self):
        with tempfile.TemporaryDirectory() as d:
            own, profiles = log_job(d, 'linkedin'), log_job(d, 'linkedin-profiles')
            own.logs[1].write_text(
                "[2026-12-31 09:15:00] Starting LinkedIn own-account scrape...\n"
                "[2026-12-31 10:15:00] Starting LinkedIn profile scrape...\n"
                "[2026-12-31 10:20:20] LinkedIn profile scrape complete.\n")
            self.assertEqual(own.history()[0], cm.LastRun(T(2026, 12, 31, 9, 15)))
            self.assertEqual(profiles.history()[0], cm.LastRun(T(2026, 12, 31, 10, 15), T(2026, 12, 31, 10, 20, 20)))
            # what both wrote until 2026-12-31
            own.logs[0].write_text("[2026-12-31 10:05:55] Done.\n")
            self.assertEqual(own.history()[0].end, T(2026, 12, 31, 10, 5, 55))

    def test_every_scraper_still_writes_the_lines_it_is_judged_by(self):
        # A reworded echo in a runner would make its job look missed (or cut
        # off) for ever. Needs the sibling repos, so only on the Mac that runs them.
        runners = {'x': ('TrendforceTwitterScraper/run_daily.sh', ''),
                   'linkedin': ('TrendforceLinkedinScraper/run_own_accounts.sh', ''),
                   'linkedin-profiles': ('TrendforceLinkedinScraper/run_profiles.sh', ''),
                   'facebook-full': ('TrendforceFacebookScraper/run_all.sh', 'full')}
        self.assertEqual(set(runners), set(SCRAPERS))
        for name, (script, mode) in runners.items():
            path = cm.HERE.parent / script
            if not path.exists():
                self.skipTest(f'{script} is not on this machine')
            echoed = [re.sub(r'\$\(date [^)]*\)', '2026-12-31 09:00:00', line).replace('$MODE', mode)
                      for line in re.findall(r'^\s*echo "(\[\$\(date .*)"$', path.read_text(), re.M)]
            for pattern in (SCRAPERS[name].start_re, SCRAPERS[name].end_re):
                self.assertTrue([line for line in echoed if pattern.match(line)], (name, pattern.pattern, echoed))


class DeepScrapeRunTests(unittest.TestCase):
    """The Facebook deep scrape (04:45) is caught up like the pipeline jobs."""

    def _setup(self, d, fb_log, pipeline_log=UP_TO_DATE_PIPELINE):
        agents, log = RunTests._setup(self, d, pipeline_log)
        (agents / f'{FB_LABEL}.plist').write_bytes(
            plistlib.dumps({'Label': FB_LABEL, 'StartCalendarInterval': {'Hour': 4, 'Minute': 45}}))
        job = log_job(d)
        job.logs[1].write_text(fb_log)
        return agents, log, job

    def _run(self, now, agents, log, job, **kw):
        calls, lines = [], []
        kw.setdefault('kickstart', lambda label: calls.append(label) or (0, ''))
        n = cm.run(now, agents, log, out=lines.append, pause=lambda s: None, log_jobs=(job,), **kw)
        return n, calls, lines

    def test_missed_deep_scrape_is_started(self):
        # Shut down overnight: the 12/5 04:45 slot never fired.
        with tempfile.TemporaryDirectory() as d:
            agents, log, job = self._setup(d, "[2026-12-04 09:23:30] Starting Facebook scrape run (full)...\n")
            n, calls, lines = self._run(T(2026, 12, 5, 9, 10), agents, log, job)
            self.assertEqual((n, calls), (1, [FB_LABEL]))
            self.assertTrue(any("'facebook-full'" in l and '04:45' in l and 'starting it now' in l for l in lines))

    def test_deep_scrape_started_after_its_slot_is_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log, job = self._setup(d, "[2026-12-05 04:45:02] Starting Facebook scrape run (full)...\n")
            self.assertEqual(self._run(T(2026, 12, 5, 9, 10), agents, log, job), (0, [], []))

    def test_deep_scrape_that_ended_after_its_slot_is_not_repeated(self):
        # 12/26 16:29 to 12/27 14:33, asleep in between: the 12/27 04:45 slot
        # found it still going, and at 19:44 it was all done again.
        with tempfile.TemporaryDirectory() as d:
            agents, log, job = self._setup(d, (
                "[2026-12-04 16:29:47] Starting Facebook scrape run (full)...\n"
                "[2026-12-05 08:33:50] Facebook scrape run (full) finished with failures: scrape:TrendForce.tw\n"))
            self.assertEqual(self._run(T(2026, 12, 5, 9, 10), agents, log, job), (0, [], []))

    def test_deep_scrape_cut_off_by_a_restart_is_redone(self):
        # 2026-12-30: started 09:27, restarted 09:50 - that day had no deep scrape.
        with tempfile.TemporaryDirectory() as d:
            agents, log, job = self._setup(d, "[2026-12-05 08:27:42] Starting Facebook scrape run (full)...\n")
            n, calls, lines = self._run(T(2026, 12, 5, 9, 10), agents, log, job, boot=T(2026, 12, 5, 9, 5))
            self.assertEqual((n, calls), (1, [FB_LABEL]))
            self.assertIn("'facebook-full' was cut off by a restart (its 12-05 08:27 run)", lines[0])

    def test_deep_scrape_is_redone_once_a_day_not_after_every_restart(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log, job = self._setup(d, "[2026-12-05 08:27:42] Starting Facebook scrape run (full)...\n"
                                              "[2026-12-05 09:10:12] Starting Facebook scrape run (full)...\n")
            self.assertEqual(self._run(T(2026, 12, 5, 11, 10), agents, log, job, boot=T(2026, 12, 5, 11, 5)), (0, [], []))

    def test_light_runs_do_not_count_as_the_deep_scrape(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log, job = self._setup(d, (
                "[2026-12-04 04:45:03] Starting Facebook scrape run (full)...\n"
                "[2026-12-05 08:45:05] Starting Facebook scrape run (light)...\n"))
            n, calls, _ = self._run(T(2026, 12, 5, 9, 10), agents, log, job)
            self.assertEqual(calls, [FB_LABEL])

    def test_no_deep_scrape_line_in_its_logs_starts_nothing(self):
        # Lost or rotated logs must not be read as "never ran".
        with tempfile.TemporaryDirectory() as d:
            agents, log, job = self._setup(d, "[2026-12-05 08:45:05] Starting Facebook scrape run (light)...\n")
            n, calls, lines = self._run(T(2026, 12, 5, 9, 10), agents, log, job)
            self.assertEqual((n, calls), (0, []))
            self.assertTrue(any('[WARN]' in l and 'facebook-full' in l for l in lines))

    def test_started_after_the_pipeline_jobs_and_only_once_per_slot(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log, job = self._setup(d, "[2026-12-04 09:23:30] Starting Facebook scrape run (full)...\n",
                                           pipeline_log="[2026-11-01 00:00:00] Starting 'scan' pipeline run...\n")
            state = Path(d) / 'kicked.json'
            boot = T(2026, 12, 5, 9, 0)
            n, calls, _ = self._run(T(2026, 12, 5, 9, 10), agents, log, job, state_path=state, boot=boot)
            self.assertEqual(n, 5)
            self.assertEqual(calls[-1], FB_LABEL)
            self.assertEqual(self._run(T(2026, 12, 5, 10, 10), agents, log, job, state_path=state, boot=boot)[:2],
                             (0, []))

    def test_running_deep_scrape_is_left_alone(self):
        # Waiting for run_all.sh's lock (a light run has it) - not logged yet.
        with tempfile.TemporaryDirectory() as d:
            agents, log, job = self._setup(d, "[2026-12-04 09:23:30] Starting Facebook scrape run (full)...\n")
            n, calls, _ = self._run(T(2026, 12, 5, 9, 10), agents, log, job, running=lambda label: label == FB_LABEL)
            self.assertEqual((n, calls), (0, []))

    def test_empty_pipeline_log_does_not_block_the_deep_scrape(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log, job = self._setup(d, "[2026-12-04 09:23:30] Starting Facebook scrape run (full)...\n",
                                           pipeline_log='')
            n, calls, lines = self._run(T(2026, 12, 5, 9, 10), agents, log, job)
            self.assertEqual(calls, [FB_LABEL])
            self.assertTrue(any('[WARN]' in l and 'pipeline run' in l for l in lines))

    def test_missing_plist_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            agents, log, job = self._setup(d, "[2026-12-04 09:23:30] Starting Facebook scrape run (full)...\n")
            (agents / f'{FB_LABEL}.plist').unlink()
            n, calls, lines = self._run(T(2026, 12, 5, 9, 10), agents, log, job)
            self.assertEqual(calls, [])
            self.assertTrue(any('[WARN]' in l and 'facebook-full' in l for l in lines))


class SiteScraperRunTests(unittest.TestCase):
    """X and LinkedIn (since 2026-12-31): made up for, but never read more often than scheduled."""
    PLISTS = {'x': [{'Hour': h, 'Minute': 30} for h in (0, 8, 12, 16)],
              'linkedin': [{'Hour': h, 'Minute': 15} for h in (9, 21)],
              'linkedin-profiles': [{'Hour': h, 'Minute': 15} for h in (10, 22)]}

    def _run(self, now, logs, boot=None, state=None):
        """The scrapers started at `now`, given each one's own log text."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            agents, log = RunTests._setup(self, d, UP_TO_DATE_PIPELINE)
            jobs = []
            for name, text in logs.items():
                job = dataclasses.replace(SCRAPERS[name], logs=(d / f'{name}.log',))
                job.logs[0].write_text(text)
                (agents / f'{job.label}.plist').write_bytes(
                    plistlib.dumps({'Label': job.label, 'StartCalendarInterval': self.PLISTS[name]}))
                jobs.append(job)
            calls = []
            cm.run(now, agents, log, kickstart=lambda label: calls.append(label) or (0, ''), out=lambda l: None,
                   pause=lambda s: None, boot=boot, state_path=state, log_jobs=jobs)
            return [label for label in calls if not label.startswith(cm.LABEL_PREFIX)]

    X_YESTERDAY = "[2026-12-04 16:30:00] Starting daily run...\n[2026-12-04 16:46:02] Daily run complete.\n"

    def test_missed_morning_run_is_made_up_for_once(self):
        # Switched on at 08:58: without this, X would first be read at 12:30.
        with tempfile.TemporaryDirectory() as d:
            kw = dict(boot=T(2026, 12, 5, 8, 58), state=Path(d) / 'kicked.json')
            now = T(2026, 12, 5, 9, 4)
            self.assertEqual(self._run(now, {'x': self.X_YESTERDAY}, **kw), [SCRAPERS['x'].label])
            # it bowed out, or its log line got lost: not again in this slot
            self.assertEqual(self._run(now + dt.timedelta(hours=1), {'x': self.X_YESTERDAY}, **kw), [])

    def test_run_cut_off_by_a_shutdown_is_made_up_for(self):
        going = "[2026-12-05 08:30:00] Starting daily run...\n"
        self.assertEqual(self._run(T(2026, 12, 5, 9, 4), {'x': going}, boot=T(2026, 12, 5, 8, 58)), [SCRAPERS['x'].label])

    def test_never_more_runs_in_a_day_than_scheduled(self):
        # X is read four times a day. Cut off at 16:40, switched on at 21:30:
        def x_log(*hours):
            return ''.join(f"[2026-12-05 {h}:30:00] Starting daily run...\n[2026-12-05 {h}:46:00] Daily run complete.\n" for h in hours)
        going = "[2026-12-05 16:30:00] Starting daily run...\n"
        kw = dict(boot=T(2026, 12, 5, 21, 30))
        # the night run was missed, so this is the fourth
        self.assertEqual(self._run(T(2026, 12, 5, 21, 36), {'x': x_log('08', '12') + going}, **kw), [SCRAPERS['x'].label])
        # it would be the fifth
        self.assertEqual(self._run(T(2026, 12, 5, 21, 36), {'x': x_log('00', '08', '12') + going}, **kw), [])
        # yesterday's do not count
        self.assertEqual(self._run(T(2026, 12, 6, 9, 0), {'x': x_log('00', '08') + going}, boot=T(2026, 12, 6, 8, 54)), [SCRAPERS['x'].label])

    def test_yesterdays_run_of_the_same_slot_does_not_count(self):
        # 2026-12-14: it had started a little late the day before, less than 24 hours ago
        log = ''.join(f"[2026-12-04 {t}:00] Starting LinkedIn own-account scrape...\n" for t in ('09:24', '21:15'))
        self.assertEqual(self._run(T(2026, 12, 5, 9, 22), {'linkedin': log}), [SCRAPERS['linkedin'].label])

    def test_left_alone_when_its_next_slot_is_near(self):
        # 2026-12-08: switched on at 08:21, the 00:30 run missed. The 08:30 run
        # is about to do it - a second one would only read X twice.
        self.assertEqual(self._run(T(2026, 12, 5, 8, 27), {'x': self.X_YESTERDAY}, boot=T(2026, 12, 5, 8, 21)), [])
        self.assertEqual(self._run(T(2026, 12, 5, 11, 40), {'x': self.X_YESTERDAY}, boot=T(2026, 12, 5, 11, 34)), [])

    def test_run_that_waited_all_night_covers_the_morning_slot(self):
        log = "[2026-12-05 00:39:00] Starting daily run...\n[2026-12-05 09:41:46] Daily run complete.\n"
        self.assertEqual(self._run(T(2026, 12, 5, 10, 0), {'x': log}), [])

    def test_both_linkedin_runs_missed(self):
        # They share one login: the runners take turns (see run_own_accounts.sh).
        logs = {'linkedin': "[2026-12-04 09:15:00] Starting LinkedIn own-account scrape...\n[2026-12-04 09:21:00] LinkedIn own-account scrape complete.\n",
                'linkedin-profiles': "[2026-12-04 10:15:00] Starting LinkedIn profile scrape...\n[2026-12-04 10:21:00] LinkedIn profile scrape complete.\n"}
        self.assertEqual(self._run(T(2026, 12, 4, 23, 10), logs, boot=T(2026, 12, 4, 23, 4)),
                         [SCRAPERS['linkedin'].label, SCRAPERS['linkedin-profiles'].label])


if __name__ == '__main__':
    unittest.main()
