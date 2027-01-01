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
#   and then hourly. It starts, with `launchctl kickstart`,
#     - each job above that hasn't run since its latest slot (read from that
#       job's plist): one run per job however many slots were missed;
#     - since 2026-12-31, each job whose last run was lost to a shutdown or
#       restart: it was going, or still in line, and never logged its end.
#       ('core' was cut off like that on 2026-12-30 at 18:16, and the page
#       stayed as it was until the next morning.) A run that ended with
#       failures is not redone.
#   It goes by these lines in pipeline.log, so keep their wording:
#     Queued '<job>' pipeline run.            (pipeline_lock.sh)
#     Starting '<job>' pipeline run...        (run_pipeline.sh)
#     '<job>' pipeline run complete. / finished with failures: ...
#   Runs start under the job's own label, so the pipeline lock/queue applies
#   as usual. Each slot is kicked at most once per boot (remembered in
#   .catchup_kicked.json, git-ignored), so a kick that bows out because a
#   scraper-started run already holds the queue is not repeated hourly. If
#   pipeline.log has no "Starting" line at all it starts no pipeline job
#   and warns.
#   The scrapers in LOG_JOBS get the same treatment, judged by the first and
#   last line of each run in their own cron.log: the Facebook deep scrape
#   (04:45; since 2026-12-04, at the user's request), and since 2026-12-31 X
#   (00:30/08:30/12:30/16:30) and both LinkedIn runs (09:15/21:15 and
#   10:15/22:15). They open a Chrome window; the Facebook one runs for hours.
#   They are started 10 s apart, after the pipeline jobs. So that no site is
#   read more often than the schedule says, a scraper is left alone when its
#   own next slot is less than an hour away, or when it has already started as
#   often in the past day as on a full one (X 4 times, the others 2). The
#   Facebook light run is left out: the deep scrape covers it.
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
# Runs that are due while the Mac is asleep (since 2026-12-31):
#   with the lid closed the Mac wakes every ~15 min for a few seconds, and
#   launchd starts whatever is due in that moment. The X, LinkedIn and (since
#   2027-01-01) Facebook runs therefore call wait_until_awake.py first: they
#   stay in its loop until the Mac has been awake and online for a whole
#   minute (in practice: until the lid is opened), then start. It opens no
#   page, and after 3 hours awake without internet the run goes ahead anyway.
#   X then gives accounts it could not read one more try; the two LinkedIn
#   runs take turns (.linkedin_run.flock in their repo), and so do the two
#   Facebook ones (.run_all.flock), the light one first. The pipeline jobs
#   need none of this: they pick up where they were when the Mac wakes.
#   Tests: python3 -m unittest tests.test_wait_until_awake, and `npm test` in
#   the three scraper repos.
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
