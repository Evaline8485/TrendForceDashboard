"""
Hot News - the tab that replaced Topic Gaps (2026-12-01).

Finds the hottest tech / semiconductor stories inside each of the
dashboard's time ranges (1h / 4h / 8h / 1d / 1w / 1mo / 1q) from 13 source
pages (hot_news_sources.SOURCES: Naver research, Nikkei Asia, CNBC, The
Register, Tom's Hardware, KED Global, FT). Presentation follows the
科技半導體新聞晨報: one card per event with a Chinese headline, tags (source
count, latest time, topic, category), every source article, and a summary.

Runs inside every run_pipeline.sh job, right before generate_dashboard.py.
Plain HTTP only - no browser window, no notification on failure (a failed
source shows up in the tab's 來源檢查紀錄 table instead).

Files:
  analysis/hot_news_store.json     every relevant article seen in the last
                                   100 days (+ cached translations, per-source
                                   fetch status) - the accumulating history
                                   that lets Last week / Last quarter fill up
  analysis/hot_news_<range>.json   ranked events per range, read by
                                   generate_dashboard.py; 'topic_ranking' in
                                   it (hot_news_topics.py) is the Topic
                                   ranking at the top of the Rising Trends tab,
                                   'rising_by_source' (hot_news_rising.py) the
                                   per-source table of news related to FR-02's
                                   rising topics, read from fuzzy_trends_<range>.json

Usage:
  python3 hot_news.py                  fetch (unless fetched <30 min ago) + rebuild
  python3 hot_news.py --force          fetch even if fetched recently
  python3 hot_news.py --no-fetch       rebuild from the store only
  python3 hot_news.py --backfill-days 90   one-off: also walk older pages of
                                       Naver / KED / Tom's Semiconductors
"""
import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

import hot_news_classify as classify
import hot_news_rank as rank
import hot_news_rising as rising
import hot_news_sources as sources
import hot_news_topics as topics
import hot_news_translate as translate
from hot_news_render import HOT_NEWS_RANGES
from time_ranges import RANGE_HOURS, RANGE_LABELS, window_dict, taiwan_str

BASE = os.path.dirname(os.path.abspath(__file__))
ANALYSIS_DIR = os.path.join(BASE, 'analysis')
STORE_PATH = os.path.join(ANALYSIS_DIR, 'hot_news_store.json')
OUTPUT_TEMPLATE = os.path.join(ANALYSIS_DIR, 'hot_news_{}.json')

EVENT_LIMIT = {'1h': 10, '4h': 15, '8h': 20, '1d': 20, '1w': 30, '1mo': 30, '1q': 30}
MAX_SOURCES_PER_CARD = 12
RETENTION_DAYS = 100
MIN_FETCH_INTERVAL = timedelta(minutes=30)
COVERAGE_GRACE = timedelta(hours=1)
SUMMARY_MAX_CHARS = 280
TRANSLATE_MAX_REQUESTS = 80
# Per pass of the rising-topic table (Korean headlines to match on, then the
# headlines it shows). ~45 Korean or ~20 English headlines fit one request.
RISING_TRANSLATE_MAX_REQUESTS = 30
KST = sources.KST
TAIWAN_TZ = timezone(timedelta(hours=8))


def now_utc():
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='seconds')


# --- store -------------------------------------------------------------
def empty_store():
    return {'version': 1, 'articles': {}, 'sources': {}, 'first_fetch_utc': None, 'last_fetch_utc': None}


def load_store(path=STORE_PATH):
    """A store that can't be read is set aside (not deleted) and collection
    starts over, rather than failing every run from then on."""
    if not os.path.exists(path):
        return empty_store()
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (ValueError, OSError) as e:
        aside = f"{path}.unreadable-{datetime.now():%Y%m%d%H%M%S}"
        os.replace(path, aside)
        print(f'[hot_news] store unreadable ({e!r}) - moved to {aside}, starting a new one')
        return empty_store()


def write_json_atomic(path, data):
    """Unique temp file in the same directory, then rename over the target:
    readers only ever see a complete file."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or '.', prefix='.hot_news_', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def estimate_naver_time(article, previous_ok_utc, seen_at):
    """Naver gives a date only. If this page was already fetched earlier the
    same KST day, the report appeared between that fetch and now, so the
    first-seen time is a good estimate; otherwise assume the 08:00 KST
    morning release (never later than when we first saw it)."""
    write_date = (article.get('extra') or {}).get('write_date')
    if previous_ok_utc and write_date:
        prev = datetime.fromisoformat(previous_ok_utc)
        if prev.astimezone(KST).strftime('%Y-%m-%d') == write_date and prev < seen_at:
            return iso(seen_at)
    return iso(min(datetime.fromisoformat(article['published_utc']), seen_at))


def merge_articles(store, fetched, seen_at):
    """Adds relevant new articles, updates ones already stored (only when
    something really changed - the store is committed every run, so no
    per-run "last seen" stamps). Returns the number of new articles."""
    articles = store['articles']
    added = 0
    for a in fetched:
        if not classify.is_relevant(a):
            continue
        existing = articles.get(a['url'])
        if existing is None:
            record = dict(a, pages=[a['page']], first_seen_utc=iso(seen_at), relevance=classify.relevance(a))
            record.pop('page', None)
            if a.get('precision') == 'date':
                prev_ok = (store['sources'].get(a['page']) or {}).get('last_ok_utc')
                record['published_utc'] = estimate_naver_time(a, prev_ok, seen_at)
            articles[a['url']] = record
            added += 1
            continue
        if a['page'] not in existing['pages']:
            existing['pages'] = sorted(existing['pages'] + [a['page']])
        if a.get('precision') == 'exact':
            existing['published_utc'] = a['published_utc']
        if a.get('summary') and not existing.get('summary'):
            existing['summary'] = a['summary']
        reads = (a.get('extra') or {}).get('read_count')
        if reads is not None:
            existing.setdefault('extra', {})['read_count'] = max(reads, existing['extra'].get('read_count', 0))
    return added


def prune(store, now):
    cutoff = now - timedelta(days=RETENTION_DAYS)
    store['articles'] = {u: a for u, a in store['articles'].items()
                         if datetime.fromisoformat(a['published_utc']) >= cutoff}


def record_source(store, key, now, ok, count=0, error=None):
    status = store['sources'].setdefault(key, {})
    status['last_attempt_utc'] = iso(now)
    status['last_status'] = 'ok' if ok else 'error'
    status['last_count'] = count
    status['last_error'] = None if ok else str(error)[:300]
    if ok:
        status.setdefault('first_ok_utc', iso(now))
        status['last_ok_utc'] = iso(now)


def note_coverage(status, fetched):
    """How far back this page's history reaches: the oldest item it has ever
    listed (a listing page only shows its latest N items, so anything older
    than that on the first fetch was never seen)."""
    if not fetched:
        return
    oldest = min(a['published_utc'] for a in fetched)
    current = status.get('covered_since_utc')
    status['covered_since_utc'] = oldest if not current or oldest < current else current


# --- fetch -------------------------------------------------------------
def fetch_all(store, now, backfill_days=0):
    session = sources.make_session()
    toms_rss = sources.fetch_toms_rss_times(session)
    total_new, failures = 0, 0
    for src in sources.SOURCES:
        key = src['key']
        try:
            fetched = sources.fetch_source(session, src, toms_rss)
            if not fetched:
                raise ValueError('0 items parsed - page layout or feed format changed?')
            if backfill_days:
                since = now - timedelta(days=backfill_days)
                older = sources.backfill_source(session, src, since)
                if older:
                    fetched += older
                    store['sources'].setdefault(key, {})['backfilled_since_utc'] = iso(since)
        except Exception as e:  # one bad page must not stop the other twelve
            failures += 1
            record_source(store, key, now, ok=False, error=repr(e))
            print(f'[hot_news] {key}: fetch failed - {e!r}')
            continue
        new = merge_articles(store, fetched, now)
        total_new += new
        record_source(store, key, now, ok=True, count=len(fetched))
        note_coverage(store['sources'][key], fetched)
        print(f'[hot_news] {key}: {len(fetched)} listed, {new} new relevant')
    store['last_fetch_utc'] = iso(now)
    store['first_fetch_utc'] = store.get('first_fetch_utc') or iso(now)
    return total_new, failures


# --- translate ---------------------------------------------------------
def translate_missing(store, ranked_by_range):
    """Translate only what the tab will show: every source headline of a
    shown event, its representative's lede, and Naver broker names."""
    wanted = {'en': set(), 'ko': set()}
    summaries = {'en': set(), 'ko': set()}
    brokers = set()
    for ranked in ranked_by_range.values():
        for _, scored in ranked:
            for a in scored['context'][:MAX_SOURCES_PER_CARD]:
                if not a.get('title_zh'):
                    wanted[a.get('lang', 'en')].add(a['title'])
                broker = (a.get('extra') or {}).get('broker')
                if broker and broker not in store.setdefault('broker_zh', {}):
                    brokers.add(broker)
            rep = rank.representative(scored)
            if rep.get('summary') and not rep.get('summary_zh'):
                summaries[rep.get('lang', 'en')].add(_trim(rep['summary']))
    session = sources.make_session()
    done = {}
    for lang in ('en', 'ko'):
        texts = sorted(wanted[lang]) + sorted(summaries[lang])
        if texts:
            done.update(translate.translate_many(session, texts, lang, TRANSLATE_MAX_REQUESTS))
    if brokers:
        store['broker_zh'].update(translate.translate_many(session, sorted(brokers), 'ko', 5))
    for a in store['articles'].values():
        if not a.get('title_zh') and a['title'] in done:
            a['title_zh'] = done[a['title']]
        if a.get('summary') and not a.get('summary_zh') and _trim(a['summary']) in done:
            a['summary_zh'] = done[_trim(a['summary'])]


def translate_titles(store, articles, max_requests):
    """Cache a Chinese headline on each of these articles that lacks one,
    newest article first (a backlog bigger than max_requests is then
    finished by later runs without holding back today's headlines). Does
    nothing if the translator already failed in this run."""
    if translate.stopped():
        return
    wanted = {'en': [], 'ko': []}
    for a in sorted(articles, key=lambda a: a['published_utc'], reverse=True):
        if not a.get('title_zh'):
            wanted[a.get('lang', 'en')].append(a['title'])
    if not any(wanted.values()):
        return
    session = sources.make_session()
    done = {}
    for lang in ('en', 'ko'):
        if wanted[lang]:
            done.update(translate.translate_many(session, list(dict.fromkeys(wanted[lang])), lang, max_requests))
    for a in store['articles'].values():
        if not a.get('title_zh') and a['title'] in done:
            a['title_zh'] = done[a['title']]


def translate_brokers(store, articles):
    """Cache the Chinese name of these articles' Naver brokers."""
    known = store.setdefault('broker_zh', {})
    brokers = {(a.get('extra') or {}).get('broker') for a in articles} - set(known) - {None, ''}
    if brokers and not translate.stopped():
        known.update(translate.translate_many(sources.make_session(), sorted(brokers), 'ko', 5))


def _trim(text):
    return text if len(text) <= SUMMARY_MAX_CHARS else text[:SUMMARY_MAX_CHARS].rsplit(' ', 1)[0] + '…'


# --- outputs -----------------------------------------------------------
def coverage_notes(store, window_start):
    """Ranges that reach back before a page's oldest collected item say so,
    instead of silently looking quieter than they were."""
    late = []
    for src in sources.SOURCES:
        since = (store['sources'].get(src['key']) or {}).get('covered_since_utc')
        if since and datetime.fromisoformat(since) > window_start + COVERAGE_GRACE:
            late.append((datetime.fromisoformat(since), src))
    if not late:
        return []
    if len(late) == len(sources.SOURCES):
        when = taiwan_str(max(d for d, _ in late))
        return [f'目前收集到的資料最早只到 {when}（台灣時間），這個區間較早的部分還沒有資料，之後會逐步補滿。']
    by_outlet = {}
    for since, src in late:
        by_outlet[src['outlet']] = max(since, by_outlet.get(src['outlet'], since))
    listed = '、'.join(f"{outlet}（{since.astimezone(TAIWAN_TZ):%m/%d} 起）"
                      for outlet, since in sorted(by_outlet.items(), key=lambda kv: kv[1]))
    return [f'這些來源的頁面回溯不到這個區間的開頭：{listed}，'
            f'較早的部分只有其他來源的報導，之後會逐步補滿。']


def serialize_event(rank_no, urls, scored, store, window_start):
    rep = rank.representative(scored)
    texts = topics.event_texts(scored)
    summary_src = next((a for a in [rep] + scored['context'] if a.get('summary')), None)
    broker_zh = store.get('broker_zh', {})
    return {
        'rank': rank_no,
        'id': urls[0],
        'title': rep['title'],
        'title_zh': rep.get('title_zh') or '',
        'category': classify.category(texts),
        'topic': topics.event_topic(scored),
        'heat': scored['heat'],
        'n_articles': len(scored['context']),
        'n_outlets': scored['n_outlets'],
        'n_brokers': scored.get('n_brokers', 0),
        'outlets': scored['outlets'],
        'latest_utc': iso(scored['latest']),
        'latest_precision': max(scored['in_window'], key=rank.ts).get('precision', 'exact'),
        'summary': summary_src.get('summary', '') if summary_src else '',
        'summary_zh': (summary_src.get('summary_zh') or '') if summary_src else '',
        'sources': [{
            'url': a['url'],
            'outlet': a['outlet'],
            'pages': [sources.SOURCE_BY_KEY[p]['label'] for p in a.get('pages', []) if p in sources.SOURCE_BY_KEY],
            'title': a['title'],
            'title_zh': a.get('title_zh') or '',
            'published_utc': a['published_utc'],
            'precision': a.get('precision', 'exact'),
            'earlier': datetime.fromisoformat(a['published_utc']) < window_start,
            'broker': (a.get('extra') or {}).get('broker', ''),
            'broker_zh': broker_zh.get((a.get('extra') or {}).get('broker', ''), ''),
        } for a in scored['context'][:MAX_SOURCES_PER_CARD]],
        'more_sources': max(0, len(scored['context']) - MAX_SOURCES_PER_CARD),
    }


def rising_tables(store, windows, analysis_dir):
    """{range: its per-source table of news related to FR-02's rising topics}
    (hot_news_rising.py). A range FR-02 has no file for is left out. The
    table is an extra on a step every pipeline job runs, so nothing in it
    may cost the tab its cards: on any error (FR-01's cluster_topics or
    topic_taxonomy.json unusable, an odd article record, ...) every range
    is left out for this run and the reason is logged."""
    if not analysis_dir:
        return {}
    try:
        return _rising_tables(store, windows, analysis_dir)
    except Exception as e:
        print(f'[hot_news] rising-topic table failed ({e!r}) - the tab is built without it this run')
        return {}


def _rising_tables(store, windows, analysis_dir):
    loaded = {key: rising.load_rising_topics(key, analysis_dir) for key in windows}
    rising_by_range = {key: found for key, found in loaded.items() if found}
    if not rising_by_range:
        return {}
    matchers = rising.taxonomy_matchers({t['code'] for r in rising_by_range.values() for t in r['topics']})
    earliest = min(windows[key][0] for key in rising_by_range)
    articles = [a for a in store['articles'].values() if rank.ts(a) >= earliest]
    # The taxonomy has no Korean keywords: Naver headlines are matched through
    # their Chinese translation, so every one in reach gets translated (once).
    translate_titles(store, [a for a in articles if a.get('lang') == 'ko'], RISING_TRANSLATE_MAX_REQUESTS)
    hits = rising.keyword_hits(articles, matchers)
    source_keys = [src['key'] for src in sources.SOURCES]
    picks = {key: rising.pick_by_source(articles, hits, source_keys, *windows[key], found['topics'])
             for key, found in rising_by_range.items()}
    shown = [a for by_source in picks.values() for row in by_source.values() for a, _ in row['articles']]
    translate_titles(store, shown, RISING_TRANSLATE_MAX_REQUESTS)
    translate_brokers(store, shown)
    broker_zh = store.get('broker_zh', {})
    return {key: rising.build_table(rising_by_range[key], picks[key], sources.SOURCES, broker_zh) for key in picks}


def source_check(store, ranked, window_start, window_end):
    used_urls = {a['url'] for _, scored in ranked for a in scored['in_window']}
    rows = []
    for src in sources.SOURCES:
        key = src['key']
        in_window = [a for a in store['articles'].values()
                     if key in a.get('pages', []) and window_start <= rank.ts(a) <= window_end]
        status = store['sources'].get(key) or {}
        rows.append({
            'key': key, 'label': src['label'], 'url': src['url'],
            'in_window': len(in_window),
            'used': sum(1 for a in in_window if a['url'] in used_urls),
            'last_status': status.get('last_status', 'never'),
            'last_ok_utc': status.get('last_ok_utc'),
            'last_error': status.get('last_error'),
        })
    return rows


def build_outputs(store, now, analysis_dir=None):
    """analysis_dir: where FR-02's fuzzy_trends_<range>.json live; without
    it the outputs carry no rising-topic table ('rising_by_source': None)."""
    translate.reset_stopped()
    articles = list(store['articles'].values())
    by_url = {a['url']: a for a in articles}
    events = rank.build_events(articles)
    anchor = datetime.fromisoformat(store['last_fetch_utc']) if store.get('last_fetch_utc') else now
    ranked_by_range, topic_ranking_by_range, windows = {}, {}, {}
    for key in HOT_NEWS_RANGES:
        start = anchor - timedelta(hours=RANGE_HOURS[key])
        windows[key] = (start, anchor)
        # Every event in the window (limit None): the Topic ranking counts all
        # of them, the tab's cards are the hottest EVENT_LIMIT of the same list.
        in_window = rank.rank_window(events, by_url, start, anchor, None)
        topic_ranking_by_range[key] = topics.rank_topics(in_window)
        ranked_by_range[key] = in_window[:EVENT_LIMIT[key]]
    translate_missing(store, ranked_by_range)
    rising_by_range = rising_tables(store, windows, analysis_dir)
    outputs = {}
    for key, ranked in ranked_by_range.items():
        start, end = windows[key]
        outputs[key] = {
            'range': key,
            'label': RANGE_LABELS[key],
            'window': window_dict(start, end),
            'last_fetch_utc': store.get('last_fetch_utc'),
            'generated_utc': iso(now),
            'coverage_notes': coverage_notes(store, start),
            'events': [serialize_event(i + 1, urls, scored, store, start) for i, (urls, scored) in enumerate(ranked)],
            'topic_ranking': topic_ranking_by_range[key],
            'rising_by_source': rising_by_range.get(key),
            'source_check': source_check(store, ranked, start, end),
        }
    return outputs


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    parser.add_argument('--force', action='store_true', help='fetch even if fetched <30 min ago')
    parser.add_argument('--no-fetch', action='store_true', help='rebuild outputs from the store only')
    parser.add_argument('--backfill-days', type=int, default=0)
    args = parser.parse_args(argv)

    os.makedirs(ANALYSIS_DIR, exist_ok=True)
    now = now_utc()
    store = load_store()
    last = store.get('last_fetch_utc')
    recent = last and now - datetime.fromisoformat(last) < MIN_FETCH_INTERVAL
    failures = 0
    if args.no_fetch:
        print('[hot_news] --no-fetch: rebuilding from the store')
    elif recent and not args.force and not args.backfill_days:
        print(f'[hot_news] fetched at {last} (<30 min ago) - reusing it')
    else:
        added, failures = fetch_all(store, now, args.backfill_days)
        print(f'[hot_news] {added} new relevant articles, {failures} source(s) failed')
    prune(store, now)
    write_json_atomic(STORE_PATH, store)  # keep this run's fetch even if ranking below fails
    outputs = build_outputs(store, now, ANALYSIS_DIR)
    write_json_atomic(STORE_PATH, store)  # + cached translations
    for key, data in outputs.items():
        write_json_atomic(OUTPUT_TEMPLATE.format(key), data)
        print(f"[hot_news] {key}: {len(data['events'])} events")
    return 1 if failures == len(sources.SOURCES) else 0


if __name__ == '__main__':
    sys.exit(main())
