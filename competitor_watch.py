"""Competitor Watch search: one account, one Topic, or a keyword (2026-12-28).

The user asked for the Competitor Watch search to show, when they search a
single account or a Topic, which accounts posted which topics over the
selected time range, in time order, with each post's link.

The page has no backend, so the search runs in the browser over the post
index generate_dashboard.py embeds (KEYWORD_POSTS, from keyword_index.json).
This module adds what the browser cannot work out by itself:

- 'tp', on competitor posts: the post's Topic codes, from the same taxonomy
  (topic_taxonomy.json) and the same raw-text matching that Rising Trends
  (fuzzy_trend.py) and cluster_topics.py use. Omitted when no Topic matches.
- 's', on every post: the post as written (links removed, whitespace
  collapsed). The index's own 'text' is cleaned - digits and punctuation
  removed, so "HBM4E ... 16-Hi" reads "HBM E ...   Hi" - which is no good
  for reading, and a keyword search for HBM4, 2nm or GB300 could never
  match it. Both keyword searches (this tab's and, since 2026-12-28 too,
  the Sentiment tab's) look in 's' and 'text' through keywordHaystack().

It also drops posts older than the widest time range. Both searches that
read the index (this one and the Sentiment tab's keyword search) filter to
the selected range, so those posts could never be shown - on 2026-12-28 they
were 18,543 of 39,646 posts, about 9 MB of a 21 MB page.

COMPETITOR_WATCH_JS defines renderCompetitorResults(range) and
currentCompetitorKeyword, which generate_dashboard.py's applyRange() and
input listener call, and keywordHaystack(), which the Sentiment tab's
keyword search calls too. It expects KEYWORD_POSTS, RANGE_BOUNDS, CW_TOPICS,
CW_ACCOUNTS, escapeHtml and escapeAttr to exist on the page.
"""
import html
import json
import re

from time_ranges import parse_ts

PLATFORM_ORDER = ('X', 'Facebook', 'LinkedIn')

PLACEHOLDER = 'Account, Topic or keyword, e.g. FT, 記憶體 / HBM, HBM4'
HINT_HTML = ('<p class="empty">Pick an account or a Topic from the menus (or type one), or type any '
             'keyword. Every matching post from accounts that are not ours in the selected time range '
             'is listed in time order, with its Topics and a link to the post.</p>')

_URL = re.compile(r'https?://\S+')
# Facebook's own cut-off marker at the end of a long post ("…… 查看更多").
_SEE_MORE = re.compile(r'[\s.…]*(查看更多|See more)$', re.IGNORECASE)


def _esc(value):
    return html.escape('' if value is None else str(value), quote=True)


def script_json(value):
    """JSON that is safe inside an inline <script>.

    The post text is scraped text as written, so a post containing
    "</script>" would otherwise end the page's script block early."""
    return (json.dumps(value, ensure_ascii=False)
            .replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
            .replace('\u2028', '\\u2028').replace('\u2029', '\\u2029'))


def display_text(raw_text):
    """The post as written, for reading and searching: links removed,
    whitespace collapsed, Facebook's "查看更多" cut-off shown as "…"."""
    text = ' '.join(_URL.sub(' ', raw_text or '').split())
    shortened = _SEE_MORE.sub('', text)
    return shortened + '…' if shortened != text else text


def earliest_window_start(bounds_by_range):
    """Start of the widest window any range shows, or None if none is known."""
    starts = [parse_ts(b['start']) for b in bounds_by_range.values() if b and b.get('start')]
    starts = [s for s in starts if s and s.tzinfo]
    return min(starts) if starts else None


def _is_older(entry, keep_from):
    ts = parse_ts(entry.get('ts'))
    # A timestamp that does not parse, or has no timezone, is kept: the
    # browser decides what to do with it, exactly as before.
    return bool(keep_from and ts and ts.tzinfo and ts < keep_from)


def _annotate(entry, raw, classify):
    extra = {}
    if not entry.get('is_own'):
        text = (raw.get('raw_text') or raw.get('text')) if raw else entry.get('text')
        codes = classify(text or '')
        if codes:
            extra['tp'] = list(codes)
    shown = display_text(raw.get('raw_text')) if raw else ''
    if shown:
        extra['s'] = shown
    return {**entry, **extra}


def prepare_keyword_index(keyword_index, raw_posts, classify, keep_from=None):
    """A new list for the page: posts older than keep_from left out, every
    post given 's' and each competitor post 'tp'. Neither input is changed.

    raw_posts are cluster_topics.load_posts() rows; a keyword-index entry is
    matched to its row on (platform, handle, timestamp, cleaned text), the key
    load_posts() itself deduplicates on. An entry with no row (its CSV changed
    between the two steps) gets Topics from its cleaned text and no 's'."""
    raw_by_key = {(p['platform'], p['handle'], p['timestamp'], p['text']): p for p in raw_posts}
    prepared = []
    for entry in keyword_index:
        if _is_older(entry, keep_from):
            continue
        raw = raw_by_key.get((entry.get('platform'), entry.get('handle'), entry.get('ts'), entry.get('text')))
        prepared.append(_annotate(entry, raw, classify))
    return prepared


def topic_options(taxonomy):
    return [{'code': t['code'], 'name': t['name'], 'name_en': t.get('name_en') or ''} for t in taxonomy]


def _account_sort_key(pair):
    platform, handle = pair
    rank = PLATFORM_ORDER.index(platform) if platform in PLATFORM_ORDER else len(PLATFORM_ORDER)
    return (rank, platform, handle.lower())


def competitor_accounts(keyword_index, configured=()):
    """Every competitor account: those with posts in the index plus the
    configured ones (so a quiet account can still be picked)."""
    pairs = {(e['platform'], e['handle']) for e in keyword_index if not e.get('is_own')}
    pairs |= {tuple(pair) for pair in configured}
    return [{'platform': platform, 'handle': handle} for platform, handle in sorted(pairs, key=_account_sort_key)]


def build_competitor_watch(keyword_index, bounds_by_range, raw_posts=None):
    """(index for the page, Topic options). Never raises: if anything here
    fails the dashboard still builds, and the search works as it did before
    - keyword matches on the cleaned text only, no Topic labels."""
    try:
        from cluster_topics import build_topic_matchers, classify_post_topics, load_posts, load_topic_taxonomy
        taxonomy = load_topic_taxonomy()
        matchers = build_topic_matchers(taxonomy)
        posts = raw_posts if raw_posts is not None else load_posts()
        prepared = prepare_keyword_index(keyword_index, posts,
                                         lambda text: classify_post_topics(text, matchers),
                                         earliest_window_start(bounds_by_range))
        return prepared, topic_options(taxonomy)
    except Exception as exc:  # noqa: BLE001 - see docstring
        print(f'[WARN] Competitor Watch: Topic labels and post text skipped ({exc!r})')
        return keyword_index, []


def _topic_label(topic):
    return f"{topic['name']} · {topic['name_en']}" if topic['name_en'] else topic['name']


def render_search_panel(accounts, topics):
    """Search box, the account and Topic menus, and the results container."""
    by_platform = {}
    for account in accounts:
        by_platform.setdefault(account['platform'], []).append(account['handle'])
    account_groups = ''.join(
        f'<optgroup label="{_esc(platform)}">'
        + ''.join(f'<option value="{_esc(h)}">{_esc(h)}</option>' for h in handles)
        + '</optgroup>'
        for platform, handles in by_platform.items())

    platforms_by_handle = {}
    for account in accounts:
        platforms_by_handle.setdefault(account['handle'], []).append(account['platform'])
    suggestions = ''.join(
        f'<option value="{_esc(h)}" label="Account · {_esc(", ".join(platforms))}"></option>'
        for h, platforms in platforms_by_handle.items())
    suggestions += ''.join(
        f'<option value="{_esc(t["name"])}" label="Topic{_esc(" · " + t["name_en"]) if t["name_en"] else ""}"></option>'
        for t in topics)

    topic_select = ''
    if topics:
        topic_opts = ''.join(f'<option value="{_esc(t["name"])}">{_esc(_topic_label(t))}</option>' for t in topics)
        topic_select = (f'<select id="cw-topic-pick" aria-label="Pick a Topic">'
                        f'<option value="">Topic…</option>{topic_opts}</select>')
    return f'''
    <div class="keyword-search-bar cw-bar">
      <input type="text" id="competitor-keyword-input" list="cw-suggestions" placeholder="{_esc(PLACEHOLDER)}" autocomplete="off" aria-label="Search competitor posts">
      <select id="cw-account-pick" aria-label="Pick an account"><option value="">Account…</option>{account_groups}</select>
      {topic_select}
      <datalist id="cw-suggestions">{suggestions}</datalist>
    </div>
    <div id="competitor-results">{HINT_HTML}</div>
    '''


# Layout only - every colour is one of the page's own variables.
COMPETITOR_WATCH_CSS = """
  .cw-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
  .cw-bar input { flex: 1 1 300px; max-width: 520px; }
  .cw-bar select {
    background: var(--surface-2); color: var(--text); border: 1px solid var(--border);
    border-radius: 0; padding: 9px 10px; font-size: 14px; cursor: pointer; flex: 0 1 240px; min-width: 150px;
  }
  .cw-bar select:focus { outline: none; border-color: var(--blue); box-shadow: 0 0 0 3px var(--blue-dim); }
  .cw-summary { margin: 18px 0 10px; font-size: 14px; }
  .cw-chips { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 0 0 12px; }
  .cw-chips-label { font-size: 14px; color: var(--muted); margin-right: 4px; }
  .cw-chip {
    font: inherit; font-size: 14px; padding: 4px 10px; cursor: pointer; border-radius: 0;
    border: 1px solid var(--border); background: var(--surface); color: var(--text);
  }
  .cw-chip b { font-weight: 600; margin-left: 4px; }
  .cw-chip.active { border-color: var(--blue); color: var(--blue); background: var(--blue-dim); }
  .cw-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin: 0 0 10px; }
  .cw-table td { vertical-align: top; }
  .cw-table tr.cw-day td { background: var(--surface-2); font-weight: 700; padding-top: 7px; padding-bottom: 7px; }
  .cw-time { white-space: nowrap; font-variant-numeric: tabular-nums; color: var(--muted); }
  .cw-account { white-space: nowrap; }
  .cw-account strong { display: block; font-weight: 600; }
  .cw-topics { min-width: 9em; }
  .cw-topic { display: inline-block; border: 1px solid var(--border); padding: 1px 6px; margin: 0 4px 4px 0; white-space: nowrap; }
  .cw-post { line-height: 1.5; min-width: 16em; }
  .cw-link { white-space: nowrap; }
  .cw-more { margin-top: 12px; }
"""

_JS = r"""
  // Competitor Watch (2026-12-28, competitor_watch.py): one box for an
  // account, a Topic or a keyword. Every matching non-TrendForce post in the
  // selected range is listed in time order with its Topics and its link.
  const CW_PAGE_SIZE = 200;
  const CW_POST_CHARS = 140;
  const CW_NO_TOPIC = '-';
  const CW_HINT = __CW_HINT__;
  const CW_TOPIC_BY_CODE = Object.fromEntries(CW_TOPICS.map(t => [t.code, t]));
  // What a keyword is looked for in, per KEYWORD_POSTS entry: the post as
  // written ('s', which keeps HBM4 / 2nm) and the cleaned text, lowercased.
  // Built on the first keyword search and shared with the Sentiment tab's.
  // Cached on the function itself, so calling it never hits a TDZ error
  // whatever order the page's scripts run in.
  function keywordHaystack() {
    if (!keywordHaystack.cache) {
      keywordHaystack.cache = KEYWORD_POSTS.map(p => `${p.s || ''}\n${p.text || ''}`.toLowerCase());
    }
    return keywordHaystack.cache;
  }
  // Facebook timestamps carry microseconds; trim to milliseconds so every
  // browser's Date.parse accepts them. i points back into KEYWORD_POSTS.
  const CW_POSTS = KEYWORD_POSTS
    .map((p, i) => ({ p, i, t: Date.parse(String(p.ts).replace(/(\.\d{3})\d+/, '$1')) }))
    .filter(r => !r.p.is_own && !Number.isNaN(r.t));
  const CW_DAY_KEY = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Taipei', year: 'numeric', month: '2-digit', day: '2-digit' });
  const CW_DAY_LABEL = new Intl.DateTimeFormat('en-US', { timeZone: 'Asia/Taipei', weekday: 'short', month: 'short', day: 'numeric' });
  const CW_TIME = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Taipei', hour: '2-digit', minute: '2-digit' });
  let currentCompetitorKeyword = '';
  let cwView = { queryKey: '', range: '', narrow: '', order: 'desc', shown: CW_PAGE_SIZE };

  function cwPlural(n, word) {
    return `${n.toLocaleString('en-US')} ${word}${n === 1 ? '' : 's'}`;
  }

  function cwTopicName(code) {
    const topic = CW_TOPIC_BY_CODE[code];
    return topic ? topic.name : code;
  }

  // A pasted profile or post link counts as its account; so does "@handle".
  function cwHandleOf(text) {
    const link = text.match(/^https?:\/\/(www\.)?(x\.com|twitter\.com|facebook\.com|linkedin\.com\/(in|company))\/([^/?#]+)/i);
    return (link ? link[4] : text.replace(/^@/, '')).toLowerCase();
  }

  // Account and Topic searches are exact (case-insensitive) matches on the
  // name the menus and the box's suggestions put in the box - for a Topic its
  // Chinese name, since English ones like "Design" or "Memory" are ordinary
  // keywords too. Anything else is the keyword search this box always did.
  function cwResolve(raw) {
    const text = String(raw || '').trim();
    if (!text) return null;
    const handle = cwHandleOf(text);
    const accounts = handle ? CW_ACCOUNTS.filter(a => a.handle.toLowerCase() === handle) : [];
    if (accounts.length) {
      return { mode: 'account', key: 'a:' + handle, handle: accounts[0].handle, platforms: accounts.map(a => a.platform) };
    }
    const lower = text.toLowerCase();
    const topic = CW_TOPICS.find(t => t.name.toLowerCase() === lower);
    if (topic) return { mode: 'topic', key: 't:' + topic.code, topic };
    return { mode: 'keyword', key: 'k:' + lower, kw: lower };
  }

  function cwHit(query, r) {
    if (query.mode === 'account') return String(r.p.handle).toLowerCase() === query.handle.toLowerCase();
    if (query.mode === 'topic') return (r.p.tp || []).includes(query.topic.code);
    return keywordHaystack()[r.i].includes(query.kw);
  }

  function cwMatches(query, startMs, endMs) {
    return CW_POSTS.filter(r => r.t >= startMs && r.t <= endMs && cwHit(query, r));
  }

  // The chips answer the other half of the question: an account search shows
  // which Topics it posted (a post can carry more than one), a Topic or
  // keyword search shows which accounts posted. A chip narrows the list.
  function cwFacet(query, matches) {
    const counts = new Map();
    const add = key => counts.set(key, (counts.get(key) || 0) + 1);
    if (query.mode === 'account') {
      matches.forEach(({ p }) => (p.tp && p.tp.length ? p.tp : [CW_NO_TOPIC]).forEach(add));
      const last = code => (code === CW_NO_TOPIC ? 1 : 0);
      return [...counts]
        .map(([key, n]) => ({ key, n, label: key === CW_NO_TOPIC ? 'No Topic' : cwTopicName(key) }))
        .sort((a, b) => b.n - a.n || last(a.key) - last(b.key) || a.key.localeCompare(b.key));
    }
    matches.forEach(({ p }) => add(p.platform + '|' + p.handle));
    return [...counts]
      .map(([key, n]) => {
        const cut = key.indexOf('|');
        return { key, n, label: key.slice(cut + 1), sub: key.slice(0, cut) };
      })
      .sort((a, b) => b.n - a.n || a.label.localeCompare(b.label));
  }

  function cwNarrowHit(query, narrow, p) {
    if (!narrow) return true;
    if (query.mode !== 'account') return p.platform + '|' + p.handle === narrow;
    const codes = p.tp || [];
    return narrow === CW_NO_TOPIC ? codes.length === 0 : codes.includes(narrow);
  }

  function cwSort(rows, order) {
    const dir = order === 'asc' ? 1 : -1;
    return [...rows].sort((a, b) => (a.t - b.t) * dir
      || String(a.p.handle).localeCompare(String(b.p.handle))
      || String(a.p.url || '').localeCompare(String(b.p.url || '')));
  }

  function cwSafeUrl(url) {
    return /^https?:\/\//i.test(url || '') ? url : '';
  }

  // A long post is cut for the table. For a keyword search the cut is placed
  // around the first match, so the reason the post is listed stays visible.
  // Array.from counts characters, not UTF-16 halves, so an emoji is never split.
  function cwExcerpt(full, kw) {
    const chars = Array.from(full);
    if (chars.length <= CW_POST_CHARS) return full;
    const at = kw ? full.toLowerCase().indexOf(kw) : -1;
    const atChar = at > 0 ? Array.from(full.slice(0, at)).length : 0;
    const late = at >= 0 && atChar + Array.from(kw).length > CW_POST_CHARS - 10;
    const start = late ? Math.max(0, Math.min(atChar - 40, chars.length - CW_POST_CHARS)) : 0;
    const end = Math.min(chars.length, start + CW_POST_CHARS);
    return `${start > 0 ? '…' : ''}${chars.slice(start, end).join('').trim()}${end < chars.length ? '…' : ''}`;
  }

  function cwRow({ p, t }, kw) {
    const topics = (p.tp || []).map(code => {
      const topic = CW_TOPIC_BY_CODE[code];
      const title = topic && topic.name_en ? ` title="${escapeAttr(topic.name_en)}"` : '';
      return `<span class="cw-topic"${title}>${escapeHtml(cwTopicName(code))}</span>`;
    }).join('') || '<span class="muted">—</span>';
    const url = cwSafeUrl(p.url);
    const link = url
      ? `<a href="${escapeAttr(url)}" target="_blank" rel="noopener noreferrer">Open post</a>`
      : '<span class="muted">—</span>';
    const post = cwExcerpt(p.s || String(p.text || ''), kw);
    return `<tr><td class="cw-time">${CW_TIME.format(t)}</td>`
      + `<td class="cw-account"><strong>${escapeHtml(p.handle)}</strong><span class="muted">${escapeHtml(p.platform)}</span></td>`
      + `<td class="cw-topics">${topics}</td><td class="cw-post">${escapeHtml(post)}</td>`
      + `<td class="cw-link">${link}</td></tr>`;
  }

  // A row per Taiwan date splits the list; it counts that day's posts in the
  // whole (narrowed) result, not just the ones on this page.
  function cwTableRows(rows, shown, kw) {
    const perDay = new Map();
    rows.forEach(r => {
      const day = CW_DAY_KEY.format(r.t);
      perDay.set(day, (perDay.get(day) || 0) + 1);
    });
    let lastDay = '';
    return rows.slice(0, shown).map(r => {
      const day = CW_DAY_KEY.format(r.t);
      const head = day === lastDay ? ''
        : `<tr class="cw-day"><td colspan="5">${escapeHtml(CW_DAY_LABEL.format(r.t))} <span class="muted">· ${cwPlural(perDay.get(day), 'post')}</span></td></tr>`;
      lastDay = day;
      return head + cwRow(r, kw);
    }).join('');
  }

  function cwSummary(query, total, nAccounts) {
    const posts = cwPlural(total, 'post');
    if (query.mode === 'account') {
      return `${posts} by <b>${escapeHtml(query.handle)}</b> (${escapeHtml(query.platforms.join(', '))}) in this time range (Taiwan time).`;
    }
    const from = `from ${cwPlural(nAccounts, 'account')} in this time range (Taiwan time).`;
    if (query.mode === 'topic') {
      const en = query.topic.name_en ? ` (${escapeHtml(query.topic.name_en)})` : '';
      return `${posts} on Topic <b>${escapeHtml(query.topic.name)}</b>${en} ${from}`;
    }
    return `${posts} mention "<b>${escapeHtml(query.kw)}</b>" ${from}`;
  }

  function cwNoMatch(query) {
    if (query.mode === 'account') return `No posts from ${escapeHtml(query.handle)} in this time range.`;
    if (query.mode === 'topic') return `No non-TrendForce posts on Topic "${escapeHtml(query.topic.name)}" in this time range.`;
    return `No non-TrendForce posts mention "${escapeHtml(query.kw)}" in this time range.`;
  }

  function cwChips(query, facet, narrow, total) {
    const label = query.mode === 'account' ? 'Topics in these posts' : 'Accounts';
    const chip = (key, text, n, sub) => `<button type="button" class="cw-chip${key === narrow ? ' active' : ''}"`
      + ` data-narrow="${escapeAttr(key)}" aria-pressed="${key === narrow}">${escapeHtml(text)}`
      + `${sub ? ` <span class="muted">${escapeHtml(sub)}</span>` : ''}<b>${n.toLocaleString('en-US')}</b></button>`;
    return `<div class="cw-chips"><span class="cw-chips-label">${label}</span>${chip('', 'All', total)}`
      + `${facet.map(f => chip(f.key, f.label, f.n, f.sub)).join('')}</div>`;
  }

  function cwToolbar(order, shown, total, narrowed) {
    const btn = (value, text) => `<button type="button" data-order="${value}" class="${order === value ? 'on' : ''}"`
      + ` aria-pressed="${order === value}">${text}</button>`;
    const count = shown < total ? `Showing ${shown.toLocaleString('en-US')} of ${total.toLocaleString('en-US')}`
      : (narrowed ? cwPlural(total, 'post') : '');
    return `<div class="cw-toolbar"><span class="muted">${count}</span>`
      + `<div class="seg cw-order" role="group" aria-label="Sort order">${btn('desc', 'Newest first')}${btn('asc', 'Oldest first')}</div></div>`;
  }

  function cwSyncPickers(query) {
    const account = document.getElementById('cw-account-pick');
    const topic = document.getElementById('cw-topic-pick');
    if (account) account.value = query && query.mode === 'account' ? query.handle : '';
    if (topic) topic.value = query && query.mode === 'topic' ? query.topic.name : '';
  }

  function renderCompetitorResults(range) {
    const container = document.getElementById('competitor-results');
    if (!container) return;
    const query = cwResolve(currentCompetitorKeyword);
    cwSyncPickers(query);
    if (!query) {
      container.innerHTML = CW_HINT;
      return;
    }
    const bounds = RANGE_BOUNDS[range];
    if (!bounds) {
      container.innerHTML = '<p class="empty">No data window available for this range.</p>';
      return;
    }
    if (query.key !== cwView.queryKey) {
      cwView = { ...cwView, queryKey: query.key, range, narrow: '', shown: CW_PAGE_SIZE };
    } else if (range !== cwView.range) {
      cwView = { ...cwView, range, shown: CW_PAGE_SIZE };
    }
    const matches = cwMatches(query, Date.parse(bounds.start), Date.parse(bounds.end));
    if (matches.length === 0) {
      container.innerHTML = `<p class="empty">${cwNoMatch(query)}</p>`;
      return;
    }
    const facet = cwFacet(query, matches);
    const narrow = facet.some(f => f.key === cwView.narrow) ? cwView.narrow : '';
    const rows = cwSort(matches.filter(r => cwNarrowHit(query, narrow, r.p)), cwView.order);
    const shown = Math.min(cwView.shown, rows.length);
    const nAccounts = new Set(matches.map(r => r.p.platform + '|' + r.p.handle)).size;
    const more = rows.length > shown
      ? `<button type="button" class="btn cw-more">Show ${Math.min(CW_PAGE_SIZE, rows.length - shown)} more</button>` : '';
    container.innerHTML = `<p class="cw-summary">${cwSummary(query, matches.length, nAccounts)}</p>`
      + cwChips(query, facet, narrow, matches.length)
      + cwToolbar(cwView.order, shown, rows.length, Boolean(narrow))
      + '<div class="table-wrap"><table class="cw-table"><thead><tr><th>Time</th><th>Account</th><th>Topics</th>'
      + `<th>Post</th><th>Link</th></tr></thead><tbody>${cwTableRows(rows, shown, query.mode === 'keyword' ? query.kw : '')}</tbody></table></div>`
      + more;
  }

  function cwRerender() {
    renderCompetitorResults(document.getElementById('range-select').value);
  }

  document.getElementById('competitor-results')?.addEventListener('click', e => {
    const chip = e.target.closest('.cw-chip');
    const orderBtn = e.target.closest('.cw-order button');
    const more = e.target.closest('.cw-more');
    if (chip) {
      const key = chip.dataset.narrow;
      cwView = { ...cwView, narrow: key === cwView.narrow ? '' : key, shown: CW_PAGE_SIZE };
    } else if (orderBtn) {
      cwView = { ...cwView, order: orderBtn.dataset.order, shown: CW_PAGE_SIZE };
    } else if (more) {
      cwView = { ...cwView, shown: cwView.shown + CW_PAGE_SIZE };
    } else {
      return;
    }
    cwRerender();
  });

  function cwPick(value) {
    const input = document.getElementById('competitor-keyword-input');
    if (input) input.value = value;
    currentCompetitorKeyword = value;
    cwRerender();
  }

  // Picking from a menu fills the box; picking its blank first entry clears
  // the search if that menu's kind of search is the one showing.
  [['cw-account-pick', 'account'], ['cw-topic-pick', 'topic']].forEach(([id, mode]) => {
    document.getElementById(id)?.addEventListener('change', e => {
      if (e.target.value) cwPick(e.target.value);
      else if (cwResolve(currentCompetitorKeyword)?.mode === mode) cwPick('');
    });
  });
"""

COMPETITOR_WATCH_JS = _JS.replace('__CW_HINT__', json.dumps(HINT_HTML, ensure_ascii=False))
