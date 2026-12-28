"""
FR-06 Daily Executive Summaries.

Generates a concise zh-TW key-point summary per analysis item, drawing on
Hot News (hot_news.py - replaced FR-01 topic gaps on 2026-12-01), FR-02
(rising topics/KOLs), and FR-03 (sentiment
temperature/shifts, engagement highlights). Each summary is templated from
the underlying numbers rather than free-form generated text, so it stays
factual and reproducible; FR-04's manual review layer spot-checks the
result (see manual_review.py's 'summary' record type).

Length constraint: 100-170 characters (counted as Python string length,
i.e. one count per character including any English terms embedded in the
zh-TW text; raised from the original 80-120 on 2026-08-13 to make room
for a concrete observation+suggestion clause per item - naming a specific
account/topic to act on, not just a generic "建議持續追蹤"). build_summary()
assembles short factual clauses one at a time and stops before the next
clause would exceed the max, then pads with a final factual monitoring
note if still under the minimum.

Each summary also carries its clauses as 'points' (2026-12-28): the Daily
Summaries cards show them as bullets. A Hot News item's ref also keeps the
coverage clause ('coverage') and the story's sources ('sources'), so its
card can link every source from the "N 篇來源" label instead of naming the
outlets in a bullet.

Coverage (one summary per item, per SRS 4.6):
  - hot_news         top N Hot News stories of the last 24 hours
  - rising_topic     top N FR-02 rising topics across platforms
  - sentiment        one daily sentiment-temperature-and-shift summary
  - engagement       top N highest-engagement topics of the day

The topics the last two name are FR-01's fixed taxonomy (2026-12-28), not
the K-Means clusters of FR-03's own dashboard - see taxonomy_topics().

Output: analysis/daily_summaries.json
"""
import json
import os
from datetime import datetime, timedelta, timezone

import cluster_topics
import nlp_sentiment

BASE = os.path.dirname(__file__)
HOT_NEWS_FILE = os.path.join(BASE, 'analysis', 'hot_news_1d.json')
FUZZY_TRENDS_FILE = os.path.join(BASE, 'analysis', 'fuzzy_trends.json')
OUT_FILE = os.path.join(BASE, 'analysis', 'daily_summaries.json')

MIN_LEN, MAX_LEN = 100, 170
TOP_N_HOT_NEWS = 5
TAIWAN_TZ = timezone(timedelta(hours=8))
TOP_N_RISING = 5
TOP_N_ENGAGEMENT = 3

CLOSING_NOTES = [
    "建議持續追蹤後續發展, 適時調整報導與互動策略。",
    "建議納入每日監測重點, 觀察後續數據變化。",
    "建議提前規劃因應方案, 掌握議題主導權。",
]


# What a Daily Summaries card's source menu needs of each Hot News source.
MENU_SOURCE_FIELDS = ('title', 'title_zh', 'url', 'outlet', 'broker', 'broker_zh', 'published_utc', 'precision')


def compose_summary(clauses, closing_idx=0):
    """(text, points). text: the clauses joined with '。' up to MAX_LEN,
    padded with a closing note if still under MIN_LEN once all clauses are
    used. points: the clauses that made it into text, in order, plus the
    note when one was added, each without its '。'. Unlike text, a point is
    never cut at MAX_LEN."""
    text, points = '', []
    for clause in clauses:
        candidate = text + clause + '。'
        if len(candidate) > MAX_LEN and text:
            continue  # this clause doesn't fit; a later, shorter one might
        text = candidate
        points.append(clause)
    if len(text) < MIN_LEN:
        note = CLOSING_NOTES[closing_idx % len(CLOSING_NOTES)]
        candidate = text + note
        text = candidate[:MAX_LEN] if len(candidate) > MAX_LEN else candidate
        points.append(note.rstrip('。'))
    if len(text) > MAX_LEN:
        text = text[:MAX_LEN]
    return text, points


def build_summary(clauses, closing_idx=0):
    """Just the text of compose_summary()."""
    return compose_summary(clauses, closing_idx)[0]


def menu_source(src):
    return {k: src[k] for k in MENU_SOURCE_FIELDS if src.get(k)}


def fmt_int(n):
    return f"{n:,}"


def summarize_hot_news():
    """Top Hot News stories of the last 24 hours (hot_news.py's '1d' range,
    already ranked by heat). Replaced the FR-01 topic-gap items on
    2026-12-01 together with the Topic Gaps tab itself."""
    if not os.path.exists(HOT_NEWS_FILE):
        return []
    with open(HOT_NEWS_FILE, encoding='utf-8') as f:
        data = json.load(f)

    summaries = []
    for i, ev in enumerate(data.get('events', [])[:TOP_N_HOT_NEWS]):
        title = ev.get('title_zh') or ev['title']
        if ev.get('n_brokers', 0) > 1:
            coverage = f"共{ev['n_brokers']}家券商發布研報"
        elif ev['n_outlets'] > 1:
            coverage = f"{ev['n_outlets']}家媒體共{ev['n_articles']}篇報導（{'、'.join(ev['outlets'][:3])}）"
        else:
            coverage = f"{ev['outlets'][0] if ev.get('outlets') else '單一來源'}報導"
        latest = datetime.fromisoformat(ev['latest_utc']).astimezone(TAIWAN_TZ)
        clauses = [
            f"今日熱門新聞第{ev['rank']}名：「{title}」",
            coverage,
        ]
        fact = (ev.get('summary_zh') or '').rstrip('。')
        if fact:
            clauses.append(f"重點：{fact}")
        clauses.append(f"主題為{ev['topic']}, 屬{ev['category']}, 最新報導於{latest:%m/%d %H:%M}")
        clauses.append(f"建議評估從{ev['topic']}角度跟進, 補上TrendForce觀點")
        text, points = compose_summary(clauses, closing_idx=i)
        summaries.append({
            'category': 'hot_news',
            # Source counts are shown on the Daily Summaries card (replacing
            # the old "N chars" label, 2026-12-03); since 2026-12-28 the count
            # opens a menu of the sources, which replaces the coverage bullet.
            'ref': {'event_id': ev['id'], 'title': title, 'url': ev['sources'][0]['url'] if ev.get('sources') else '',
                    'n_articles': ev.get('n_articles', 0), 'n_outlets': ev.get('n_outlets', 0),
                    'n_brokers': ev.get('n_brokers', 0), 'coverage': coverage,
                    'sources': [menu_source(src) for src in ev.get('sources') or []],
                    'more_sources': ev.get('more_sources', 0)},
            'text': text,
            'points': points,
            'char_count': len(text),
        })
    return summaries


def summarize_rising_topics():
    if not os.path.exists(FUZZY_TRENDS_FILE):
        return []
    with open(FUZZY_TRENDS_FILE, encoding='utf-8') as f:
        data = json.load(f)

    all_topics = []
    for platform, pdata in data.get('platforms', {}).items():
        for t in pdata.get('top_rising_topics', []):
            all_topics.append((platform, t))
    all_topics.sort(key=lambda pt: pt[1]['rising_score'], reverse=True)

    summaries = []
    for i, (platform, t) in enumerate(all_topics[:TOP_N_RISING]):
        top_kol = t['rising_kols'][0] if t['rising_kols'] else None
        # Built from t's own numeric fields rather than reusing
        # t['rationale'] (topic_rationale() in fuzzy_trend.py, English -
        # "volume +12900% vs prior 7d, engagement rate +0%, ...") which
        # read as an odd English fragment dropped into a zh-TW summary.
        topic_growth_pct = round(t['volume_growth_rate'] * 100)
        clauses = [
            f"{platform}平台「{t['label']}」議題升溫, 熱度評分{t['rising_score']}",
            f"近7日發文量成長{topic_growth_pct}%, 共{t['active_accounts']}個帳號參與討論",
        ]
        if top_kol:
            growth_pct = round(top_kol['volume_growth_rate'] * 100)
            clauses.append(f"領先帳號為{top_kol['handle']}, 發文量成長{growth_pct}%")
            clauses.append(f"建議評估跟進{top_kol['handle']}報導角度, 搶佔擴散初期聲量")
        else:
            clauses.append("建議關注後續擴散")
        text, points = compose_summary(clauses, closing_idx=i)
        summaries.append({
            'category': 'rising_topic',
            'ref': {'platform': platform, 'topic_id': t['topic_id'], 'label': t['label']},
            'text': text,
            'points': points,
            'char_count': len(text),
        })
    return summaries


def taxonomy_topics(daily_dashboard):
    """({topic code: posts}, {topic code: name}) for the posts in the daily
    dashboard's window, by FR-01's fixed taxonomy (cluster_topics.py), the
    same topics Rising Topics and Hot News name. A post can count for
    several topics; posts that match none (most everyday posts) are left out.

    The dashboard's own engagement and heat rankings use nlp_sentiment's
    K-Means clusters instead, labelled with each cluster's most frequent
    words. On one day's few hundred posts most clusters are a pair of posts,
    so on 2026-12-28 the cards named topics like "日至" and "個月 / 年前"."""
    taxonomy = cluster_topics.load_topic_taxonomy()
    matchers = cluster_topics.build_topic_matchers(taxonomy)
    window = daily_dashboard['window']
    start, end = datetime.fromisoformat(window['start_utc']), datetime.fromisoformat(window['end_utc'])
    posts_by_topic = {}
    for p in cluster_topics.load_posts():
        ts = nlp_sentiment.parse_ts(p['timestamp'])
        if ts is None or not start <= ts <= end:
            continue
        for code in cluster_topics.classify_post_topics(p.get('raw_text') or p['text'], matchers):
            posts_by_topic.setdefault(code, []).append(p)
    return posts_by_topic, {t['code']: t['name'] for t in taxonomy}


def summarize_sentiment(daily_dashboard, heat_top):
    """heat_top: the hottest topic's widget_temperature_bar entry, or None."""
    w = daily_dashboard['widgets']
    overview = w['sentiment_overview']
    curve = w['sentiment_trend_curve']

    total = overview['total_posts']
    share = overview['sentiment_share']
    pos_pct = round(share.get('positive', 0) * 100, 1)
    neu_pct = round(share.get('neutral', 0) * 100, 1)
    neg_pct = round(share.get('negative', 0) * 100, 1)

    clauses = [f"過去24小時共監測{fmt_int(total)}篇貼文, 正面{pos_pct}%、中立{neu_pct}%、負面{neg_pct}%"]

    direction = None
    if len(curve) >= 2:
        prev, last = curve[-2], curve[-1]
        prev_total = prev['positive'] + prev['neutral'] + prev['negative']
        last_total = last['positive'] + last['neutral'] + last['negative']
        prev_pos_share = prev['positive'] / prev_total if prev_total else 0
        last_pos_share = last['positive'] / last_total if last_total else 0
        delta_pts = round((last_pos_share - prev_pos_share) * 100, 1)
        direction = '上升' if delta_pts >= 0 else '下降'
        clauses.append(f"正面聲量較前一時段{direction}{abs(delta_pts)}個百分點")

    if heat_top:
        clauses.append(f"最高熱度議題為「{heat_top['label']}」, 熱度評分{heat_top['heat']}")
        # Concrete, topic-named suggestion instead of no suggestion clause
        # at all (the pre-2026-08-13 version stopped at facts) - direction
        # of the recent shift decides whether the ask is "defend" (sinking
        # sentiment) or "capitalize" (rising sentiment) on this specific
        # heat-leading topic.
        if direction == '下降':
            clauses.append(f"建議就「{heat_top['label']}」規劃正面視角報導, 緩解負面聲量擴散")
        else:
            clauses.append(f"建議延伸「{heat_top['label']}」正面討論, 強化品牌聲量")

    text, points = compose_summary(clauses, closing_idx=0)
    return [{
        'category': 'sentiment',
        'ref': {'total_posts': total},
        'text': text,
        'points': points,
        'char_count': len(text),
    }]


def is_own_account(platform, handle):
    """By platform as well as handle: the same name can be our account on
    one platform and someone else's on another."""
    return handle in cluster_topics.PLATFORM_ACCOUNTS.get(platform, {}).get('own', [])


def summarize_engagement(ranking):
    """ranking: nlp_sentiment.widget_top_engagement_ranking's list, highest first."""
    summaries = []
    for i, r in enumerate([r for r in ranking if r['total_engagement'] > 0][:TOP_N_ENGAGEMENT]):
        # Name the platform: the same handle can be two different accounts
        # (X's TrendForce and LinkedIn's TrendForce).
        account = f"{r['top_account']}（{r['top_account_platform']}）"
        own = is_own_account(r['top_account_platform'], r['top_account'])
        share_pct = round(r['top_account_engagement'] / r['total_engagement'] * 100)
        rank = '互動最高議題' if i == 0 else f'互動第{i + 1}高議題'
        clauses = [
            f"{rank}為「{r['label']}」",
            f"累計互動{fmt_int(r['total_engagement'])}, 發文{r['post_count']}篇",
            f"{'自家帳號' if own else ''}{account}貢獻其中{share_pct}%互動, 為該議題主要聲量來源",
            # Telling the team to copy its own posts would say nothing.
            "建議延續此議題報導, 維持自家聲量優勢" if own
            else f"建議參考{r['top_account']}內容方向, 延伸相關報導承接討論熱度",
        ]
        text, points = compose_summary(clauses, closing_idx=i)
        summaries.append({
            'category': 'engagement',
            'ref': {'topic_id': r['topic_id'], 'label': r['label']},
            'text': text,
            'points': points,
            'char_count': len(text),
        })
    return summaries


def main():
    # Sentiment/engagement summaries need the "Daily" cadence the SRS
    # specifies for FR-06, regardless of what time_range nlp_sentiment.py
    # was last run with for other purposes.
    nlp_sentiment.main(time_range='1d')
    with open(nlp_sentiment.range_out_file('1d'), encoding='utf-8') as f:
        daily_dashboard = json.load(f)

    posts_by_topic, topic_names = taxonomy_topics(daily_dashboard)
    heat = nlp_sentiment.widget_temperature_bar(posts_by_topic, topic_names)

    summaries = []
    summaries.extend(summarize_hot_news())
    summaries.extend(summarize_rising_topics())
    summaries.extend(summarize_sentiment(daily_dashboard, heat[0] if heat else None))
    summaries.extend(summarize_engagement(nlp_sentiment.widget_top_engagement_ranking(posts_by_topic, topic_names)))

    for i, s in enumerate(summaries):
        s['id'] = f"{s['category']}-{i}"

    out_of_range = [s for s in summaries if not (MIN_LEN <= s['char_count'] <= MAX_LEN)]
    if out_of_range:
        print(f"Warning: {len(out_of_range)} summaries fell outside {MIN_LEN}-{MAX_LEN} chars.")

    now = datetime.now(timezone.utc)
    result = {'generated_at': now.isoformat(), 'date': now.date().isoformat(), 'summaries': summaries}

    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    with open(OUT_FILE, 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(f"Wrote {len(summaries)} daily summaries to {OUT_FILE}")


if __name__ == '__main__':
    main()
