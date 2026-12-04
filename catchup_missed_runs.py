#!/usr/bin/env python3
"""Start the scheduled pipeline runs that launchd skipped while the Mac was off.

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
the job's own plist, so the times are never duplicated here) and the last
time that job actually started (the "Starting '<job>' pipeline run" lines
in pipeline.log - this also counts runs the scrapers trigger). A job whose
last start is older than its latest slot gets one run, via
`launchctl kickstart`, so it runs under its own label exactly as if launchd
had fired it - same pipeline lock and queue, same log. Several missed
slots of one job collapse into one run, as launchd does after sleep, and
each slot is kicked at most once per boot (STATE_FILE).

The Facebook deep scrape (04:45, LOG_JOBS) is checked the same way, from the
"Starting Facebook scrape run (full)" lines in its own cron.log.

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
# Right after boot, give the network and login a moment before starting runs.
SETTLE_AFTER_BOOT_S = 300
PAUSE_BETWEEN_KICKS_S = 10

START_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] Starting '(\w+)' pipeline run")


@dataclass(frozen=True)
class LogJob:
    """A scheduled job outside the pipeline, judged by its own start lines.

    `logs` are read oldest first; `start_re` matches the line the job writes
    when a run starts, with the "YYYY-mm-dd HH:MM:SS" time as group 1.
    """
    name: str
    label: str
    logs: tuple
    start_re: re.Pattern


FACEBOOK_DIR = HERE.parent / 'TrendforceFacebookScraper'
# The Facebook deep scrape is the only scraper job here: it runs once a day,
# at 04:45, so a night with the Mac shut down loses that day's backfill. The
# other scrapers (X, LinkedIn, Facebook light) run several times a day and
# their daytime slots fire normally. It opens a Chrome window and runs for
# hours; the user agreed to that on 2026-12-04. run_all.sh rotates cron.log
# to cron.log.old at 5MB, so both are read.
LOG_JOBS = (
    LogJob('facebook-full', 'com.elainekao.trendforce-facebook-full',
           (FACEBOOK_DIR / 'cron.log.old', FACEBOOK_DIR / 'cron.log'),
           re.compile(r'^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] Starting Facebook scrape run \(full\)')),
)
BOOTTIME_RE = re.compile(r'\bsec = (\d+)')


def last_slot(entries, now):
    """Most recent StartCalendarInterval time at or before `now`.

    Supports the {Hour, Minute} and {Minute} (hourly) forms the dashboard's
    plists use; anything else raises ValueError rather than being guessed.
    """
    if isinstance(entries, dict):
        entries = [entries]
    candidates = []
    for entry in entries:
        keys = set(entry)
        if 'Minute' not in keys or keys - {'Hour', 'Minute'}:
            raise ValueError(f'unsupported StartCalendarInterval entry {entry!r}')
        hours = [int(entry['Hour'])] if 'Hour' in entry else range(24)
        for days_back in (0, 1):
            day = (now - dt.timedelta(days=days_back)).date()
            for hour in hours:
                slot = dt.datetime.combine(day, dt.time(hour, int(entry['Minute'])))
                if slot <= now:
                    candidates.append(slot)
    return max(candidates) if candidates else None


def _parse_stamp(text):
    """A log line's "YYYY-mm-dd HH:MM:SS" time, or None if it is not a real time."""
    try:
        return dt.datetime.strptime(text, '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return None


def last_starts(lines):
    """{job: datetime of its latest "Starting '<job>' pipeline run" line}."""
    starts = {}
    for line in lines:
        m = START_RE.match(line)
        when = _parse_stamp(m.group(1)) if m else None
        if when is None:
            continue
        job = m.group(2)
        if job not in starts or when > starts[job]:
            starts[job] = when
    return starts


def read_last_starts(log_path):
    try:
        text = Path(log_path).read_bytes().decode('utf-8', 'replace')
    except OSError:
        return {}
    return last_starts(text.splitlines())


def latest_start(paths, start_re):
    """Time of the newest line matching `start_re` in any of `paths`, or None."""
    latest = None
    for path in paths:
        try:
            text = Path(path).read_bytes().decode('utf-8', 'replace')
        except OSError:
            continue
        for line in text.splitlines():
            m = start_re.match(line)
            when = _parse_stamp(m.group(1)) if m else None
            if when is not None and (latest is None or when > latest):
                latest = when
    return latest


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


def due_jobs(schedules, starts, now, grace=GRACE, order=JOBS):
    """[(job, missed slot)] for jobs that haven't started since their latest slot, in `order`."""
    due = []
    for job in order:
        if not schedules.get(job):
            continue
        slot = last_slot(schedules[job], now)
        if slot is None or now - slot < grace:
            continue
        started = starts.get(job)
        if started is None or started < slot:
            due.append((job, slot))
    return due


def parse_boottime(sysctl_output):
    m = BOOTTIME_RE.search(sysctl_output or '')
    return dt.datetime.fromtimestamp(int(m.group(1))) if m else None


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


def _due_pipeline_jobs(now, agents_dir, log_path, out):
    """[(job, label, missed slot)] for the pipeline jobs."""
    schedules = {}
    for job in JOBS:
        cal = _checked_schedule(Path(agents_dir) / f'{LABEL_PREFIX}{job}.plist', job, now, out)
        if cal is not None:
            schedules[job] = cal
    starts = read_last_starts(log_path)
    if not starts:
        # Missing, unreadable, truncated or rotated log: every job would look
        # missed and all four (core and daily are heavy) would be started.
        out(f"{_stamp(now)} [WARN] no \"Starting '<job>' pipeline run\" line in {log_path} - not starting any pipeline job.")
        return []
    return [(job, f'{LABEL_PREFIX}{job}', slot) for job, slot in due_jobs(schedules, starts, now)]


def _due_log_jobs(now, agents_dir, log_jobs, out):
    """[(job, label, missed slot)] for the LOG_JOBS entries."""
    due = []
    for job in log_jobs:
        cal = _checked_schedule(Path(agents_dir) / f'{job.label}.plist', job.name, now, out)
        if cal is None:
            continue
        started = latest_start(job.logs, job.start_re)
        if started is None:
            # Same reasoning as an empty pipeline.log: lost logs are not "never ran".
            out(f"{_stamp(now)} [WARN] no start line for '{job.name}' in {', '.join(map(str, job.logs))}"
                f" - not starting it.")
            continue
        due += [(name, job.label, slot)
                for name, slot in due_jobs({job.name: cal}, {job.name: started}, now, order=(job.name,))]
    return due


def run(now, agents_dir, log_path, kickstart, out, pause, dry_run=False, running=lambda label: False,
        state_path=None, boot=None, log_jobs=()):
    """Kick off every missed job; returns how many were (or, dry run, would be) started."""
    due = _due_pipeline_jobs(now, agents_dir, log_path, out) + _due_log_jobs(now, agents_dir, log_jobs, out)

    kicked = load_kicked(state_path) if state_path else {}
    started = 0
    for job, label, slot in due:
        if running(label):
            continue  # already started (likely queued for the lock) - nothing was missed
        if already_kicked(kicked, job, slot, boot):
            continue  # already kicked once for this slot since boot - see STATE_FILE
        what = f"'{job}' has not run since its {slot:%m-%d %H:%M} slot"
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

    boot = None
    if args.now:
        now = dt.datetime.strptime(args.now, '%Y-%m-%d %H:%M')
    else:
        try:
            boot_out = subprocess.run(['sysctl', '-n', 'kern.boottime'],
                                      capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.TimeoutExpired):
            boot_out = ''
        boot = parse_boottime(boot_out)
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
