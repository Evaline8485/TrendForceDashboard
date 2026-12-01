"""
HTML for the Hot News tab (replaced Topic Gaps, 2026-12-01), from one
analysis/hot_news_<range>.json. generate_dashboard.py pre-renders every
range and the range dropdown swaps between them, same as the other tabs.

Card layout follows the 科技半導體新聞晨報: Chinese headline, tags (source
count, latest time, topic, category), every source article as
"中文標題（原文標題）— 媒體 · 時間" (earlier coverage greyed as 較早), summary
last. Styling only uses the dashboard's own colour variables, panel and
badge classes - the page background is untouched.
"""
import html
from datetime import datetime, timedelta, timezone

TAIWAN_TZ = timezone(timedelta(hours=8))
# Every option of the dashboard's shared Time range dropdown ("Time Range
# 照舊"): the Topic Gaps tab declared 4h/8h/1d/1w/1q, but on first page load
# the dropdown offers all seven, so Hot News covers all seven. Lives here
# (stdlib-only module) so generate_dashboard.py doesn't import the fetcher.
HOT_NEWS_RANGES = ['1h', '4h', '8h', '1d', '1w', '1mo', '1q']
CATEGORY_ORDER = ['政策/監管', '人事', '財報/營運', '投資/合作', '市場/股價', '供應鏈',
                  '產品發表', '技術/研發', '產業趨勢']

HOT_NEWS_CSS = """
  .hn-note { margin: 0 0 14px; }
  .hn-chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 0 0 16px; }
  .hn-chip {
    font: inherit; font-size: 14px; padding: 4px 10px; cursor: pointer; border-radius: 0;
    border: 1px solid var(--border); background: var(--surface); color: var(--text);
  }
  .hn-chip.active { border-color: var(--blue); color: var(--blue); background: var(--blue-dim); }
  .hn-chip .muted { margin-left: 4px; }
  .hn-card { display: grid; grid-template-columns: 2.6em 1fr; column-gap: 6px; }
  .hn-card[hidden] { display: none; }
  .hn-rank { font-size: 18px; font-weight: 800; color: var(--muted-dim); font-variant-numeric: tabular-nums; line-height: 1.4; }
  .hn-title { margin: 0; font-size: 18px; font-weight: 600; line-height: 1.4; }
  .hn-orig { margin-top: 2px; font-size: 14px; color: var(--muted); }
  .hn-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 10px 0 12px; font-size: 14px; }
  .badge.hn-kind { background: var(--surface-2); color: var(--text); }
  .hn-sources { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--border-soft); }
  .hn-sources li { padding: 7px 0; border-bottom: 1px solid var(--border-soft); font-size: 14px; line-height: 1.5; }
  .hn-sources li.hn-earlier, .hn-sources li.hn-earlier a { color: var(--muted-dim); }
  .hn-earlier-tag { font-weight: 700; margin-right: 6px; }
  .hn-summary { margin: 12px 0 0; font-size: 14px; line-height: 1.65; }
  .hn-summary-label { font-weight: 700; color: var(--muted); margin-right: 6px; }
  .hn-status-ok { color: var(--green); font-weight: 700; }
  .hn-status-error { color: var(--red); font-weight: 700; }
"""

# Click a category chip -> show only that category's cards. Delegated so it
# keeps working after the range dropdown swaps #hot-content's HTML.
HOT_NEWS_JS = """
  document.addEventListener('click', e => {
    const chip = e.target.closest('.hn-chip');
    if (!chip) return;
    const root = chip.closest('.hn-root');
    root.querySelectorAll('.hn-chip').forEach(c => c.classList.toggle('active', c === chip));
    const cat = chip.dataset.cat;
    root.querySelectorAll('.hn-card').forEach(card => {
      card.hidden = Boolean(cat) && card.dataset.cat !== cat;
    });
  });
"""


def esc(value):
    return html.escape('' if value is None else str(value))


def tw_time(iso_utc, precision='exact'):
    if not iso_utc:
        return ''
    dt = datetime.fromisoformat(iso_utc).astimezone(TAIWAN_TZ)
    return dt.strftime('%m/%d') if precision == 'date' else dt.strftime('%m/%d %H:%M')


def window_caption(data):
    """Shown next to the Time range dropdown while this tab is open."""
    if not data:
        return 'No Hot News data yet.'
    w = data['window']
    fetched = tw_time(data.get('last_fetch_utc'))
    return (f"Hot News window: {w['start_tw']} – {w['end_tw']} (Taiwan time)"
            f"{f' · sources last fetched {fetched}' if fetched else ''}")


def _source_row(src):
    zh, orig = src.get('title_zh'), src['title']
    label = f"{esc(zh)}（{esc(orig)}）" if zh and zh != orig else esc(orig)
    who = esc(src['outlet'])
    broker = src.get('broker_zh') or src.get('broker')
    if broker:
        who += f"・{esc(broker)}"
    earlier = src.get('earlier')
    tag = '<span class="hn-earlier-tag">較早</span>' if earlier else ''
    return (f'<li class="{"hn-earlier" if earlier else ""}">{tag}'
            f'<a href="{esc(src["url"])}" target="_blank" rel="noopener noreferrer">{label}</a>'
            f' <span class="muted">— {who} · {esc(tw_time(src["published_utc"], src.get("precision")))}</span></li>')


def _card(ev):
    title = ev.get('title_zh') or ev['title']
    orig = f'<div class="hn-orig">{esc(ev["title"])}</div>' if ev.get('title_zh') else ''
    outlets = f" · {ev['n_outlets']} 家媒體" if ev['n_outlets'] > 1 else ''
    if ev.get('n_brokers', 0) > 1:
        outlets += f" · {ev['n_brokers']} 家券商"
    more = (f'<li class="muted">另有 {ev["more_sources"]} 篇</li>' if ev.get('more_sources') else '')
    summary = ev.get('summary_zh') or ev.get('summary')
    summary_html = (f'<p class="hn-summary"><span class="hn-summary-label">摘要</span>{esc(summary)}</p>'
                    if summary else '')
    return f"""
    <article class="panel hn-card" data-cat="{esc(ev['category'])}">
      <div class="hn-rank">{ev['rank']}</div>
      <div>
        <h3 class="hn-title">{esc(title)}</h3>{orig}
        <div class="hn-meta">
          <span class="badge score">{ev['n_articles']} 篇來源{outlets}</span>
          <span class="muted">最新 {esc(tw_time(ev['latest_utc'], ev.get('latest_precision')))}</span>
          <span class="badge cat">{esc(ev['topic'])}</span>
          <span class="badge hn-kind">{esc(ev['category'])}</span>
        </div>
        <ul class="hn-sources">{''.join(_source_row(s) for s in ev['sources'])}{more}</ul>
        {summary_html}
      </div>
    </article>"""


def _chips(events):
    counts = {}
    for ev in events:
        counts[ev['category']] = counts.get(ev['category'], 0) + 1
    chips = [f'<button class="hn-chip active" data-cat="">全部<span class="muted">{len(events)}</span></button>']
    chips += [f'<button class="hn-chip" data-cat="{esc(c)}">{esc(c)}<span class="muted">{counts[c]}</span></button>'
              for c in CATEGORY_ORDER if c in counts]
    return f'<div class="hn-chips">{"".join(chips)}</div>'


def _source_check(rows):
    body = ''.join(f"""
      <tr>
        <td class="cell-primary"><a href="{esc(r['url'])}" target="_blank" rel="noopener noreferrer">{esc(r['label'])}</a></td>
        <td>{'<span class="hn-status-ok">OK</span>' if r['last_status'] == 'ok'
             else f'<span class="hn-status-error">抓取失敗</span> <span class="muted">{esc((r.get("last_error") or "")[:80])}</span>'}</td>
        <td class="num">{r['in_window']}</td>
        <td class="num">{r['used']}</td>
        <td>{esc(tw_time(r.get('last_ok_utc'))) or '<span class="muted">—</span>'}</td>
      </tr>""" for r in rows)
    table = f"""<div class="table-wrap"><table>
      <thead><tr><th>來源頁</th><th>最近一次抓取</th><th class="num">區間內相關篇數</th><th class="num">採用</th><th>最後成功（台灣時間）</th></tr></thead>
      <tbody>{body}</tbody></table></div>"""
    return (f'<div class="panel"><div class="panel-head"><h3>來源檢查紀錄</h3>'
            f'<span class="panel-eyebrow">每頁在這個區間內的相關報導數與採用數</span></div>{table}</div>')


def render_hot_news(data):
    if not data:
        return '<p class="empty">No Hot News data yet — run hot_news.py.</p>'
    events = data.get('events') or []
    notes = ''.join(f'<p class="muted hn-note">{esc(n)}</p>' for n in data.get('coverage_notes') or [])
    intro = ('<p class="muted hn-note">依熱度排序：同一事件被越多媒體報導、與半導體／AI 硬體越相關、越新就越前面。'
             '中文標題與摘要為機器翻譯，原文標題附在後面。</p>')
    if not events:
        body = '<p class="empty">這個區間內沒有符合的科技／半導體新聞。</p>'
    else:
        body = _chips(events) + ''.join(_card(ev) for ev in events)
    return f'<div class="hn-root">{intro}{notes}{body}{_source_check(data.get("source_check") or [])}</div>'
