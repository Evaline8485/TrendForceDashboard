"""
For each Hot News source page: the (up to) five articles in a time range
that are related to that range's rising topics - the table between the Hot
News cards and 來源檢查紀錄, added 2026-12-09.

Rising topics are FR-02's (fuzzy_trend.py -> analysis/fuzzy_trends_<range>.json):
every topic in any platform's top rising list, with its best rising score.
An article is related to a rising topic when one of the topic's taxonomy
keywords (topic_taxonomy.json, matched by cluster_topics' own matchers - the
rule FR-01/02/03 apply to posts) appears in its headline or lede, in the
original or in the cached Chinese translation. The matched keyword is kept
and shown, so every row can be checked by eye.

Per source page the related articles are ordered by the best rising score
among their topics, then by how many rising topics they match, then newest
first. Several pages of one site overlap (The Register｜綜合 contains
｜Storage), so a page first lists related articles no other page has listed
yet - narrower pages, those with fewer articles in the window, choose first -
and repeats one only when it has fewer than five others. Every page
therefore shows min(5, its related articles). The choice is greedy, page by
page, so repeats are kept low, not provably minimal.

hot_news.py runs before fuzzy_trend.py inside a pipeline job, so the rising
topics read here are the ones the previous job wrote; the table states
which range and computation time it used.
"""
import json
import os
import re
from datetime import datetime, timedelta

from time_ranges import RANGE_HOURS, RANGE_LABELS

PER_SOURCE = 5
MAX_TOPIC_TAGS = 2
# A range uses its own FR-02 file, the one the Rising Trends tab shows for it
# (that tab offers Last hour and Last month too since 2026-12-09). But FR-02
# skips a range with too few posts and leaves its previous file in place -
# Last hour most runs - and 'scan' jobs refresh only 4h. So these two ranges
# borrow the next longer one when their own file is missing or was computed
# more than their own length before it (a "last hour" from this morning says
# nothing about this hour's news); the table says which range it used.
BORROW_FROM = {'1h': '4h', '1mo': '1q'}

_CJK = '一-鿿'
# The translator writes "SK 海力士" / "AI 伺服器"; the taxonomy keywords are
# "SK海力士" / "AI伺服器". Drop the space between Latin/digits and Chinese.
_GLUE = re.compile(rf'(?<=[A-Za-z0-9%])\s+(?=[{_CJK}])|(?<=[{_CJK}])\s+(?=[A-Za-z0-9])')


def load_rising_topics(range_key, analysis_dir):
    """FR-02's rising topics for a Hot News range, best score first:
    {'range': the FR-02 range used, 'generated_at', 'topics': [{'code', 'label', 'score'}]}
    The range's own file, unless it is missing or left behind and the
    range may borrow (BORROW_FROM); None when nothing usable can be read."""
    own = _read_rising_topics(range_key, analysis_dir)
    lender = BORROW_FROM.get(range_key)
    borrowed = _read_rising_topics(lender, analysis_dir) if lender else None
    if own and not (borrowed and _left_behind(own, borrowed, RANGE_HOURS[range_key])):
        return own
    return borrowed or own


def _left_behind(own, other, range_hours):
    """True when `own` was computed more than its own window length before
    `other`. Unknown or incomparable times count as not left behind."""
    try:
        gap = datetime.fromisoformat(other['generated_at']) - datetime.fromisoformat(own['generated_at'])
    except (TypeError, ValueError):
        return False
    return gap > timedelta(hours=range_hours)


def _read_rising_topics(rising_range, analysis_dir):
    path = os.path.join(analysis_dir, f'fuzzy_trends_{rising_range}.json')
    best = {}
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        for platform in data['platforms'].values():
            for t in platform.get('top_rising_topics', []):
                code, score = t['topic_id'], float(t['rising_score'])
                if code not in best or score > best[code]['score']:
                    best[code] = {'code': code, 'label': t['label'], 'score': score}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if not best:
        return None
    return {'range': rising_range, 'generated_at': data.get('generated_at'),
            'topics': sorted(best.values(), key=lambda t: (-t['score'], t['code']))}


def taxonomy_matchers(codes):
    """{topic code: compiled keyword regex} for these codes. Imported here,
    not at the top: cluster_topics pulls in sklearn/numpy/wordfreq, and the
    Hot News tab must still build if that import ever breaks."""
    from cluster_topics import build_topic_matchers, load_topic_taxonomy
    matchers = build_topic_matchers(load_topic_taxonomy())
    return {code: matchers[code] for code in codes if code in matchers}


def match_text(article):
    """Headline + lede, original and translated (translation de-spaced)."""
    zh = _GLUE.sub('', f"{article.get('title_zh') or ''} {article.get('summary_zh') or ''}")
    return f"{article.get('title', '')} {article.get('summary', '')} {zh}"


def keyword_hits(articles, matchers):
    """{url: {topic code: the keyword found}} for every article that hits at
    least one topic."""
    hits = {}
    for a in articles:
        text = match_text(a)
        found = {code: m.group(0) for code, m in ((code, rx.search(text)) for code, rx in matchers.items()) if m}
        if found:
            hits[a['url']] = found
    return hits


def _ts(article):
    return datetime.fromisoformat(article['published_utc'])


def pick_by_source(articles, hits, source_keys, window_start, window_end, topics, per_source=PER_SOURCE):
    """-> {source key: {'n_related': related articles on that page in the
    window, 'articles': [(article, [{'code', 'label', 'score', 'keyword'}])]}}
    for every key in source_keys, in that order."""
    by_code = {t['code']: t for t in topics}
    in_window = [a for a in articles if window_start <= _ts(a) <= window_end]
    related = {}
    for a in in_window:
        tags = sorted(({'code': code, 'label': by_code[code]['label'], 'score': by_code[code]['score'],
                        'keyword': keyword}
                       for code, keyword in hits.get(a['url'], {}).items() if code in by_code),
                      key=lambda t: (-t['score'], t['code']))
        if tags:
            related[a['url']] = tags
    by_page = {key: [a for a in in_window if key in a.get('pages', [])] for key in source_keys}

    def order(a):
        tags = related[a['url']]
        return (-tags[0]['score'], -len(tags), -_ts(a).timestamp(), a['url'])

    taken, picks = set(), {}
    narrow_first = sorted(source_keys, key=lambda key: (len(by_page[key]), source_keys.index(key)))
    for key in narrow_first:
        candidates = sorted((a for a in by_page[key] if a['url'] in related), key=order)
        fresh = [a for a in candidates if a['url'] not in taken][:per_source]
        repeats = [a for a in candidates if a['url'] in taken][:per_source - len(fresh)]
        chosen = sorted(fresh + repeats, key=order)
        taken.update(a['url'] for a in chosen)
        picks[key] = {'n_related': len(candidates), 'articles': [(a, related[a['url']]) for a in chosen]}
    return {key: picks[key] for key in source_keys}


def _article_row(article, tags, broker_zh):
    broker = (article.get('extra') or {}).get('broker', '')
    return {
        'url': article['url'],
        'title': article['title'],
        'title_zh': article.get('title_zh') or '',
        'published_utc': article['published_utc'],
        'precision': article.get('precision', 'exact'),
        'broker': broker,
        'broker_zh': broker_zh.get(broker, ''),
        'topics': [{'code': t['code'], 'label': t['label'], 'keyword': t['keyword']} for t in tags[:MAX_TOPIC_TAGS]],
    }


def build_table(rising_topics, picks, source_list, broker_zh):
    """JSON for one range: the rising topics used and, per source page (in
    source_list order), its picked articles."""
    return {
        'rising_range': rising_topics['range'],
        'rising_label': RANGE_LABELS.get(rising_topics['range'], rising_topics['range']),
        'rising_generated_at': rising_topics.get('generated_at'),
        'topics': rising_topics['topics'],
        'sources': [{
            'key': src['key'],
            'label': src['label'],
            'url': src['url'],
            'n_related': picks[src['key']]['n_related'],
            'articles': [_article_row(a, tags, broker_zh) for a, tags in picks[src['key']]['articles']],
        } for src in source_list],
    }
