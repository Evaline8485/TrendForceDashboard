# TrendForceDash's pipeline is scheduled via launchd, not cron - see the
# com.elainekao.trendforcedash-*.plist files in ~/Library/LaunchAgents/.
# Migrated from cron because launchd catches up a missed
# StartCalendarInterval run shortly after the Mac wakes from sleep (e.g.
# lid closed through a scheduled time); cron just silently skips it until
# the next scheduled slot.
#
# Jobs (all run run_pipeline.sh, output appended to pipeline.log). Times
# as the plists hold them on 2026-12-03 (earlier notes said scan every 4h
# and core every 6h; the plists have since been set to these):
#   com.elainekao.trendforcedash-scan      scan     00:00 / 08:00 / 16:00
#   com.elainekao.trendforcedash-core      core     00:00 / 12:00
#   com.elainekao.trendforcedash-accounts  accounts 00:00 / 08:00 / 16:00
#   com.elainekao.trendforcedash-daily     daily    07:00
#
# Catch-up after a shutdown - com.elainekao.trendforcedash-catchup:
#   launchd's catch-up only covers SLEEP. A slot that passes while the Mac
#   is SHUT DOWN is dropped. Since 2026-11 the Mac is usually shut down
#   ~23:00 and switched on ~08:00-10:00, so 'daily' (07:00) and the
#   00:00/08:00 runs kept being skipped - on 2026-12-03 launchd showed
#   runs = 0 for 'daily' (Daily Summaries only refreshed on days the Mac
#   had merely slept through 07:00).
#   catchup_missed_runs.py runs at login (after the Mac has been up 5 min)
#   and then hourly. For each job above it compares the job's latest slot
#   (read from that job's plist) with the job's last "Starting '<job>'
#   pipeline run" line in pipeline.log, and starts any job that hasn't run
#   since with `launchctl kickstart` - one run per job however many slots
#   were missed, under the job's own label, so the pipeline lock/queue
#   applies as usual. Each slot is kicked at most once per boot (remembered
#   in .catchup_kicked.json, git-ignored), so a kick that bows out because a
#   scraper-started run already holds the queue is not repeated hourly. If
#   pipeline.log has no "Starting" line at all it starts no pipeline job
#   and warns.
#   It also catches up the Facebook deep scrape (since 2026-12-04, at the
#   user's request): com.elainekao.trendforce-facebook-full, 04:45 daily,
#   judged by the "Starting Facebook scrape run (full)" lines in
#   ~/TrendforceFacebookScraper/cron.log and cron.log.old. Same rules; it is
#   started 10 s after the pipeline jobs, opens a Chrome window and runs for
#   hours. The other scrapers run several times a day, so they are left out
#   (see LOG_JOBS in catchup_missed_runs.py to add one).
#   Limit (both kinds): a run that logged "Starting" and was then cut off
#   by a shutdown or restart counts as done - re-running a multi-hour
#   Chrome scrape after every crash would be worse. The next slot redoes it.
#   It only writes to pipeline.log ("[catchup]" lines) when it starts
#   something or hits a problem.
#   Check what it would do:  python3 catchup_missed_runs.py --dry-run
#   Tests:                   python3 -m unittest tests.test_catchup_missed_runs
#   Plist (recreate if lost):
#     Label             com.elainekao.trendforcedash-catchup
#     ProgramArguments  /opt/homebrew/bin/python3
#                       /Users/evaline/TrendForceDash/catchup_missed_runs.py
#     RunAtLoad true, StartInterval 3600, ProcessType Background,
#     StandardOutPath/StandardErrorPath /Users/evaline/TrendForceDash/pipeline.log
#   (/opt/homebrew/bin/python3, not /usr/bin/python3: Apple's stub can pop
#   up the Command Line Tools installer.)
#
# Who names TrendForce (Sentiment tab, heatmap panel; since 2026-12-29):
#   collected by the sibling repos, at the end of runs they already had -
#     X         scrape_mentions.js, in TrendforceTwitterScraper/run_daily.sh
#               (00:30 / 08:30 / 12:30 / 16:30)
#     LinkedIn  scrape_mentions_linkedin.js, in TrendforceLinkedinScraper/
#               run_own_accounts.sh (09:15 / 21:15)
#   Each search reads back to where the last one stopped, so a missed run
#   loses nothing; longer gaps are filled by the next runs (X up to 7 days
#   back, LinkedIn up to 4). sync_data.sh copies the two files to
#   mentions_data/ (git-ignored), mentions.py works out tone and Topics
#   before generate_dashboard.py in every job, mentions_view.py draws them.
#   Problems are only logged: "[WARN] ... mentions" in either scraper's
#   cron.log or in pipeline.log. Time slots that were not read completely
#   have a dashed outline on the page.
#   Tests: python3 -m unittest tests.test_mentions
#
# To (re)install after editing a plist:
#   plutil -lint ~/Library/LaunchAgents/com.elainekao.trendforcedash-<job>.plist
#   launchctl bootout gui/$(id -u)/com.elainekao.trendforcedash-<job>
#   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.elainekao.trendforcedash-<job>.plist
#
# To check status: launchctl list | grep trendforcedash
# (first column is PID if currently running, second is last exit code)
# `launchctl print gui/$(id -u)/com.elainekao.trendforcedash-<job>` shows
# "runs = N" - counted since the job was loaded, i.e. since the last login.
