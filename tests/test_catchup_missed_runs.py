"""Tests for catchup_missed_runs.py (run: python3 -m unittest tests.test_catchup_missed_runs)."""
import datetime as dt
import plistlib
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


class LastStartsTests(unittest.TestCase):
    def test_latest_start_per_job(self):
        log = (
            "[2026-12-02 09:53:14] Starting 'daily' pipeline run...\n"
            "noise line\n"
            "[2026-12-02 16:19:20] Starting 'scan' pipeline run...\n"
            "[2026-12-03 16:00:05] Starting 'scan' pipeline run...\n"
            "[2026-12-03 16:01:00] Skipping this 'core' trigger - another 'core' run is already queued\n"
            "\xff\xfe garbage\n"
        )
        starts = cm.last_starts(log.splitlines())
        self.assertEqual(starts, {'daily': T(2026, 12, 2, 9, 53, 14), 'scan': T(2026, 12, 3, 16, 0, 5)})

    def test_reads_log_file_with_bad_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'pipeline.log'
            p.write_bytes(b"\xff\xfe\n[2026-12-03 07:00:02] Starting 'daily' pipeline run...\n")
            self.assertEqual(cm.read_last_starts(p), {'daily': T(2026, 12, 3, 7, 0, 2)})

    def test_missing_log_means_no_starts(self):
        self.assertEqual(cm.read_last_starts(Path('/nonexistent/pipeline.log')), {})


class DueJobsTests(unittest.TestCase):
    SCHEDULES = {
        'core': [{'Hour': 0, 'Minute': 0}, {'Hour': 12, 'Minute': 0}],
        'scan': [{'Hour': 0, 'Minute': 0}, {'Hour': 8, 'Minute': 0}, {'Hour': 16, 'Minute': 0}],
        'accounts': [{'Hour': 0, 'Minute': 0}, {'Hour': 8, 'Minute': 0}, {'Hour': 16, 'Minute': 0}],
        'daily': [{'Hour': 7, 'Minute': 0}],
    }

    def test_morning_boot_after_overnight_shutdown(self):
        # 2026-12-03: shut down 12/2 23:19, booted 09:03 - every slot since was missed.
        starts = {
            'core': T(2026, 12, 2, 12, 0, 3),
            'scan': T(2026, 12, 2, 16, 19, 20),
            'accounts': T(2026, 12, 2, 16, 0, 1),
            'daily': T(2026, 12, 2, 9, 53, 14),
        }
        due = cm.due_jobs(self.SCHEDULES, starts, T(2026, 12, 3, 9, 8))
        self.assertEqual([j for j, _ in due], ['core', 'scan', 'accounts', 'daily'])
        self.assertEqual(dict(due)['daily'], T(2026, 12, 3, 7, 0))

    def test_nothing_due_when_each_job_started_after_its_last_slot(self):
        starts = {
            'core': T(2026, 12, 3, 12, 0, 2),
            'scan': T(2026, 12, 3, 16, 0, 5),
            'accounts': T(2026, 12, 3, 16, 0, 0),
            'daily': T(2026, 12, 3, 14, 54, 0),
        }
        self.assertEqual(cm.due_jobs(self.SCHEDULES, starts, T(2026, 12, 3, 17, 0)), [])

    def test_never_started_job_is_due(self):
        due = cm.due_jobs({'daily': [{'Hour': 7, 'Minute': 0}]}, {}, T(2026, 12, 3, 9, 0))
        self.assertEqual(due, [('daily', T(2026, 12, 3, 7, 0))])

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
        due = cm.due_jobs({'core': [{'Hour': 0, 'Minute': 0}]}, {'core': T(2026, 12, 3, 0, 40)}, T(2026, 12, 3, 9, 0))
        self.assertEqual(due, [])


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
    f"[2026-12-05 08:30:00] Starting '{job}' pipeline run...\n" for job in ('core', 'scan', 'accounts', 'daily'))


def fb_job(d):
    """The real deep-scrape entry, with its logs moved into the temp dir."""
    real = cm.LOG_JOBS[0]
    return cm.LogJob(real.name, real.label, (Path(d) / 'cron.log.old', Path(d) / 'cron.log'), real.start_re)


class LatestStartTests(unittest.TestCase):
    def test_latest_full_start_across_rotated_logs(self):
        with tempfile.TemporaryDirectory() as d:
            job = fb_job(d)
            job.logs[0].write_bytes(b"[2026-10-28 04:56:38] Starting Facebook scrape run (full)...\n\xff\n")
            job.logs[1].write_text(
                "[2026-12-02 04:57:01] Starting Facebook scrape run (full)...\n"
                "[2026-12-02 06:10:29] Facebook scrape run (full) complete.\n"
                "[2026-12-04 16:45:05] Starting Facebook scrape run (light)...\n")
            self.assertEqual(cm.latest_start(job.logs, job.start_re), T(2026, 12, 2, 4, 57, 1))

    def test_missing_logs_or_no_matching_line_give_none(self):
        with tempfile.TemporaryDirectory() as d:
            job = fb_job(d)
            self.assertIsNone(cm.latest_start(job.logs, job.start_re))
            job.logs[1].write_text("[2026-12-04 16:45:05] Starting Facebook scrape run (light)...\n")
            self.assertIsNone(cm.latest_start(job.logs, job.start_re))

    def test_impossible_timestamp_is_skipped_not_fatal(self):
        with tempfile.TemporaryDirectory() as d:
            job = fb_job(d)
            job.logs[1].write_text(
                "[2026-12-02 04:57:01] Starting Facebook scrape run (full)...\n"
                "[2026-13-45 99:99:99] Starting Facebook scrape run (full)...\n")
            self.assertEqual(cm.latest_start(job.logs, job.start_re), T(2026, 12, 2, 4, 57, 1))
        self.assertEqual(cm.last_starts(["[2026-13-45 99:99:99] Starting 'core' pipeline run..."]), {})

    def test_real_entry_matches_run_all_sh_lines(self):
        job = cm.LOG_JOBS[0]
        self.assertEqual((job.name, job.label), ('facebook-full', FB_LABEL))
        self.assertEqual([p.name for p in job.logs], ['cron.log.old', 'cron.log'])
        self.assertTrue(job.start_re.match('[2026-12-04 09:23:30] Starting Facebook scrape run (full)...'))
        self.assertFalse(job.start_re.match('[2026-12-04 16:45:05] Starting Facebook scrape run (light)...'))


class DeepScrapeRunTests(unittest.TestCase):
    """The Facebook deep scrape (04:45) is caught up like the pipeline jobs."""

    def _setup(self, d, fb_log, pipeline_log=UP_TO_DATE_PIPELINE):
        agents, log = RunTests._setup(self, d, pipeline_log)
        (agents / f'{FB_LABEL}.plist').write_bytes(
            plistlib.dumps({'Label': FB_LABEL, 'StartCalendarInterval': {'Hour': 4, 'Minute': 45}}))
        job = fb_job(d)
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


if __name__ == '__main__':
    unittest.main()
