"""
Topic ranking of the Hot News sources for one time window - the first
panel of the Rising Trends tab (FR-02), added 2026-12-08.

"Topic" is the 主題 tag every Hot News card already carries
(hot_news_classify.TOPIC_RULES). The dashboard's other topic list, the
FR-01/02 taxonomy (topic_taxonomy.json), is keyed on company and product
names in Chinese/English: on 2026-12-08 it matched 63% of the stored
English articles and 13% of the Korean ones, so a ranking built on it
would have left out most of the Naver research.

A topic's heat is the sum of the heat of its events in the window (the
heat rule is hot_news_rank's), counted over EVERY event in the window, not
only the cards the Hot News tab shows. The catch-all topic
(classify.DEFAULT_TOPIC - stories no topic rule matched) is reported
apart instead of ranked: it is not a topic, and over long ranges it would
sit at #1 on the strength of untagged broker notes.
"""
import hot_news_classify as classify

_RULE_ORDER = {name: i for i, (name, _) in enumerate(classify.TOPIC_RULES)}


def event_texts(scored):
    """[title, summary, title, summary, ...] of an event's articles - what
    classify.category() and classify.topic() read."""
    texts = []
    for a in scored['context']:
        texts += [a['title'], a.get('summary', '')]
    return texts


def event_topic(scored):
    """The event's Topic tag - the same value on its Hot News card and in
    the ranking."""
    return classify.topic(' '.join(event_texts(scored)))


def _row(topic, events):
    """One topic's totals. Articles and outlets are the ones published
    inside the window (earlier coverage shown on a card as 較早 is not
    counted). Naver research is one outlet however many brokers wrote."""
    by_outlet = {}
    for scored in events:
        for a in scored['in_window']:
            by_outlet[a['outlet']] = by_outlet.get(a['outlet'], 0) + 1
    outlets = sorted(by_outlet.items(), key=lambda kv: (-kv[1], kv[0]))
    return {
        'topic': topic,
        'heat': round(sum(scored['heat'] for scored in events), 1),
        'n_events': len(events),
        'n_articles': sum(by_outlet.values()),
        'n_outlets': len(by_outlet),
        'outlets': [{'outlet': outlet, 'n_articles': n} for outlet, n in outlets],
    }


def rank_topics(ranked):
    """ranked: every (urls, scored) event of one window, as
    rank.rank_window(..., limit=None) returns them.

    -> {'n_events': all events in the window,
        'topics':   rows ranked by heat, then articles, then TOPIC_RULES order,
        'other':    the catch-all topic's row (no rank), or None}
    """
    by_topic = {}
    for _, scored in ranked:
        by_topic.setdefault(event_topic(scored), []).append(scored)
    rows = sorted((_row(topic, events) for topic, events in by_topic.items() if topic != classify.DEFAULT_TOPIC),
                  key=lambda r: (-r['heat'], -r['n_articles'], _RULE_ORDER.get(r['topic'], len(_RULE_ORDER))))
    other = by_topic.get(classify.DEFAULT_TOPIC)
    return {
        'n_events': len(ranked),
        'topics': [dict(row, rank=i + 1) for i, row in enumerate(rows)],
        'other': _row(classify.DEFAULT_TOPIC, other) if other else None,
    }
