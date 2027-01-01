"""
Who names TrendForce on X and LinkedIn (2026-12-29): gets the collected
posts ready for the Sentiment tab's "Topic x time heatmap" panel.

The posts come from two searches in the sibling scraper repos
(TrendforceTwitterScraper/scrape_mentions.js and TrendforceLinkedinScraper/
scrape_mentions_linkedin.js), which look through the whole platform the way
X Video Ranking's discovery search does - not only through the accounts we
track. sync_data.sh copies their files to mentions_data/. The tracked
accounts' own older posts that name us are added from csv/, since the
searches only started on 2026-12-28. Facebook is left out (user's choice).

Writes mentions_data/scored.json: every post with its tone and Topics, plus
when each platform was last searched and which stretches of time were read
completely. mentions_data/ is in .gitignore - these are other people's
posts, and this repo is public. Only what mentions_view.py puts on the page
gets published: names, links and short excerpts.

Runs before generate_dashboard.py in every job. Reading a Chinese post's tone
takes about 50 ms and finding a long post's Topics 4 ms, so a post that is
unchanged since the last run keeps what it had then. If this script fails, the
page keeps showing the last scored.json.
"""
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

from cluster_topics import (OWN_HANDLES, build_topic_matchers, classify_post_topics, clean_text,
                            load_posts, load_topic_taxonomy)
from time_ranges import parse_ts

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, 'mentions_data')
SOURCES = {'X': 'x.json', 'LinkedIn': 'linkedin.json'}
SCORED_FILE = os.path.join(DATA_DIR, 'scored.json')
KEEP_DAYS = 100  # the widest time range is 90 days

# Same names as NAME_PATTERNS in the scrapers' mentions_store.js.
NAME_RE = re.compile(r'trendforce|集邦|트렌드\s?포스|トレンド・?フォース|\b(?-i:Trend Force)\b', re.IGNORECASE)

# Our LinkedIn pages are left out by the scraper, X's by its search; this is
# for accounts_config.json's own accounts, should one be added there.
OWN = {h.lower() for h in OWN_HANDLES}

# The tone word lists only know English and Chinese (text_analysis.py). These
# little words are at least 2% of the words in all but 4 of 169 posts that X
# had labelled English. Left out on purpose: an, in, on, as, was... - French,
# German and Portuguese have those too.
ENGLISH_WORDS = frozenset('the of and to is for with that are by from this have be but its their'.split())
MIN_ENGLISH_SHARE = 0.02
SAME_POST = timedelta(minutes=5)

# What a tone and a Topic depend on: change one of these and every post is read again.
RULE_FILES = ('mentions.py', 'text_analysis.py', 'nlp_sentiment.py', 'cluster_topics.py', 'topic_taxonomy.json', 'jieba_userdict.txt')

_LATIN = re.compile(r'[A-Za-z]')
_HAN = re.compile(r'[\u4e00-\u9fff]')
_KANA_HANGUL = re.compile(r'[\u3040-\u30ff\uac00-\ud7af]')
_WORD = re.compile(r"[a-z']+")
_LINK = re.compile(r'https?://\S+')


def tone_language(post):
    """'en', 'zh', or None when the tone word lists can't read the post.

    X says which language a post is in; a post it shows translated is in
    English here. LinkedIn and X Articles say nothing, so go by the letters."""
    lang = post.get('lang') or ''
    if lang:
        return 'en' if lang == 'en' else 'zh' if lang.startswith('zh') else None
    if post.get('translated_from'):
        return 'en'
    text = _LINK.sub(' ', post.get('text') or '')
    han, latin = len(_HAN.findall(text)), len(_LATIN.findall(text))
    if len(_KANA_HANGUL.findall(text)) > (han + latin) * 0.05:
        return None
    if han > latin / 4:  # a Chinese post's company and product names are in Latin letters
        return 'zh'
    words = _WORD.findall(text.lower())
    share = sum(w in ENGLISH_WORDS for w in words) / len(words) if words else 0
    return 'en' if share >= MIN_ENGLISH_SHARE else None


def usable(post):
    """Whether a collected post has what the rest of the way needs: one odd
    post must not stop the whole list."""
    if not isinstance(post, dict) or not all(isinstance(post.get(k), str) for k in ('url', 'posted_at', 'author', 'text')):
        return False
    at = parse_ts(post['posted_at'])
    return at is not None and at.tzinfo is not None


def read_source(path, platform):
    """The scraper's file, or an empty one if that search has never run. A
    file that can't be read raises: better yesterday's list than half of one."""
    if not os.path.exists(path):
        return {'platform': platform, 'last_checked': None, 'coverage': [], 'posts': []}
    with open(path, encoding='utf-8') as f:
        store = json.load(f)
    if not isinstance(store, dict) or not isinstance(store.get('posts'), list):
        raise ValueError(f'{path} is not a mentions file')
    posts = [p for p in store['posts'] if usable(p)]
    if len(posts) < len(store['posts']):
        print(f"[WARN] mentions: left out {len(store['posts']) - len(posts)} {platform} post(s) without a time, link, author or text")
    return {**store, 'posts': posts}


def tracked_mentions(posts, keep_from):
    """The accounts we track, when they name us - in the shape of a collected post."""
    found = []
    for p in posts:
        ts = parse_ts(p.get('timestamp'))
        if (p['platform'] not in SOURCES or p['handle'].lower() in OWN or not p.get('url')
                or not ts or not ts.tzinfo or ts < keep_from or not NAME_RE.search(p.get('raw_text') or '')):
            continue
        on_x = p['platform'] == 'X'
        found.append({
            'platform': p['platform'],
            'url': p['url'],
            'posted_at': ts.astimezone(timezone.utc).isoformat(),
            'author': p['handle'],
            'handle': p['handle'] if on_x else '',
            'author_url': f"https://x.com/{p['handle']}" if on_x else '',
            'text': p['raw_text'],
            'lang': '',
            'translated_from': '',
            'how': 'text',
            'likes': p.get('likes') or 0,
            'reposts': max((p.get('interaction') or 0) - (p.get('likes') or 0) - (p.get('replies') or 0), 0),
            'comments': p.get('replies') or 0,
        })
    return found


def _post_id(url):
    return re.split(r'[?#]', url or '')[0].rstrip('/').rsplit('/', 1)[-1]


def add_tracked(collected, tracked):
    """collected plus the tracked posts the searches did not find. A post in
    both keeps the collected version (it has the author's name) with the
    higher counts. LinkedIn gives one post several ids, so a post with the
    same opening words within five minutes counts as the same one."""
    by_id = {(p['platform'], _post_id(p['url'])): p for p in collected}
    for t in tracked:
        key = (t['platform'], _post_id(t['url']))
        if key not in by_id and t['platform'] == 'LinkedIn':
            at = parse_ts(t['posted_at'])
            key = next((k for k, p in by_id.items() if k[0] == 'LinkedIn' and p['text'][:40] == t['text'][:40]
                        and abs(parse_ts(p['posted_at']) - at) <= SAME_POST), key)
        have = by_id.get(key)
        by_id[key] = t if have is None else {**have, **{c: max(have.get(c) or 0, t[c]) for c in ('likes', 'reposts', 'comments')}}
    return list(by_id.values())


def rules_id():
    digest = hashlib.sha256()
    for name in RULE_FILES:
        with open(os.path.join(BASE, name), 'rb') as f:
            digest.update(f.read())
    return digest.hexdigest()


def read_known(path, rules):
    """{link: post} from the last run, if it went by the same rules."""
    try:
        with open(path, encoding='utf-8') as f:
            last = json.load(f)
        return {p['url']: p for p in last['posts']} if last.get('rules') == rules else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'[WARN] mentions: last run\'s results could not be read ({exc!r}) - reading every post again')
        return {}


def score_post(post, known, score, classify):
    """Adds 'tone' (positive / neutral / negative, None if it can't be read)
    and 'topics' (codes). A post that only has a headline or a reply to go by
    is scored on that."""
    before = known.get(post['url'])
    if before and all(before.get(k) == post.get(k) for k in ('text', 'lang', 'translated_from')):
        return {**post, 'tone': before['tone'], 'topics': before['topics']}
    return {**post,
            'tone': score(clean_text(post['text'])) if tone_language(post) else None,
            'topics': classify(post['text'])}


def build(sources, tracked, score, classify, now, known=None):
    keep_from = now - timedelta(days=KEEP_DAYS)
    collected = [{**p, 'platform': platform} for platform, store in sources.items() for p in store['posts']
                 if (p.get('handle') or '').lower() not in OWN]
    posts = [p for p in add_tracked(collected, tracked) if parse_ts(p['posted_at']) >= keep_from]
    return {
        'generated_at': now.isoformat(),
        'platforms': {platform: {'last_checked': store.get('last_checked'), 'coverage': store.get('coverage') or []}
                      for platform, store in sources.items()},
        'posts': sorted((score_post(p, known or {}, score, classify) for p in posts),
                        key=lambda p: parse_ts(p['posted_at']), reverse=True),
    }


def write_json(path, value):
    """errors='replace': half an emoji in one post must not stop the whole list."""
    tmp = f'{path}.tmp.{os.getpid()}'
    with open(tmp, 'w', encoding='utf-8', errors='replace') as f:
        json.dump(value, f, ensure_ascii=False)
    os.replace(tmp, path)


def tone_of(text):
    from nlp_sentiment import score_sentiment  # slow to load, so only once there is a new post
    return score_sentiment(text)[0]


def main():
    sources = {platform: read_source(os.path.join(DATA_DIR, name), platform) for platform, name in SOURCES.items()}
    if not any(store['posts'] for store in sources.values()):
        print('mentions: no collected posts yet (mentions_data/ is empty) - nothing to do')
        return 0
    now = datetime.now(timezone.utc)
    rules = rules_id()
    matchers = build_topic_matchers(load_topic_taxonomy())
    scored = build(sources, tracked_mentions(load_posts(), now - timedelta(days=KEEP_DAYS)), tone_of,
                   lambda text: classify_post_topics(text, matchers), now, read_known(SCORED_FILE, rules))
    write_json(SCORED_FILE, {**scored, 'rules': rules})
    per_platform = {platform: sum(p['platform'] == platform for p in scored['posts']) for platform in SOURCES}
    print(f'mentions: {per_platform} posts name TrendForce, {sum(p["tone"] is None for p in scored["posts"])} without a tone')
    return 0


if __name__ == '__main__':
    sys.exit(main())
