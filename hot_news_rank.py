"""
Groups Hot News articles into events and ranks them by heat for one time
window - the logic behind the Hot News tab's card order.

Event = the same story across outlets (same company + same thing, same
policy, same deal). English articles are grouped by TF-IDF similarity of
headline + lede (stemmed, synonyms folded) within a 72-hour span; Naver company reports on the same
company on the same day are one event (several brokers on SK hynix the same
morning = one story); Naver industry reports stand alone (Korean text can't
be compared with English headlines without a translation step).

Heat (the sort order), following the 晨報's rule "more sources, closer to
semiconductors / AI hardware, newer = higher":
  10 per distinct outlet covering it (within the window + 48h before;
     Naver research counts as one outlet however many brokers wrote)
  + 3 per extra news article beyond one per outlet (follow-ups)
  + 2 per extra broker on a Naver story, capped at 8 (after earnings a dozen
     brokers publish on the same company the same morning - counting each as
     an outlet buried every news story under Korean broker notes)
  + 2 per extra source page listing it (e.g. Tom's Semis + Tom's News)
  + relevance 0-10 (hot_news_classify.relevance, best member)
  + up to 5 for recency inside the window
  + up to 5 for Naver read counts (500 reads = 1 point)
"""
import re
from datetime import datetime, timedelta

from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer

LINK_SPAN = timedelta(hours=72)        # an event's articles all fall within 72h of its first
CONTEXT_BEFORE = timedelta(hours=48)   # earlier coverage shown as 較早
# Mean cosine similarity to an event's articles needed to join it. Tuned on
# 2026-11/12 data: 0.22 merged unrelated stories, 0.30 split the same story.
SIMILARITY_THRESHOLD = 0.24
MIN_RELEVANCE_SINGLE_OUTLET = 2
HEAT_PER_OUTLET = 10
HEAT_PER_EXTRA_ARTICLE = 3
HEAT_PER_EXTRA_PAGE = 2
HEAT_PER_EXTRA_BROKER = 2
MAX_BROKER_BONUS = 8
MAX_RECENCY_BONUS = 5
NAVER_READS_PER_POINT = 500
MAX_NAVER_READS_BONUS = 5


def ts(article):
    return datetime.fromisoformat(article['published_utc'])


# Headlines paraphrase heavily ("names compliance chief" / "better comply
# with export controls"), so words that mean the same thing in this beat are
# folded into one token before comparing.
SYNONYMS = {
    'congress': 'congress congressional lawmakers lawmaker senate senators senator capitol testimony '
                'testify testifies testified hearing hearings subpoena subpoenas washington',
    'complianc': 'comply complies compliance compliant oversight supervision supervise supervising '
                 'governance safeguards safeguard',
    'smuggl': 'smuggling smuggle smuggled smugglers diversion diverted diverting loophole loopholes',
    'export': 'export exports exporting exported',
    'chief': 'ceo chief boss executive executives',
    'china': 'china chinese beijing',
    'korea': 'korea korean koreans seoul',
    'japan': 'japan japanese tokyo',
    'taiwan': 'taiwan taiwanese taipei',
    'huang': 'huang jensen',
    'chip': 'chip chips semiconductor semiconductors chipmaker chipmakers',
    'datacenter': 'datacenter datacenters',
    'tariff': 'tariff tariffs',
}
_CANON = {w: k for k, words in SYNONYMS.items() for w in words.split()}
_STOP = set(ENGLISH_STOP_WORDS) | {'says', 'said', 'new', 'year', 'years', 'week', 'could', 'may', 'will',
                                   'just', 'amid', 'plans', 'set', 'big', 'like', 'make', 'makes'}
_SUFFIXES = ('ings', 'ing', 'ied', 'ies', 'ed', 'es', 's', 'ments', 'ment', 'ations', 'ation')
_TOKEN = re.compile(r"[a-z0-9][a-z0-9\-.]*[a-z0-9]|[a-z0-9]")


def _stem(word):
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[:-len(suffix)]
    return word


def analyze(text):
    """Tokenizer for headline matching: lowercase, drop stop words, fold
    synonyms, strip common English suffixes."""
    text = text.lower().replace('\u2019', "'").replace("'s ", ' ')
    out = []
    for tok in _TOKEN.findall(text):
        tok = tok.strip('.-')
        if tok in ('u.s', 'u.s.', 'us'):
            tok = 'usa'
        if len(tok) < 2 or tok in _STOP:
            continue
        out.append(_CANON.get(tok) or _stem(tok))
    return out


def _english_events(articles):
    if not articles:
        return []
    texts = [f"{a['title']} {a['title']} {a.get('summary', '')}" for a in articles]
    matrix = TfidfVectorizer(analyzer=analyze, sublinear_tf=True).fit_transform(texts)
    order = sorted(range(len(articles)), key=lambda i: (articles[i]['published_utc'], articles[i]['url']))
    events = []  # each: {'members': [idx], 'sum': sparse row (sum of member vectors), 'first': dt}
    for i in order:
        when = ts(articles[i])
        row = matrix[i]
        best, best_sim = None, SIMILARITY_THRESHOLD
        for ev in events:
            if when - ev['first'] > LINK_SPAN:
                continue
            # rows are L2-normalised, so row . sum / n = mean cosine to the members
            sim = row.multiply(ev['sum']).sum() / len(ev['members'])
            if sim >= best_sim:
                best, best_sim = ev, sim
        if best is None:
            events.append({'members': [i], 'sum': row.copy(), 'first': when})
        else:
            best['members'].append(i)
            best['sum'] = best['sum'] + row
    return [[articles[i]['url'] for i in ev['members']] for ev in events]


def _naver_events(articles):
    groups = {}
    for a in articles:
        extra = a.get('extra') or {}
        if extra.get('item'):
            key = ('company', extra['item'], extra.get('write_date'))
        else:
            key = ('single', a['url'])
        groups.setdefault(key, []).append(a['url'])
    return list(groups.values())


def build_events(articles):
    """articles: list of stored article dicts -> list of events, each a list
    of member urls. Deterministic for the same input."""
    english = [a for a in articles if a.get('lang') != 'ko']
    korean = [a for a in articles if a.get('lang') == 'ko']
    return _english_events(english) + _naver_events(korean)


def score_event(members, window_start, window_end):
    """members: article dicts of one event. Returns None when the event has
    nothing inside the window, else a dict of heat inputs + context members."""
    in_window = [a for a in members if window_start <= ts(a) <= window_end]
    if not in_window:
        return None
    context = [a for a in members if window_start - CONTEXT_BEFORE <= ts(a) <= window_end]
    news = [a for a in context if a.get('lang') != 'ko']
    naver = [a for a in context if a.get('lang') == 'ko']
    news_outlets = {a['outlet'] for a in news}
    n_outlets = len(news_outlets) + (1 if naver else 0)
    brokers = {(a.get('extra') or {}).get('broker') or a['url'] for a in naver}
    pages = {p for a in news for p in a.get('pages', [a.get('page')])}
    best_relevance = max(a.get('relevance', 0) for a in context)
    if n_outlets < 2 and len(brokers) < 2 and best_relevance < MIN_RELEVANCE_SINGLE_OUTLET:
        return None
    latest = max(ts(a) for a in in_window)
    span = (window_end - window_start).total_seconds() or 1
    recency = MAX_RECENCY_BONUS * max(0.0, (latest - window_start).total_seconds()) / span
    reads = sum((a.get('extra') or {}).get('read_count', 0) for a in naver)
    heat = (HEAT_PER_OUTLET * n_outlets
            + HEAT_PER_EXTRA_ARTICLE * max(0, len(news) - len(news_outlets))
            + min(MAX_BROKER_BONUS, HEAT_PER_EXTRA_BROKER * max(0, len(brokers) - 1))
            + HEAT_PER_EXTRA_PAGE * max(0, len(pages) - len(news_outlets))
            + best_relevance
            + recency
            + min(MAX_NAVER_READS_BONUS, reads / NAVER_READS_PER_POINT))
    return {
        'heat': round(heat, 1),
        'in_window': in_window,
        'context': sorted(context, key=lambda a: (a['published_utc'], a['url']), reverse=True),
        'outlets': sorted({a['outlet'] for a in context}),
        'n_outlets': n_outlets,
        'n_brokers': len(brokers),
        'latest': latest,
        'relevance': best_relevance,
    }


def representative(scored):
    """The article whose headline/lede stands for the event: most relevant
    in-window member, then the one listed on most pages, then the newest."""
    return max(scored['in_window'], key=lambda a: (a.get('relevance', 0), len(a.get('pages', [])),
                                                   bool(a.get('summary')), a['published_utc'], a['url']))


def rank_window(events, articles_by_url, window_start, window_end, limit):
    """-> list of (event_urls, scored) sorted by heat, at most `limit`."""
    ranked = []
    for urls in events:
        members = [articles_by_url[u] for u in urls if u in articles_by_url]
        scored = score_event(members, window_start, window_end)
        if scored:
            ranked.append((urls, scored))
    ranked.sort(key=lambda pair: (pair[1]['heat'], pair[1]['latest'], pair[0][0]), reverse=True)
    return ranked[:limit]
