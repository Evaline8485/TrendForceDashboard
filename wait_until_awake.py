#!/usr/bin/env python3
"""Wait until the Mac has been awake, with a site in reach, for a whole minute.

    python3 wait_until_awake.py x.com

The X, LinkedIn and Facebook scrapers run this before their first step, and X
again before it retries accounts it could not read.

Why: with the lid closed the Mac still wakes every 15 minutes or so, for 2 to
20 seconds, and launchd starts whatever was due in that moment. The scraper
then ran in those few seconds at a time, every page timed out, and by morning
the run was over with next to nothing read: in December 2026 that happened to
nearly every 00:30 X run and to a quarter of the LinkedIn runs, and on 2027-01-01
to all four Facebook runs. Runs started
right after waking failed too, because Wi-Fi was not connected yet.

It only opens a connection to the site and closes it again - no page is loaded.
It always ends well: after three hours awake without reaching the site, the run
goes ahead and reports its own failures.
Tests: python3 -m unittest tests.test_wait_until_awake
"""
import argparse
import datetime as dt
import socket
import sys
import time

STEP_S = 10
STEADY_S = 60
GIVE_UP_AFTER_S = 3 * 3600
# How far the clock may get ahead of uptime() before it counts as a nap. Small
# differences are the clock being corrected.
NAP_S = 5
CONNECT_TIMEOUT_S = 5


def uptime():
    """Seconds the Mac has been awake: unlike the clock, this stands still while it sleeps."""
    return time.clock_gettime(getattr(time, 'CLOCK_UPTIME_RAW', time.CLOCK_MONOTONIC))


def is_reachable(host, port=443):
    try:
        with socket.create_connection((host, port), timeout=CONNECT_TIMEOUT_S):
            return True
    except OSError:
        return False


def wait_for_steady_minute(reachable, sleep=time.sleep, clock=time.time, uptime=uptime):
    """True after a minute awake and online without a break; False after giving up."""
    begun = uptime()
    steady = 0
    while uptime() - begun < GIVE_UP_AFTER_S:
        clock_before, uptime_before = clock(), uptime()
        sleep(STEP_S)
        online = reachable()
        napped = (clock() - clock_before) - (uptime() - uptime_before) > NAP_S
        steady = steady + STEP_S if online and not napped else 0
        if steady >= STEADY_S:
            return True
    return False


def main(argv=None, wait=wait_for_steady_minute, clock=time.time, out=print):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('host', help='the site the next step needs, e.g. x.com')
    host = ap.parse_args(argv).host

    begun = clock()
    online = wait(lambda: is_reachable(host))
    waited = clock() - begun
    stamp = f'[{dt.datetime.now():%Y-%m-%d %H:%M:%S}]'
    if not online:
        out(f'{stamp} [WARN] {host} could not be reached for {waited / 60:.0f} min - going ahead anyway.')
    elif waited > 2 * STEADY_S:
        out(f'{stamp} The Mac was asleep or offline - waited {waited / 60:.0f} min for {host}.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
