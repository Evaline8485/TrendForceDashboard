"""
The TrendForce part of the Sentiment tab's "Topic x time heatmap" panel
(2026-12-29): two rows on top of the heatmap - posts by others that name
TrendForce, on X and on LinkedIn - and under it the list of who wrote them,
with links. mentions.py prepares the data (mentions_data/scored.json).

generate_dashboard.py uses, per time range, heatmap_rows() and render_block(),
and once for the page page_data(), MENTIONS_CSS and MENTIONS_JS. The list is
drawn in the browser from page_data() because the ranges share most of their
posts: a month of them once per range and per sort order would be far bigger.

This page is public, so it only gets what a reader needs: name, profile link,
post link, an excerpt of at most 140 characters. Every link is checked and all
text is escaped - it was written by strangers.

Stdlib only, like hot_news_render.py, so it can never stop the dashboard from
building.
"""
import html
import json
import os
import re
from bisect import bisect_left
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
SCORED_FILE = os.path.join(BASE, 'mentions_data', 'scored.json')
TAIWAN_TZ = timezone(timedelta(hours=8))

PLATFORMS = ('X', 'LinkedIn')
SAFE_LINK = {'X': 'https://x.com/', 'LinkedIn': 'https://www.linkedin.com/'}
TONE_CODES = {'positive': 'p', 'neutral': 'n', 'negative': 'g'}

EXCERPT_CHARS = 140
POSTS_PER_ACCOUNT = 3
TOPICS_PER_POST = 2
# Everyone is listed up to this many accounts on a platform (a day has about
# 150 on X). A month has thousands; then the top ones by each sort order.
LIST_ALL_UP_TO = 300
TOP_PER_ORDER = 60
# A range ends at a post (the latest one of the accounts we track when it was
# worked out); that post is in it.
END_INCLUDED = timedelta(seconds=1)

NAME_RE = re.compile(r'trendforce|集邦|트렌드\s?포스|トレンド・?フォース|\b(?-i:Trend Force)\b', re.IGNORECASE)
_LINK = re.compile(r'https?://\S+')


def _esc(value):
    return html.escape('' if value is None else str(value), quote=True)


def _time(iso):
    """A time from a file; one that names no zone is UTC."""
    when = datetime.fromisoformat(iso.replace('Z', '+00:00'))
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _taiwan(when):
    return when.astimezone(TAIWAN_TZ).strftime('%b %-d, %H:%M')


def _count(n, word):
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def _prepare(post):
    """The post with its time and engagement worked out, or None if it can't
    be shown: a link that is not a plain link to its own platform, or a field
    that is not what the rest of this file expects."""
    platform = post.get('platform')
    if (platform not in SAFE_LINK or not str(post.get('url')).startswith(SAFE_LINK[platform])
            or not isinstance(post.get('author'), str) or not isinstance(post.get('text'), str)
            or post.get('tone') not in (None, *TONE_CODES)):
        return None
    profile = str(post.get('author_url') or '')
    return {**post,
            'handle': str(post.get('handle') or ''),
            'at': _time(post['posted_at']),
            'engagement': sum(post.get(k) or 0 for k in ('likes', 'reposts', 'comments')),
            'author_url': profile if profile.startswith(SAFE_LINK[platform]) else ''}


def _with_profile_links(posts):
    """A LinkedIn group post comes without its author's profile link. Take it
    from another post under the same name, if that name has only one link -
    otherwise one person would be listed twice."""
    links = {}
    for p in posts:
        if p['author_url']:
            links.setdefault((p['platform'], p['author']), set()).add(p['author_url'])

    def link(p):
        known = links.get((p['platform'], p['author']), set())
        return min(known) if len(known) == 1 and not (p['author_url'] or p['handle']) else p['author_url']

    return [{**p, 'author_url': link(p)} for p in posts]


def load_mentions(path=SCORED_FILE):
    """{'platforms': ..., 'posts': oldest first}, or None when there is
    nothing to show. Never raises: the rest of the page must still build."""
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding='utf-8') as f:
            scored = json.load(f)
        platforms = {name: {'last_checked': _time(info['last_checked']),
                            'coverage': [(_time(a), _time(b)) for a, b in info['coverage']]}
                     for name, info in scored['platforms'].items() if name in PLATFORMS and info.get('last_checked')}
        posts = sorted(_with_profile_links(list(filter(None, map(_prepare, scored['posts'])))), key=lambda p: p['at'])
        return {'platforms': platforms, 'posts': [p for p in posts if p['platform'] in platforms]} if platforms else None
    except Exception as exc:  # noqa: BLE001 - see docstring
        print(f'[WARN] TrendForce mentions left out of the page ({exc!r})')
        return None


def _between(posts, start, end):
    """posts (oldest first) from start up to, not including, end."""
    return posts[bisect_left(posts, start, key=lambda p: p['at']):bisect_left(posts, end, key=lambda p: p['at'])]


def _account_key(post):
    return (post['platform'], (post.get('handle') or post['author_url'] or post['author']).lower())


def _by_account(posts):
    accounts = {}
    for p in posts:
        accounts.setdefault(_account_key(p), []).append(p)
    return accounts


def _net_tone(posts):
    """Positive minus negative, in percent of the posts whose tone could be
    read; None if there are none."""
    tones = [p['tone'] for p in posts if p.get('tone')]
    return round((tones.count('positive') - tones.count('negative')) / len(tones) * 100, 1) if tones else None


def heatmap_rows(mentions, curve):
    """One row per platform for render_topic_heatmap(), on the same time slots
    as the topic rows. 'partial' marks a slot the search has not (yet) read
    completely, so an empty cell is not mistaken for "nobody mentioned us"."""
    if not mentions or not curve:
        return []
    rows = []
    for platform, info in mentions['platforms'].items():
        own = [p for p in mentions['posts'] if p['platform'] == platform]
        cells = []
        for slot in curve:
            start, end = _time(slot['bucket_start']), _time(slot['bucket_end'])
            posts = _between(own, start, end + END_INCLUDED if slot is curve[-1] else end)
            accounts = sorted(_by_account(posts).values(), key=lambda a: -sum(p['engagement'] for p in a))
            cells.append({
                'volume': len(posts),
                'net_sentiment': _net_tone(posts),
                'accounts': len(accounts),
                'top_accounts': [a[-1]['author'] for a in accounts[:3]],
                'partial': not any(a <= start and end <= b for a, b in info['coverage']),
            })
        rows.append({'label': platform, 'cells': cells})
    return rows


def cell_title(platform, cell, slot_end):
    lines = [f'TrendForce named on {platform} · {slot_end}']
    if cell['volume']:
        tone = 'tone not read' if cell['net_sentiment'] is None else f"net sentiment {cell['net_sentiment']:+.0f}"
        lines += [f"{_count(cell['volume'], 'post')} from {_count(cell['accounts'], 'account')} · {tone}",
                  'Most engagement: ' + ', '.join(cell['top_accounts'])]
    else:
        lines.append('No posts found')
    if cell['partial']:
        lines.append('Not every post of this time slot was collected')
    return '\n'.join(lines)


def excerpt(text):
    """At most EXCERPT_CHARS characters around the first place the text names
    TrendForce, without links and line breaks, cut between words."""
    plain = ' '.join(_LINK.sub(' ', text or '').split())
    if len(plain) <= EXCERPT_CHARS:
        return plain
    named = NAME_RE.search(plain)
    late = named is not None and named.end() > EXCERPT_CHARS - 20
    start = max(min(named.start() - 50, len(plain) - EXCERPT_CHARS), 0) if late else 0
    if start:
        space = plain.find(' ', start, start + 20)
        start = space + 1 if space != -1 else start
    end = min(start + EXCERPT_CHARS, len(plain))
    if end < len(plain) and plain[end - 1:end + 1].isascii() and plain[end - 1:end + 1].isalnum():  # inside a word
        space = plain.rfind(' ', end - 20, end)
        end = space if space != -1 else end
    return ('…' if start else '') + plain[start:end].strip() + ('…' if end < len(plain) else '')


def _shown_posts(posts):
    """The newest post and the ones with the most engagement, newest first."""
    newest, rest = posts[-1], posts[:-1]
    top = sorted(rest, key=lambda p: -p['engagement'])[:POSTS_PER_ACCOUNT - 1]
    return sorted([newest, *top], key=lambda p: p['at'], reverse=True)


def _listed(accounts):
    """All accounts, or on a busy platform the top ones by each sort order
    (the same orders as tfmRows() in MENTIONS_JS, ties included)."""
    if len(accounts) <= LIST_ALL_UP_TO:
        return accounts
    orders = (lambda a: (a['engagement'], a['latest']), lambda a: (a['n'], a['engagement'], a['latest']), lambda a: a['latest'])
    keep = {id(a) for order in orders for a in sorted(accounts, key=order, reverse=True)[:TOP_PER_ORDER]}
    return [a for a in accounts if id(a) in keep]


def _ranked_accounts(posts, start, end):
    """Per platform: every account with a post in the window, and its totals."""
    accounts = [{'platform': platform, 'posts': own, 'n': len(own), 'latest': own[-1]['at'],
                 'engagement': sum(p['engagement'] for p in own)}
                for (platform, _), own in _by_account(_between(posts, start, end + END_INCLUDED)).items()]
    return {name: [a for a in accounts if a['platform'] == name] for name in PLATFORMS}


def _post_entry(post):
    entry = {'t': int(post['at'].timestamp() * 1000), 'u': post['url'], 'x': excerpt(post['text'])}
    if post.get('tone'):
        entry['s'] = TONE_CODES[post['tone']]
    if post.get('topics'):
        entry['k'] = post['topics'][:TOPICS_PER_POST]
    if post.get('how') not in (None, 'text'):
        entry['h'] = post['how']
    elif not NAME_RE.search(entry['x']):  # a very long post, saved without the part that names us
        entry['h'] = 'below'
    return entry


def page_data(mentions, windows):
    """What the list needs, for script_json(): 'posts' and 'accounts' once,
    and per range [account, posts, engagement, [post, ...]] rows that point
    into them. windows is {range: {'start': iso, 'end': iso} or None}."""
    posts, accounts, ranges = [], [], {}
    post_at, account_at = {}, {}
    if not mentions:
        return {'posts': posts, 'accounts': accounts, 'ranges': ranges}

    def post_index(post):
        if post['url'] not in post_at:
            post_at[post['url']] = len(posts)
            posts.append(_post_entry(post))
        return post_at[post['url']]

    def account_index(account):
        latest = account['posts'][-1]
        key = _account_key(latest)
        if key not in account_at:
            account_at[key] = len(accounts)
            named = next((p for p in reversed(account['posts']) if p['author'] != p.get('handle')), latest)
            accounts.append({'p': latest['platform'], 'n': named['author'], 'h': latest.get('handle') or '',
                             'u': latest['author_url']})
        return account_at[key]

    for range_key, window in windows.items():
        if not window:
            continue
        ranked = _ranked_accounts(mentions['posts'], _time(window['start']), _time(window['end']))
        ranges[range_key] = [[account_index(a), a['n'], a['engagement'], [post_index(p) for p in _shown_posts(a['posts'])]]
                             for platform in PLATFORMS for a in _listed(ranked[platform])]
    return {'posts': posts, 'accounts': accounts, 'ranges': ranges}


def _notes(mentions, ranked, end):
    """When the searches ran, what this range leaves out, and from when on
    they are complete."""
    infos = mentions['platforms'].items()
    searched = ' and '.join(f'{name} at {_taiwan(info["last_checked"])}' for name, info in infos)
    complete = ' and '.join(f'{_taiwan(info["coverage"][-1][0])} on {name}' for name, info in infos if info['coverage'])
    lines = [f'Public posts by anyone, not only the accounts we track; our own accounts are left out. '
             f'Last searched {searched} (Taiwan time).']
    newer = sum(p['at'] >= end + END_INCLUDED for p in mentions['posts'])
    if newer:
        lines.append(f'This time range ends at {_taiwan(end)}, so {_count(newer, "newer post")} '
                     f'{"is" if newer == 1 else "are"} not in it yet.')
    lines += [f'{name} has {len(accounts):,} accounts in this time range. The list has the {TOP_PER_ORDER} with the most '
              f'engagement, the {TOP_PER_ORDER} with the most posts and the {TOP_PER_ORDER} with the newest posts.'
              for name, accounts in ranked.items() if len(accounts) > LIST_ALL_UP_TO]
    if complete:
        lines.append(f'All posts are collected since {complete}. Older ones are only part of what was posted: '
                     'those with many likes, and those by accounts we track.')
    lines.append('Engagement is likes, reposts and comments when the post was last seen. Tone is the tone of the post, '
                 'read in English and Chinese only - not an opinion about TrendForce.')
    return ''.join(f'<p class="muted">{_esc(line)}</p>' for line in lines)


def _button(attr, value, label, on):
    return (f'<button type="button" data-{attr}="{value}" class="{"on" if on else ""}" '
            f'aria-pressed="{"true" if on else "false"}">{_esc(label)}</button>')


SORT_ORDERS = (('eng', 'Most engagement'), ('n', 'Most posts'), ('new', 'Newest'))


def render_block(mentions, range_key, window):
    """The list's frame for one time range; MENTIONS_JS fills it in."""
    if not mentions or not window:
        return ''
    end = _time(window['end'])
    ranked = _ranked_accounts(mentions['posts'], _time(window['start']), end)
    notes = f'<div class="tfm-notes">{_notes(mentions, ranked, end)}</div>'
    n_posts = {name: sum(a['n'] for a in ranked[name]) for name in mentions['platforms']}
    head = '<h4 class="tfm-title">Who mentioned TrendForce</h4>'
    if not any(n_posts.values()):
        return (f'<div class="tfm">{head}<p class="empty">No posts naming TrendForce were found in this time range.</p>'
                f'{notes}</div>')
    n_accounts = sum(len(ranked[name]) for name in n_posts)
    parts = ', '.join(f'{_count(n, "post")} on {name}' for name, n in n_posts.items())
    filters = _button('platform', '', f'All {n_accounts:,}', True) + ''.join(
        _button('platform', name, f'{name} {len(ranked[name]):,}', False) for name in n_posts)
    orders = ''.join(_button('order', key, label, key == 'eng') for key, label in SORT_ORDERS)
    return f'''
    <div class="tfm" data-range="{_esc(range_key)}">
      {head}
      <p class="tfm-summary"><b>{_count(n_accounts, "account")}</b> in this time range: {parts}.</p>
      <div class="tfm-toolbar">
        <div class="seg tfm-platforms" role="group" aria-label="Platform">{filters}</div>
        <div class="seg tfm-orders" role="group" aria-label="Sort by">{orders}</div>
      </div>
      <div class="tfm-list"></div>
      <div class="tfm-foot"><button type="button" class="btn tfm-more" hidden>Show more</button><span class="muted tfm-shown"></span></div>
      {notes}
    </div>'''


# Layout only - every colour is one of the page's own variables.
MENTIONS_CSS = """
  .heatmap-group-label { font-size: 14px; font-weight: 600; fill: var(--muted); }
  .heatmap-partial { fill: none; stroke: var(--muted-dim); stroke-width: 1; stroke-dasharray: 3 3; pointer-events: none; }
  .legend-dashed { display: inline-block; width: 14px; height: 10px; border: 1px dashed var(--muted-dim); margin-right: 5px; vertical-align: middle; }
  .tfm { border-top: 1px solid var(--border); margin-top: 18px; padding-top: 16px; }
  .tfm-title { margin: 0; font-size: 16px; font-weight: 600; }
  .tfm-summary { margin: 6px 0 12px; font-size: 14px; }
  .tfm-toolbar { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 4px; }
  .tfm-toolbar .seg { flex-wrap: wrap; }
  .tfm-row { display: grid; grid-template-columns: minmax(0, 250px) minmax(0, 1fr); gap: 4px 20px; padding: 12px 0; border-bottom: 1px solid var(--border-soft); font-size: 14px; }
  .tfm-who { overflow-wrap: anywhere; line-height: 1.5; }
  .tfm-who strong { font-weight: 600; }
  .tfm-who .muted { display: block; }
  .tfm-posts { list-style: none; margin: 0; padding: 0; }
  .tfm-posts li { line-height: 1.55; overflow-wrap: anywhere; }
  .tfm-posts li + li { margin-top: 8px; }
  .tfm-meta { color: var(--muted); font-variant-numeric: tabular-nums; }
  .tfm-tone-p { color: var(--green); } .tfm-tone-g { color: var(--red); } .tfm-tone-n { color: var(--muted); }
  .tfm-posts a { color: var(--text); text-decoration: none; }
  .tfm-posts a:hover, .tfm-posts a:focus-visible { color: var(--blue); text-decoration: underline; }
  .tfm-posts a b { font-weight: 700; }
  .tfm-foot { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin-top: 12px; }
  .tfm-notes { margin-top: 14px; }
  .tfm-notes p { margin: 0 0 4px; line-height: 1.5; }
  @media (max-width: 720px) {
    .tfm-row { grid-template-columns: minmax(0, 1fr); }
    .tfm-toolbar .seg button { padding: 6px 9px; }  /* three on one line of a phone */
  }
"""

MENTIONS_JS = r"""
  // Who mentioned TrendForce (2026-12-29, mentions_view.py). The frame, its
  // buttons and its counts come with the range's HTML; this fills the list.
  // The chosen platform and order stay when the range changes.
  const TFM_PAGE_SIZE = 10;
  const TFM_TONES = { p: 'Positive', n: 'Neutral', g: 'Negative' };
  const TFM_HOW = { article: 'in an X Article', link: 'in the linked page', quote: 'quoting our post', reply: 'replying to us', below: 'named further down' };
  const TFM_NAME = /(TrendForce|Trend Force|集邦(?:科技|咨询|諮詢)?|트렌드\s?포스|トレンド・?フォース)/gi;
  const TFM_TIME = new Intl.DateTimeFormat('en-US', { timeZone: 'Asia/Taipei', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
  const TFM_TOPIC_NAME = Object.fromEntries(CW_TOPICS.map(t => [t.code, t.name]));
  let tfmView = { platform: '', order: 'eng', shown: TFM_PAGE_SIZE };

  function tfmCount(n, word) {
    return `${n.toLocaleString('en-US')} ${word}${n === 1 ? '' : 's'}`;
  }

  function tfmSafeUrl(url) {
    return /^https:\/\/(x\.com|www\.linkedin\.com)\//.test(url || '') ? url : '';
  }

  function tfmLink(url, inner) {
    const safe = tfmSafeUrl(url);
    return safe ? `<a href="${escapeAttr(safe)}" target="_blank" rel="noopener noreferrer">${inner}</a>` : inner;
  }

  // Rows of the selected platform, in the selected order. An account's posts
  // are newest first, so the first one is its latest.
  function tfmRows(range, platform, order) {
    const latest = row => MENTIONS.posts[row[3][0]].t;
    const orders = {
      eng: (a, b) => b[2] - a[2] || latest(b) - latest(a),
      n: (a, b) => b[1] - a[1] || b[2] - a[2] || latest(b) - latest(a),
      new: (a, b) => latest(b) - latest(a),
    };
    return (MENTIONS.ranges[range] || [])
      .filter(row => !platform || MENTIONS.accounts[row[0]].p === platform)
      .sort(orders[order]);
  }

  function tfmPost(post) {
    const tone = post.s ? ` · <span class="tfm-tone-${post.s}">${TFM_TONES[post.s]}</span>` : '';
    const how = post.h && TFM_HOW[post.h] ? ` · ${TFM_HOW[post.h]}` : '';
    const topics = (post.k || []).map(code => TFM_TOPIC_NAME[code]).filter(Boolean).map(name => ` · ${escapeHtml(name)}`).join('');
    const text = escapeHtml(post.x).replace(TFM_NAME, '<b>$1</b>') || 'Open post';
    return `<li><span class="tfm-meta">${TFM_TIME.format(post.t)}${tone}${how}${topics}</span><br>${tfmLink(post.u, text)}</li>`;
  }

  function tfmRow([accountAt, n, engagement, postsAt]) {
    const account = MENTIONS.accounts[accountAt];
    const handle = account.h ? `@${escapeHtml(account.h)} · ` : '';
    const more = n > postsAt.length ? `<li class="muted">and ${tfmCount(n - postsAt.length, 'more post')}</li>` : '';
    return `<div class="tfm-row"><div class="tfm-who"><strong>${tfmLink(account.u, escapeHtml(account.n))}</strong>`
      + `<span class="muted">${handle}${escapeHtml(account.p)}</span>`
      + `<span class="muted">${tfmCount(n, 'post')} · ${engagement.toLocaleString('en-US')} engagement</span></div>`
      + `<ul class="tfm-posts">${postsAt.map(at => tfmPost(MENTIONS.posts[at])).join('')}${more}</ul></div>`;
  }

  function renderMentions() {
    const block = document.querySelector('.tfm[data-range]');
    if (!block) return;
    const rows = tfmRows(block.dataset.range, tfmView.platform, tfmView.order);
    const shown = rows.slice(0, tfmView.shown);
    const press = (selector, key, value) => block.querySelectorAll(selector).forEach(b => {
      b.classList.toggle('on', b.dataset[key] === value);
      b.setAttribute('aria-pressed', String(b.dataset[key] === value));
    });
    press('.tfm-platforms button', 'platform', tfmView.platform);
    press('.tfm-orders button', 'order', tfmView.order);
    block.querySelector('.tfm-list').innerHTML = shown.map(tfmRow).join('')
      || `<p class="empty">No posts on ${escapeHtml(tfmView.platform)} name TrendForce in this time range.</p>`;
    block.querySelector('.tfm-more').hidden = shown.length >= rows.length;
    block.querySelector('.tfm-shown').textContent = rows.length ? `Showing ${shown.length.toLocaleString('en-US')} of ${tfmCount(rows.length, 'account')}` : '';
  }

  // Delegated: the block is replaced with every range switch.
  document.getElementById('sentiment-content').addEventListener('click', e => {
    const button = e.target.closest('.tfm button');
    if (!button) return;
    const { platform, order } = button.dataset;
    if (platform !== undefined) tfmView = { ...tfmView, platform, shown: TFM_PAGE_SIZE };
    else if (order !== undefined) tfmView = { ...tfmView, order, shown: TFM_PAGE_SIZE };
    else tfmView = { ...tfmView, shown: tfmView.shown + TFM_PAGE_SIZE };
    renderMentions();
  });
"""
