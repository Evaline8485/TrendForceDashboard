#!/usr/bin/env python3
"""Start the scheduled runs that a shutdown skipped or cut off.

Run by launchd as com.elainekao.trendforcedash-catchup (at login, then once
an hour) - see scheduling.md. Not part of any pipeline job.

Why: launchd only catches up a StartCalendarInterval slot that passed while
the Mac was ASLEEP. A slot that passes while it is SHUT DOWN is dropped for
good. Since 2026-11 the Mac is shut down most nights (~23:00) and switched
on around 08:00-10:00, so the 07:00 'daily' run (Daily Summaries) and the
00:00/08:00 'scan'/'accounts' and 00:00 'core' runs were silently skipped
on those days: on 2026-12-03 launchd showed runs = 0 for 'daily', which had
only run on mornings the Mac had merely been asleep (11/30, 12/2).

What it does: for each job, find its most recent scheduled slot (read from
the job's own plist, so the times are never duplicated here) and when the job
last started and finished (its own lines in pipeline.log - this also counts
runs the scrapers trigger). A job gets one run, via `launchctl kickstart`, so
it runs under its own label exactly as if launchd had fired it - same
pipeline lock and queue, same log - when
  - it has not started since its latest slot: the Mac was off at that time; or
  - a restart took its last run: it was still going, or still in line for the
    pipeline lock, when the Mac was shut down. Added 2026-12-31: the evening
    before, 'core' was going when the Mac was shut down at 18:16. Its slot
    counted as done, so the page stayed as it was until the next morning. From
    11-20 to 12-30, 20 pipeline runs were cut off that way.
Several missed slots of one job collapse into one run, as launchd does after
sleep, and each slot is kicked at most once per boot (STATE_FILE).

The scrapers in LOG_JOBS are checked the same way, from their own cron.log.

Quiet unless it starts something or hits a problem. Usage:
    python3 catchup_missed_runs.py              # what launchd runs
    python3 catchup_missed_runs.py --dry-run    # only say what it would start
    python3 catchup_missed_runs.py --dry-run --now "2026-12-04 09:05"
"""
import argparse
import datetime as dt
import json
import os
import plistlib
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAUNCH_AGENTS = Path.home() / 'Library' / 'LaunchAgents'
PIPELINE_LOG = HERE / 'pipeline.log'
# {job: {"slot": "YYYY-MM-DD HH:MM", "at": "YYYY-MM-DD HH:MM:SS"}} - the slot
# each job was last kicked for, and when. Each missed
# slot gets ONE kick: if that run never logs "Starting" (a detached run held
# the job's queue slot and the kick bowed out, or the lock errored and
# alert.sh fired), re-kicking every hour would only repeat misleading log
# lines - or the macOS alert. Git-ignored.
# A kick made before the Mac's last boot no longer counts: whatever it
# started (or the run it bowed out to) died with the restart - seen
# 2026-12-04, when the 00:00 'core' kick bowed out to a queued run that a
# 09:24 restart then killed, so 'core' was never run for that slot.
STATE_FILE = HERE / '.catchup_kicked.json'
LABEL_PREFIX = 'com.elainekao.trendforcedash-'

# Kick-off order: 'core' first so the topic analysis is fresh, 'daily' last so
# the summaries see the newest data. (The pipeline lock decides the final
# order once several are queued - this only gives the earlier ones a head start.)
JOBS = ('core', 'scan', 'accounts', 'daily')

# A slot younger than this is left to launchd: its run may still be waiting
# for the pipeline lock and not have logged "Starting" yet.
GRACE = dt.timedelta(minutes=2)
# The sites are not to be read more often than the schedule says. So a scraper
# is left alone when its own next run is this close, and when it has started as
# often in the past day as it does on a full one (LEAST_A_DAY lets one that runs
# once a day be redone once). 22 hours, so that yesterday's run of the same slot
# does not count, even if it started late.
NEXT_SLOT_NEAR = dt.timedelta(hours=1)
PAST_DAY = dt.timedelta(hours=22)
LEAST_A_DAY = 2
# Right after boot, give the network and login a moment before starting runs.
SETTLE_AFTER_BOOT_S = 300
PAUSE_BETWEEN_KICKS_S = 10

STAMP = r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] "
START_RE = re.compile(STAMP + r"Starting '(\w+)' pipeline run")
# Both endings count: a run that finished with failures has said so (alert.sh),
# and the same step would most likely fail again.
END_RE = re.compile(STAMP + r"'(\w+)' pipeline run (?:complete|finished)")
# pipeline_lock.sh writes this when a run gets in line.
QUEUED_RE = re.compile(STAMP + r"Queued '(\w+)' pipeline run")


@dataclass(frozen=True)
class LastRun:
    """When a job last started, finished and got in line, by its log (None: no such line)."""
    start: dt.datetime | None = None
    end: dt.datetime | None = None
    queued: dt.datetime | None = None

    def lost_to_restart(self, boot):
        """What a restart did to this job's last run, in words - None if nothing.

        Nothing survives a restart, so a run from before it without an end can't
        come back. One that was stopped by hand looks the same from then on.
        """
        def open_at_boot(opened, *closed):
            return (boot is not None and opened is not None and opened < boot
                    and not any(t and t >= opened for t in closed))

        if open_at_boot(self.queued, self.start):
            return f'was still in line when the Mac was shut down (since {self.queued:%m-%d %H:%M})'
        if open_at_boot(self.start, self.end):
            return f'was cut off by a restart (its {self.start:%m-%d %H:%M} run)'
        return None


@dataclass(frozen=True)
class LogJob:
    """A scraper, judged by the lines its runs write to their own log.

    `start_re` and `end_re` match the lines a run starts and ends with, with
    the "YYYY-mm-dd HH:MM:SS" time as group 1.
    """
    name: str
    label: str
    logs: tuple
    start_re: re.Pattern
    end_re: re.Pattern

    def history(self):
        """(its last run, when each run in the log started)"""
        lines = read_lines(self.logs)
        starts = [when for _, when in _matches(lines, self.start_re)]
        ends = [when for _, when in _matches(lines, self.end_re)]
        return LastRun(max(starts, default=None), max(ends, default=None)), starts


def _scraper(name, label, repo, start, end):
    # The runners move cron.log to cron.log.old at 5MB, so both are read.
    logs = tuple(HERE.parent / repo / log for log in ('cron.log.old', 'cron.log'))
    return LogJob(name, label, logs, re.compile(STAMP + start), re.compile(STAMP + end))


# Made up for within the limits above (X suspended the account in 2026-08 for too
# much reading). All of them open a Chrome window; the Facebook deep scrape runs
# for hours (the user agreed to that on 2026-12-04). X and LinkedIn were added
# 2026-12-31: with the Mac off overnight, the first X run of the day was the
# 12:30 one. The Facebook light run is left out - the deep scrape covers it.
LOG_JOBS = (
    _scraper('x', 'com.elainekao.trendforce-daily', 'TrendforceTwitterScraper',
             r'Starting daily run', r'Daily run complete'),
    # Both LinkedIn runners wrote just "Done." until 2026-12-31.
    _scraper('linkedin', 'com.elainekao.trendforce-linkedin', 'TrendforceLinkedinScraper',
             r'Starting LinkedIn own-account scrape', r'(?:LinkedIn own-account scrape complete|Done)\.'),
    _scraper('linkedin-profiles', 'com.elainekao.trendforce-linkedin-profiles', 'TrendforceLinkedinScraper',
             r'Starting LinkedIn profile scrape', r'(?:LinkedIn profile scrape complete|Done)\.'),
    _scraper('facebook-full', 'com.elainekao.trendforce-facebook-full', 'TrendforceFacebookScraper',
             r'Starting Facebook scrape run \(full\)', r'Facebook scrape run \(full\) (?:complete|finished)'),
)
BOOTTIME_RE = re.compile(r'\bsec = (\d+)')


def _slots(entries, first_day, days):
    """Every StartCalendarInterval time in `days` days from `first_day` on.

    Supports the {Hour, Minute} and {Minute} (hourly) forms the plists use;
    anything else raises ValueError rather than being guessed.
    """
    for entry in [entries] if isinstance(entries, dict) else entries:
        keys = set(entry)
        if 'Minute' not in keys or keys - {'Hour', 'Minute'}:
            raise ValueError(f'unsupported StartCalendarInterval entry {entry!r}')
        for hour in [int(entry['Hour'])] if 'Hour' in entry else range(24):
            for n in range(days):
                yield dt.datetime.combine(first_day + dt.timedelta(days=n), dt.time(hour, int(entry['Minute'])))


def last_slot(entries, now):
    """Most recent StartCalendarInterval time at or before `now`."""
    return max((s for s in _slots(entries, now.date() - dt.timedelta(days=1), 2) if s <= now), default=None)


def next_slot(entries, now):
    """First StartCalendarInterval time after `now`."""
    return min((s for s in _slots(entries, now.date(), 2) if s > now), default=None)


def _parse_stamp(text):
    """A log line's "YYYY-mm-dd HH:MM:SS" time, or None if it is not a real time."""
    try:
        return dt.datetime.strptime(text, '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return None


def read_lines(paths):
    """The lines of those files that can be read, in the order given."""
    lines = []
    for path in paths:
        try:
            lines += Path(path).read_bytes().decode('utf-8', 'replace').splitlines()
        except OSError:
            continue
    return lines


def _matches(lines, pattern):
    """(match, time) for every line that matches and has a real time."""
    for line in lines:
        m = pattern.match(line)
        when = _parse_stamp(m.group(1)) if m else None
        if when is not None:
            yield m, when


def last_runs(lines):
    """{job: LastRun} from the lines run_pipeline.sh and pipeline_lock.sh write."""
    found = {}
    for field, pattern in (('start', START_RE), ('end', END_RE), ('queued', QUEUED_RE)):
        for m, when in _matches(lines, pattern):
            times = found.setdefault(m.group(2), {})
            times[field] = max(when, times.get(field, when))
    return {job: LastRun(**times) for job, times in found.items()}


def read_schedule(plist_path):
    """The plist's StartCalendarInterval as a list of dicts, or None."""
    try:
        with open(plist_path, 'rb') as f:
            cal = plistlib.load(f).get('StartCalendarInterval')
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None
    if cal is None:
        return None
    return [cal] if isinstance(cal, dict) else list(cal)


def due_jobs(schedules, runs, now, boot=None, order=JOBS, end_counts=False, grace=GRACE):
    """[(job, its latest slot, why)] for the jobs that need a run now, in `order`.

    `runs` is {job: LastRun}. With `end_counts`, a run that began before the
    slot but finished after it will do: right for a scraper, which has just
    read the site, but not for a pipeline job, which works with the data it
    copied when it started.
    """
    due = []
    for job in order:
        slot = last_slot(schedules[job], now) if schedules.get(job) else None
        if slot is None:
            continue
        last = runs.get(job, LastRun())
        times = (last.start, last.end) if end_counts else (last.start,)
        if now - slot >= grace and not any(t and t >= slot for t in times):
            why = f'has not run since its {slot:%m-%d %H:%M} slot'
        else:
            why = last.lost_to_restart(boot)
        if why:
            due.append((job, slot, why))
    return due


def parse_boottime(sysctl_output):
    m = BOOTTIME_RE.search(sysctl_output or '')
    return dt.datetime.fromtimestamp(int(m.group(1))) if m else None


def read_boottime():
    """When the Mac was last switched on or restarted, or None."""
    try:
        out = subprocess.run(['sysctl', '-n', 'kern.boottime'], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_boottime(out)


def settle_seconds(boot, now, settle=SETTLE_AFTER_BOOT_S):
    if boot is None:
        return 0
    elapsed = (now - boot).total_seconds()
    return max(0, int(settle - elapsed)) if elapsed < settle else 0


def launchctl_kickstart(label):
    """(exit code, output) of `launchctl kickstart`. Starts the job unless it is already running."""
    try:
        proc = subprocess.run(['launchctl', 'kickstart', f'gui/{os.getuid()}/{label}'],
                              capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def launchctl_is_running(label):
    """True if launchd has this job running or starting now - e.g. a run it
    fired on time that is still waiting for the pipeline lock."""
    try:
        proc = subprocess.run(['launchctl', 'print', f'gui/{os.getuid()}/{label}'],
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    m = re.search(r'^\tstate = (.+)$', proc.stdout, re.M)
    return bool(m) and m.group(1).strip() != 'not running'


def load_kicked(path):
    """{job: (slot key, kicked-at datetime or None)}; anything unreadable is dropped."""
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    kicked = {}
    for job, rec in data.items():
        if isinstance(rec, str):  # first format (2026-12-03): slot only, time unknown
            kicked[job] = (rec, None)
        elif isinstance(rec, dict) and isinstance(rec.get('slot'), str):
            try:
                at = dt.datetime.strptime(rec.get('at') or '', '%Y-%m-%d %H:%M:%S')
            except ValueError:
                at = None
            kicked[job] = (rec['slot'], at)
    return kicked


def already_kicked(kicked, job, slot, boot):
    """True if `job` was kicked for `slot` since the last boot (or boot is unknown)."""
    rec = kicked.get(job)
    if not rec or rec[0] != _slot_key(slot) or rec[1] is None:
        return False
    return boot is None or rec[1] >= boot


def save_kicked(path, kicked):
    path = Path(path)
    data = {job: {'slot': slot, 'at': f'{at:%Y-%m-%d %H:%M:%S}' if at else None}
            for job, (slot, at) in kicked.items()}
    tmp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True) + '\n')
    os.replace(tmp, path)


def _slot_key(slot):
    return f'{slot:%Y-%m-%d %H:%M}'


def _stamp(now):
    return f"[{now:%Y-%m-%d %H:%M:%S}] [catchup]"


def _checked_schedule(plist, job, now, out):
    """The plist's slots if catchup can read them; otherwise warns and returns None."""
    cal = read_schedule(plist)
    if cal is None:
        out(f"{_stamp(now)} [WARN] no StartCalendarInterval in {plist} - '{job}' not checked.")
        return None
    try:
        last_slot(cal, now)
    except ValueError as exc:
        out(f"{_stamp(now)} [WARN] '{job}': {exc} - not checked (catchup_missed_runs.py only reads Hour/Minute slots).")
        return None
    return cal


def _due_pipeline_jobs(now, boot, agents_dir, log_path, out):
    """[(job, label, slot, why)] for the pipeline jobs."""
    schedules = {}
    for job in JOBS:
        cal = _checked_schedule(Path(agents_dir) / f'{LABEL_PREFIX}{job}.plist', job, now, out)
        if cal is not None:
            schedules[job] = cal
    runs = last_runs(read_lines([log_path]))
    if not any(r.start for r in runs.values()):
        # Missing, unreadable, truncated or rotated log: every job would look
        # missed and all four (core and daily are heavy) would be started.
        out(f"{_stamp(now)} [WARN] no \"Starting '<job>' pipeline run\" line in {log_path} - not starting any pipeline job.")
        return []
    return [(job, f'{LABEL_PREFIX}{job}', slot, why) for job, slot, why in due_jobs(schedules, runs, now, boot)]


def _due_log_jobs(now, boot, agents_dir, log_jobs, out):
    """[(job, label, slot, why)] for the LOG_JOBS entries."""
    due = []
    for job in log_jobs:
        cal = _checked_schedule(Path(agents_dir) / f'{job.label}.plist', job.name, now, out)
        if cal is None or next_slot(cal, now) - now < NEXT_SLOT_NEAR:
            continue
        last, starts = job.history()
        if last.start is None:
            # Same reasoning as an empty pipeline.log: lost logs are not "never ran".
            out(f"{_stamp(now)} [WARN] no start line for '{job.name}' in {', '.join(map(str, job.logs))}"
                f" - not starting it.")
            continue
        slots_a_day = len(list(_slots(cal, now.date(), 1)))
        if sum(now - start < PAST_DAY for start in starts) >= max(LEAST_A_DAY, slots_a_day):
            continue
        due += [(name, job.label, slot, why) for name, slot, why in
                due_jobs({job.name: cal}, {job.name: last}, now, boot, order=(job.name,), end_counts=True)]
    return due


def run(now, agents_dir, log_path, kickstart, out, pause, dry_run=False, running=lambda label: False,
        state_path=None, boot=None, log_jobs=()):
    """Kick off every job that needs it; returns how many were (or, dry run, would be) started."""
    due = (_due_pipeline_jobs(now, boot, agents_dir, log_path, out)
           + _due_log_jobs(now, boot, agents_dir, log_jobs, out))

    kicked = load_kicked(state_path) if state_path else {}
    started = 0
    for job, label, slot, why in due:
        if running(label):
            continue  # already started (likely queued for the lock) - nothing was missed
        if already_kicked(kicked, job, slot, boot):
            continue  # already kicked once for this slot since boot - see STATE_FILE
        what = f"'{job}' {why}"
        if dry_run:
            out(f"{_stamp(now)} dry run: {what} - would start it now.")
            started += 1
            continue
        if started:
            pause(PAUSE_BETWEEN_KICKS_S)
        code, detail = kickstart(label)
        if code == 0:
            out(f"{_stamp(now)} {what} - starting it now.")
            started += 1
            if state_path:
                kicked[job] = (_slot_key(slot), now)
                save_kicked(state_path, kicked)
        else:
            out(f"{_stamp(now)} [ERROR] could not start '{job}' (launchctl kickstart exit {code}): {detail}")
    return started


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--dry-run', action='store_true', help='only report what would be started')
    ap.add_argument('--now', help='pretend it is this time ("YYYY-MM-DD HH:MM"); implies no boot wait')
    args = ap.parse_args(argv)

    boot = read_boottime()
    if args.now:
        now = dt.datetime.strptime(args.now, '%Y-%m-%d %H:%M')
        if boot is not None and boot > now:
            boot = None  # the start-up before that is not known
    else:
        wait = settle_seconds(boot, dt.datetime.now())
        if wait and not args.dry_run:
            time.sleep(wait)
        now = dt.datetime.now()

    def out(line):
        print(line, flush=True)

    run(now, LAUNCH_AGENTS, PIPELINE_LOG, launchctl_kickstart, out, time.sleep,
        dry_run=args.dry_run, running=launchctl_is_running, state_path=STATE_FILE, boot=boot,
        log_jobs=LOG_JOBS)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:  # launchd only shows the exit code - leave a trace in the log
        print(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] [catchup] [ERROR] {type(exc).__name__}: {exc}", flush=True)
        sys.exit(1)
