"""
Daily Executive Summaries cards (FR-06) for generate_dashboard.py.

Each card is a bullet list (2026-12-28): one bullet per clause of the
summary, the first one - the item's headline - in bold. generate_summaries.py
stores the clauses as 'points'; files written before it did are split back
on the '。' it joined them with (split_summary_text).

A Hot News card's "N 篇來源 · M 家媒體" label opens a menu of those source
articles as links: on hover, on keyboard focus, or on a click or tap, which
pins it open (Escape or a click elsewhere closes it). The bullet that named
the outlets ("3家媒體共4篇報導（…）") is left out then, since the menu shows
them. The sources come from the summary's own ref['sources'] (stored since
2026-12-28), else from the Hot News event with the same id in the current
hot_news_*.json files, else from the one ref['url'] every Hot News summary
has.

Stdlib only, like hot_news_render.py, so it can never stop the dashboard
from building.
"""
import html
import re
from datetime import datetime

from hot_news_render import tw_time

# Where to look up a summary's Hot News event: generate_summaries.py takes
# its stories from '1d', then the longer windows still hold an older story.
EVENT_RANGE_PREFERENCE = ('1d', '1w', '1mo', '1q', '8h', '4h', '1h')

QUOTES_OPEN, QUOTES_CLOSE = '「『', '」』'

# The Hot News coverage clause, in each of generate_summaries.py's forms:
# several outlets, several brokers, or a single source ("CNBC報導").
COVERAGE_CLAUSE = re.compile(r'\d+家媒體共\d+篇報導（.*）|共\d+家券商發布研報|(?!重點|主題|建議).{1,40}報導')

SAFE_LINK = ('http://', 'https://')


def esc(value):
    return html.escape('' if value is None else str(value), quote=True)


def split_summary_text(text):
    """The clauses of a summary text, without their '。'.

    generate_summaries.py joins its clauses with '。'. A '。' inside 「…」 is
    part of a quoted headline (「[SK 海力士]表現不錯。需密切關注中美衝突」),
    so it does not end a clause."""
    points, buf, depth = [], [], 0
    for ch in text:
        if ch in QUOTES_OPEN:
            depth += 1
        elif ch in QUOTES_CLOSE and depth:
            depth -= 1
        if ch == '。' and not depth:
            points.append(''.join(buf))
            buf = []
        else:
            buf.append(ch)
    points.append(''.join(buf))
    return [p.strip() for p in points if p.strip()]


def summary_points(summary):
    stored = [p.strip() for p in summary.get('points') or [] if isinstance(p, str) and p.strip()]
    return stored or split_summary_text(str(summary.get('text') or ''))


def source_label(summary):
    """"4 篇來源 · 3 家媒體" for a Hot News summary, in the Hot News tab's
    wording; '' for other kinds and for records without counts."""
    ref = summary.get('ref') or {}
    if summary.get('category') != 'hot_news' or not ref.get('n_articles'):
        return ''
    label = f"{ref['n_articles']} 篇來源"
    if ref.get('n_outlets', 0) > 1:
        label += f" · {ref['n_outlets']} 家媒體"
    if ref.get('n_brokers', 0) > 1:
        label += f" · {ref['n_brokers']} 家券商"
    return label


def coverage_index(summary, points):
    """Index of the Hot News coverage bullet in points, or None."""
    if summary.get('category') != 'hot_news':
        return None
    coverage = (summary.get('ref') or {}).get('coverage')
    if coverage:
        return next((i for i, p in enumerate(points) if p == coverage), None)
    # Written before 'coverage' was stored: the clause after the headline.
    if len(points) > 1 and points[0].startswith('今日熱門新聞') and COVERAGE_CLAUSE.fullmatch(points[1]):
        return 1
    return None


def hot_events_index(hot_news_by_range):
    """{event id: event} over the Hot News files on disk. An event in more
    than one file is taken from the first range in EVENT_RANGE_PREFERENCE."""
    ranges = ([r for r in EVENT_RANGE_PREFERENCE if r in hot_news_by_range]
              + [r for r in hot_news_by_range if r not in EVENT_RANGE_PREFERENCE])
    index = {}
    for range_key in ranges:
        for event in (hot_news_by_range.get(range_key) or {}).get('events', []):
            if event.get('id'):
                index.setdefault(event['id'], event)
    return index


def _parse_utc(value):
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def summary_sources(summary, events_by_id=None, generated_at=None):
    """(sources, more, detailed) for a Hot News card's menu: the articles to
    list, how many more the card's count says there are, and whether they
    are the story's own source entries (with outlet and time) rather than
    just the summary's first source link."""
    ref = summary.get('ref') or {}
    n_articles = ref.get('n_articles') or 0
    listed = list(ref.get('sources') or [])
    if not listed:
        event = (events_by_id or {}).get(ref.get('event_id')) or {}
        cutoff = _parse_utc(generated_at)
        # The event as it is now may have gained articles since the summary
        # was written; list only those it could have counted.
        listed = [s for s in event.get('sources') or []
                  if not cutoff or (_parse_utc(s.get('published_utc')) or cutoff) <= cutoff]
    detailed = bool(listed)
    if not listed and ref.get('url'):
        listed = [{'url': ref['url'], 'title_zh': ref.get('title')}]
    return listed, max(0, n_articles - len(listed)), detailed


def _source_item(src):
    url = str(src.get('url') or '')
    title = src.get('title_zh') or src.get('title') or url
    who = str(src.get('outlet') or '')
    broker = src.get('broker_zh') or src.get('broker')
    if broker:
        who = f'{who}・{broker}' if who else str(broker)
    published = src.get('published_utc')
    when = tw_time(published, src.get('precision')) if _parse_utc(published) else ''
    meta = ' · '.join(part for part in (who, when) if part)
    if url.lower().startswith(SAFE_LINK):
        link = f'<a href="{esc(url)}" target="_blank" rel="noopener noreferrer">{esc(title)}</a>'
    else:
        link = f'<span>{esc(title)}</span>'
    meta_html = f'<span class="summary-src-meta">{esc(meta)}</span>' if meta else ''
    return f'<li>{link}{meta_html}</li>'


def summary_source_count(summary, sources=(), more=0, menu_id='summary-src'):
    """The card's top-right label: '' for kinds without sources, plain text
    when no source link is known, else a button opening the source menu."""
    label = source_label(summary)
    if not label:
        return ''
    if not sources:
        return f'<span class="summary-sources">{esc(label)}</span>'
    items = ''.join(_source_item(src) for src in sources)
    more_html = f'<p class="summary-src-more">另有 {more} 篇</p>' if more else ''
    return (f'<div class="summary-src">'
            f'<button type="button" class="summary-src-btn" aria-expanded="false"'
            f' aria-controls="{esc(menu_id)}">{esc(label)}</button>'
            f'<div class="summary-src-pop" id="{esc(menu_id)}" role="region" aria-label="{esc(label)}">'
            f'<ol>{items}</ol>{more_html}</div></div>')


def render_summary_card(summary, events_by_id=None, generated_at=None, index=0):
    points = summary_points(summary)
    sources, more, detailed = (summary_sources(summary, events_by_id, generated_at)
                               if source_label(summary) else ([], 0, False))
    menu_id = 'summary-src-' + re.sub(r'[^A-Za-z0-9_-]', '-', str(summary.get('id') or index))
    # The menu replaces the bullet naming the outlets only when it names them.
    hidden = coverage_index(summary, points) if detailed else None
    shown = [p for i, p in enumerate(points) if i != hidden]
    bullets = ''.join(f'<li class="lead">{esc(p)}</li>' if i == 0 else f'<li>{esc(p)}</li>'
                      for i, p in enumerate(shown))
    category = str(summary.get('category') or '').replace('_', ' ')
    return (f'<div class="summary-card">'
            f'<div class="summary-card-head"><span class="badge cat">{esc(category)}</span>'
            f'{summary_source_count(summary, sources, more, menu_id)}</div>'
            f'<ul class="summary-points">{bullets}</ul></div>')


def render_summary_grid(data, events_by_id=None):
    generated_at = data.get('generated_at')
    cards = ''.join(render_summary_card(s, events_by_id, generated_at, i)
                    for i, s in enumerate(data.get('summaries', [])))
    return f"<div class='summary-grid'>{cards}</div>"


SUMMARIES_CSS = """
  /* Daily Summaries: bullet lists, and the Hot News cards' source menus
     (daily_summaries_view.py, 2026-12-28). A menu opens below the card's
     head across the whole card. Its hide is delayed 0.15s, so the pointer
     can cross the gap from the label into the menu. */
  .summary-card-head { position: relative; gap: 10px; }
  .summary-points { margin: 10px 0 0; padding-left: 1.15em; list-style: square; font-size: 14px; line-height: 1.55; }
  .summary-points li + li { margin-top: 4px; }
  .summary-points li::marker { color: var(--muted-dim); }
  .summary-points li.lead { font-weight: 600; }
  .summary-src-btn {
    font: inherit; font-size: 14px; color: var(--blue); background: none; border: 0; padding: 0;
    cursor: pointer; white-space: nowrap;
    text-decoration: underline dotted; text-underline-offset: 3px;
  }
  .summary-src-btn:hover, .summary-src.open .summary-src-btn { text-decoration-style: solid; }
  .summary-src-btn:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
  .summary-src-pop {
    position: absolute; z-index: 30; top: calc(100% + 6px); left: -17px; right: -17px;
    background: var(--surface); color: var(--text); border: 1px solid var(--border); border-radius: 0;
    box-shadow: var(--shadow); padding: 10px 14px; max-height: 320px; overflow-y: auto;
    visibility: hidden; opacity: 0; transition: opacity 0.12s ease, visibility 0s linear 0.15s;
  }
  /* :not(.dismissed) rather than a later hiding rule: the :has() selector
     outweighs one, which kept a menu open after Escape. */
  .summary-src:not(.dismissed):hover .summary-src-pop,
  .summary-src:not(.dismissed):has(.summary-src-btn:focus-visible) .summary-src-pop,
  .summary-src:not(.dismissed) .summary-src-pop:focus-within,
  .summary-src.open .summary-src-pop { visibility: visible; opacity: 1; transition-delay: 0s; }
  .summary-src.dismissed .summary-src-pop { transition: none; }
  @media (prefers-reduced-motion: reduce) { .summary-src-pop { transition: visibility 0s linear 0.15s; } }
  .summary-src-pop ol {
    margin: 0; padding-left: 1.4em; display: flex; flex-direction: column; gap: 8px;
    font-size: 14px; line-height: 1.45;
  }
  .summary-src-pop a { color: var(--blue); text-decoration: none; }
  .summary-src-pop a:hover { text-decoration: underline; }
  .summary-src-meta { display: block; color: var(--muted); }
  .summary-src-pop .summary-src-more { margin: 8px 0 0; font-size: 14px; color: var(--muted); }
"""

SUMMARIES_JS = r"""
  // Daily Summaries source menus (daily_summaries_view.py). Hover and
  // keyboard focus open a menu in CSS alone. A click or tap on the label
  // pins it open, since touch screens have no hover; a second one, Escape,
  // or a press anywhere else closes it. A menu closed while the pointer or
  // focus is still on it gets 'dismissed', which keeps hover and focus from
  // showing it again until both have left. aria-expanded follows the screen.
  function summaryMenuHeld(w) {
    return w.matches(':hover') || w.contains(document.activeElement);
  }
  function summaryMenuShown(w) {
    if (w.classList.contains('open')) return true;
    if (w.classList.contains('dismissed')) return false;
    const btn = w.querySelector('.summary-src-btn');
    return w.matches(':hover') || Boolean(btn && btn.matches(':focus-visible'))
      || w.querySelector('.summary-src-pop').matches(':focus-within');
  }
  function syncSummaryMenus() {
    document.querySelectorAll('.summary-src').forEach(w => {
      const btn = w.querySelector('.summary-src-btn');
      if (btn) btn.setAttribute('aria-expanded', String(summaryMenuShown(w)));
    });
  }
  function closeSummaryMenu(w) {
    w.classList.remove('open');
    if (summaryMenuHeld(w)) w.classList.add('dismissed');
  }
  document.addEventListener('click', e => {
    const btn = e.target.closest && e.target.closest('.summary-src-btn');
    if (!btn) return;
    const w = btn.closest('.summary-src');
    if (w.classList.contains('open')) {
      closeSummaryMenu(w);
    } else {
      w.classList.remove('dismissed');
      w.classList.add('open');
    }
    syncSummaryMenus();
  });
  // pointerdown, not click: iOS Safari sends no click for a tap on plain text.
  document.addEventListener('pointerdown', e => {
    document.querySelectorAll('.summary-src.open, .summary-src.dismissed').forEach(w => {
      if (!w.contains(e.target)) w.classList.remove('open', 'dismissed');
    });
    setTimeout(syncSummaryMenus, 0);
  });
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    document.querySelectorAll('.summary-src').forEach(w => {
      if (!summaryMenuShown(w)) return;
      // A focused link in the menu is about to be hidden: keep the
      // keyboard's place on the label instead of losing it to the page.
      if (w.querySelector('.summary-src-pop').contains(document.activeElement)) {
        w.querySelector('.summary-src-btn').focus();
      }
      closeSummaryMenu(w);
    });
    syncSummaryMenus();
  });
  function onSummaryMenuLeave(e) {
    const w = e.target.closest && e.target.closest('.summary-src');
    if (!w || w.contains(e.relatedTarget)) return;
    setTimeout(() => {
      if (w.classList.contains('dismissed') && !summaryMenuHeld(w)) w.classList.remove('dismissed');
      syncSummaryMenus();
    }, 0);
  }
  document.addEventListener('mouseout', onSummaryMenuLeave);
  document.addEventListener('focusout', onSummaryMenuLeave);
  function onSummaryMenuEnter(e) {
    if (e.target.closest && e.target.closest('.summary-src')) setTimeout(syncSummaryMenus, 0);
  }
  document.addEventListener('mouseover', onSummaryMenuEnter);
  document.addEventListener('focusin', onSummaryMenuEnter);
"""
