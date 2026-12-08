"""
HTML for the Hot News tab (replaced Topic Gaps, 2026-12-01), from one
analysis/hot_news_<range>.json. generate_dashboard.py pre-renders every
range and the range dropdown swaps between them, same as the other tabs.

Card layout follows the 科技半導體新聞晨報: Chinese headline, tags (source
count, latest time, topic, category), every source article as
"中文標題（原文標題）— 媒體 · 時間" (earlier coverage greyed as 較早), summary
last. Styling only uses the dashboard's own colour variables, panel and
badge classes - the page background is untouched.

render_topic_ranking() is the Hot News sources' Topic ranking shown as the
first panel of the Rising Trends tab (2026-12-08). It reuses that tab's own
card classes (rising-card / badge score / chip); its only CSS is one spacing
rule (.hn-foot).

render_rising_by_source() is the table between the cards and 來源檢查紀錄
(2026-12-09): per source page, up to five articles related to FR-02's
rising topics. Its CSS (.hn-rising*) is layout only.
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
TOPIC_RANKING_SHOWN = 10  # like FR-02's top-10 rising topics per platform
TOPIC_OUTLET_CHIPS = 4    # like the KOL chips on the FR-02 cards

HOT_NEWS_CSS = """
  .hn-note { margin: 0 0 14px; }
  .hn-note.hn-foot { margin: 12px 0 0; }
  .hn-rising td { vertical-align: top; }
  .hn-rising-src { min-width: 11em; }
  .hn-rising-list { list-style: none; margin: 0; padding: 0; }
  .hn-rising-list li { padding: 4px 0; line-height: 1.5; }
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


# --- news related to FR-02's rising topics, per source page ---------------
def _rising_article(row):
    zh, orig = row.get('title_zh'), row['title']
    label = f"{esc(zh)}（{esc(orig)}）" if zh and zh != orig else esc(orig)
    keywords = '、'.join(dict.fromkeys(t['keyword'] for t in row['topics']))
    meta = ' · '.join(esc(part) for part in (row.get('broker_zh') or row.get('broker'),
                                              tw_time(row['published_utc'], row.get('precision')),
                                              f'關鍵字 {keywords}') if part)
    badges = ''.join(f' <span class="badge cat">{esc(t["label"])}</span>' for t in row['topics'])
    return (f'<li><a href="{esc(row["url"])}" target="_blank" rel="noopener noreferrer">{label}</a>'
            f' <span class="muted">— {meta}</span>{badges}</li>')


def _rising_source_row(src):
    items = ''.join(_rising_article(row) for row in src['articles'])
    news = (f'<ul class="hn-rising-list">{items}</ul>' if items
            else '<span class="muted">這個區間內沒有相關新聞。</span>')
    return f"""
      <tr>
        <td class="cell-primary hn-rising-src"><a href="{esc(src['url'])}" target="_blank" rel="noopener noreferrer">{esc(src['label'])}</a><div class="muted">相關 {src['n_related']} 篇</div></td>
        <td>{news}</td>
      </tr>"""


def render_rising_by_source(data):
    """'' when the range has no rising-topic table (no FR-02 file to read,
    or a hot_news file written before the table existed)."""
    table = (data or {}).get('rising_by_source')
    if not table:
        return ''
    used = esc(table.get('rising_label') or table.get('rising_range') or '')
    computed = tw_time(table.get('rising_generated_at'))
    borrowed = ''
    if data.get('range') and table.get('rising_range') != data['range']:
        borrowed = f"Rising Trends 的「{esc(data.get('label') or data['range'])}」沒有最新資料，這裡用「{used}」的 Rising Topics。"
    intro = (f'<p class="muted hn-note">{borrowed}下面的 Rising Topics 取自 Rising Trends 分頁（{used}'
             f'{f"，{esc(computed)} 計算" if computed else ""}）各平台上升中的主題，數字是 Rising 分數。'
             '新聞的標題或摘要出現該主題的關鍵字就算相關；每個來源頁最多列 5 則，先比 Rising 分數、再比新舊。'
             '同站的來源頁會重疊，所以每頁先列其他頁還沒列過的，不夠 5 則才重複；'
             '「相關」是該頁在這個區間內的相關總篇數。</p>')
    chips = ''.join(f'<span class="chip">{esc(t["label"])} <b>{t["score"]:g}</b></span>' for t in table['topics'])
    rows = ''.join(_rising_source_row(src) for src in table['sources'])
    return (f'<div class="panel"><div class="panel-head"><h3>各來源的 Rising Topic 相關新聞</h3>'
            f'<span class="panel-eyebrow">每個來源頁最多 5 則</span></div>{intro}'
            f'<div class="hn-chips">{chips}</div>'
            f'<div class="table-wrap"><table class="hn-rising">'
            f'<thead><tr><th>來源頁</th><th>與 Rising Topic 關鍵字相關的新聞</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div></div>')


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
    return (f'<div class="hn-root">{intro}{notes}{body}{render_rising_by_source(data)}'
            f'{_source_check(data.get("source_check") or [])}</div>')


# --- Topic ranking (first panel of the Rising Trends tab) ----------------
def _topic_card(row):
    chips = ''.join(f'<span class="chip">{esc(o["outlet"])} <b>{o["n_articles"]}</b></span>'
                    for o in row['outlets'][:TOPIC_OUTLET_CHIPS])
    return f"""
        <div class="rising-card">
          <div class="rising-card-head">
            <span class="badge score">#{row['rank']}</span>
            <strong>{esc(row['topic'])}</strong>
          </div>
          <div class="muted">熱度 {round(row['heat'])} · {row['n_events']} 則新聞 · {row['n_articles']} 篇來源 · {row['n_outlets']} 家媒體</div>
          <div class="kols">{chips}</div>
        </div>"""


def render_topic_ranking(data):
    """The Hot News sources' Topic ranking for one range. '' when the range
    has no Hot News file (or one written before the ranking existed), so the
    tab then shows its FR-02 panels exactly as before."""
    ranking = (data or {}).get('topic_ranking')
    if not ranking:
        return ''
    topics = ranking.get('topics') or []
    shown = topics[:TOPIC_RANKING_SHOWN]
    eyebrow = (f'Topic 排名 · 前 {len(shown)} 名／共 {len(topics)} 個 Topic' if len(topics) > len(shown)
               else f'Topic 排名 · 共 {len(topics)} 個 Topic')
    n_pages = len(data.get('source_check') or [])
    window = data.get('window') or {}
    span = (f"統計區間 {esc(window['start_tw'])} – {esc(window['end_tw'])}（台灣時間）。"
            if window.get('start_tw') and window.get('end_tw') else '')
    intro = (f'<p class="muted hn-note">Hot News 的{f" {n_pages} 個" if n_pages else ""}來源頁在這個區間內報導了哪些 Topic，'
             '依熱度排名：把同一個 Topic 的新聞熱度加總（同一則新聞越多媒體報導、與半導體／AI 硬體越相關、越新，熱度越高）。'
             f'Topic 與 Hot News 卡片上的標籤相同，媒體後面的數字是篇數。{span}</p>')
    notes = ''.join(f'<p class="muted hn-note">{esc(n)}</p>' for n in data.get('coverage_notes') or [])
    if shown:
        body = f'<div class="card-grid">{"".join(_topic_card(row) for row in shown)}</div>'
    elif ranking.get('n_events'):
        body = '<p class="empty">這個區間內沒有歸入特定 Topic 的新聞。</p>'
    else:
        body = '<p class="empty">這個區間內沒有符合的科技／半導體新聞。</p>'
    other = ranking.get('other')
    other_html = (f'<p class="muted hn-note hn-foot">另有 {other["n_events"]} 則新聞未歸入特定 Topic（{esc(other["topic"])}），不列入排名。</p>'
                  if other else '')
    return (f'<div class="panel"><div class="panel-head"><h3>Hot News 來源</h3>'
            f'<span class="panel-eyebrow">{esc(eyebrow)}</span></div>{intro}{notes}{body}{other_html}</div>')
