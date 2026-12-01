"""
Hot News source pages: fetch + parse the 13 news/research pages the Hot News
tab draws from (replaced the Topic Gaps tab on 2026-12-01).

Every page is plain HTTP - no browser, nothing pops up on screen - so the
whole thing runs quietly inside the launchd pipeline jobs. Parsers are pure
functions (text in, article dicts out) so tests can feed them small
hand-written samples instead of hitting the network.

Article dict (what every parser returns):
  url            canonical link (the store's key)
  outlet         display name of the publication ("Tom's Hardware", ...)
  page           SOURCES key of the page that listed it
  title, summary original-language headline and lede/description
  lang           'en' or 'ko'
  published_utc  ISO 8601 UTC
  precision      'exact' (minute-level time) or 'date' (day only)
  section        site section from the URL / page, used by the classifier
  extra          source-specific fields (Naver: broker, item, read_count)

Times: The Register/Tom's/Nikkei/CNBC/KED/FT give real timestamps. Naver
research only gives a date, so it's marked precision='date' and hot_news.py
estimates a time from when the report was first seen.
"""
import html as html_lib
import json
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

import requests
from bs4 import BeautifulSoup

KST = timezone(timedelta(hours=9))
USER_AGENT = ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
REQUEST_TIMEOUT = 25
RETRY_PAUSE_SECONDS = 3
BACKFILL_PAUSE_SECONDS = 1.0
NAVER_PAGE_SIZE = 60
NAVER_PAGES_PER_RUN = 2
NAVER_API = 'https://m.stock.naver.com/front-api/research/list'
TOMS_RSS = 'https://www.tomshardware.com/feeds.xml'
ATOM_NS = 'http://www.w3.org/2005/Atom'

# key -> page metadata. 'url' is the page the user named; 'fetch_url' is what
# is actually requested when that differs (an RSS feed or JSON API behind a
# JS-rendered page). Order = display order in the source check table.
SOURCES = [
    {'key': 'naver_company', 'label': 'Naver 研報｜個股', 'outlet': 'Naver 研報',
     'url': 'https://stock.naver.com/research/company', 'kind': 'naver', 'category': 'company'},
    {'key': 'naver_industry', 'label': 'Naver 研報｜產業', 'outlet': 'Naver 研報',
     'url': 'https://stock.naver.com/research/industry', 'kind': 'naver', 'category': 'industry'},
    {'key': 'nikkei_tech', 'label': 'Nikkei Asia｜Tech', 'outlet': 'Nikkei Asia',
     'url': 'https://asia.nikkei.com/business/tech', 'kind': 'nikkei'},
    {'key': 'cnbc_tech', 'label': 'CNBC｜Technology', 'outlet': 'CNBC',
     'url': 'https://www.cnbc.com/technology/', 'kind': 'rss',
     'fetch_url': 'https://www.cnbc.com/id/19854910/device/rss/rss.html'},
    {'key': 'register_all', 'label': 'The Register｜綜合', 'outlet': 'The Register',
     'url': 'https://www.theregister.com/', 'kind': 'rss',
     'fetch_url': 'https://www.theregister.com/headlines.atom'},
    {'key': 'register_storage', 'label': 'The Register｜Storage（記憶體）', 'outlet': 'The Register',
     'url': 'https://www.theregister.com/on_prem/storage/', 'kind': 'register_section', 'section': 'storage'},
    {'key': 'register_systems', 'label': 'The Register｜Systems（系統）', 'outlet': 'The Register',
     'url': 'https://www.theregister.com/on_prem/systems/', 'kind': 'register_section', 'section': 'systems'},
    {'key': 'toms_semis', 'label': "Tom's Hardware｜Semiconductors（半導體）", 'outlet': "Tom's Hardware",
     'url': 'https://www.tomshardware.com/tech-industry/manufacturing/semiconductors', 'kind': 'toms',
     'paged': True},
    {'key': 'toms_news', 'label': "Tom's Hardware｜News", 'outlet': "Tom's Hardware",
     'url': 'https://www.tomshardware.com/news', 'kind': 'toms'},
    {'key': 'toms_industry', 'label': "Tom's Hardware｜Tech Industry（綜合）", 'outlet': "Tom's Hardware",
     'url': 'https://www.tomshardware.com/tech-industry', 'kind': 'toms'},
    {'key': 'ked_companies', 'label': 'KED Global｜Companies（韓經）', 'outlet': 'KED Global',
     'url': 'https://www.kedglobal.com/Companies/newsList/ked001000000', 'kind': 'ked'},
    # FT's section pages answer automated requests with 403; FT's own RSS
    # for the same sections (?format=rss) is open and carries ~25 items.
    {'key': 'ft_markets', 'label': 'FT｜Markets', 'outlet': 'Financial Times',
     'url': 'https://www.ft.com/markets', 'kind': 'rss',
     'fetch_url': 'https://www.ft.com/markets?format=rss'},
    {'key': 'ft_technology', 'label': 'FT｜Technology', 'outlet': 'Financial Times',
     'url': 'https://www.ft.com/technology', 'kind': 'rss',
     'fetch_url': 'https://www.ft.com/technology?format=rss'},
]
SOURCE_BY_KEY = {s['key']: s for s in SOURCES}


# --- small helpers -----------------------------------------------------
def _clean(text):
    """Collapse whitespace and strip tags/entities from feed descriptions."""
    if not text:
        return ''
    text = re.sub(r'<[^>]+>', ' ', text)
    text = html_lib.unescape(text)
    return re.sub(r'\s+', ' ', text).strip()


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='seconds')


def _parse_iso(value, default_tz=timezone.utc):
    """'2026-11-30T13:25:33Z', '2026-12-01T02:15:24+01:00' or KED's
    '2026-11-30 15:39:56' (KST, no offset)."""
    if not value:
        return None
    value = value.strip().replace('Z', '+00:00')
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=default_tz)
    return dt


def canonical_url(url):
    """FT feed links carry a per-feed tracking query (?syn-...=1); drop it so
    the same story from FT Markets and FT Technology is one article."""
    if 'ft.com/content/' in url:
        return url.split('?', 1)[0]
    return url


def _url_section(url):
    m = re.match(r'https?://[^/]+/([^/?#]+)', url or '')
    return m.group(1).lower() if m else ''


def _article(url, page_key, title, summary, published, precision='exact', lang='en',
             section='', extra=None):
    return {
        'url': url,
        'outlet': SOURCE_BY_KEY[page_key]['outlet'],
        'page': page_key,
        'title': _clean(title),
        'summary': _clean(summary)[:600],
        'lang': lang,
        'published_utc': _iso(published),
        'precision': precision,
        'section': section or _url_section(url),
        'extra': extra or {},
    }


# --- parsers -----------------------------------------------------------
def parse_naver(json_text, page_key):
    """m.stock.naver.com research list API. Only a writeDate (KST day), so
    published_utc is 08:00 KST that day as a placeholder (Korean brokers
    publish in the morning); hot_news.py refines it from first-seen time."""
    data = json.loads(json_text)
    if not data.get('isSuccess', True):
        raise ValueError(f"Naver API error: {data.get('message')}")
    out = []
    for r in data.get('result') or []:
        write_date = r.get('writeDate')
        url = r.get('endUrl')
        if not (write_date and url and r.get('title')):
            continue
        day = datetime.strptime(write_date, '%Y-%m-%d').replace(tzinfo=KST)
        item = r.get('itemName') or ''
        title = f"[{item}] {r['title']}" if item else r['title']
        try:
            reads = int(str(r.get('readCount') or '0').replace(',', ''))
        except ValueError:
            reads = 0
        out.append(_article(
            url, page_key, title, '', day + timedelta(hours=8), precision='date', lang='ko',
            section=r.get('category') or '',
            extra={'broker': r.get('brokerName') or '', 'item': item,
                   'read_count': reads, 'write_date': write_date}))
    return out


def parse_nikkei(html_text, page_key='nikkei_tech'):
    """Nikkei Asia embeds every card's data (headline, subhead, epoch
    displayDate) in __NEXT_DATA__ - more reliable than the rendered
    '2 hours ago' labels."""
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html_text, re.S)
    if not m:
        raise ValueError('Nikkei: __NEXT_DATA__ not found (page layout changed?)')
    found = {}

    def walk(node):
        if isinstance(node, dict):
            if isinstance(node.get('displayDate'), int) and node.get('path') and node.get('headline'):
                found[node['path']] = node
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(json.loads(m.group(1)))
    out = []
    for path, node in found.items():
        url = 'https://asia.nikkei.com' + path
        published = datetime.fromtimestamp(node['displayDate'], tz=timezone.utc)
        section = path.strip('/').split('/')
        out.append(_article(url, page_key, node['headline'], node.get('subhead') or '', published,
                            section='/'.join(section[:2])))
    return out


def _rfc822(value):
    """RSS pubDate -> aware datetime. '-0000' means 'zone unknown' and
    parses naive; treat it as UTC rather than the Mac's local time."""
    dt = parsedate_to_datetime(value.strip())
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def parse_rss(xml_text, page_key):
    """RSS 2.0 (CNBC, The Register's headlines feed, Tom's feeds.xml, FT),
    or Atom - The Register's feed is named headlines.atom and serves RSS
    today, so both are accepted in case it switches back."""
    root = ElementTree.fromstring(xml_text.encode('utf-8') if isinstance(xml_text, str) else xml_text)
    if root.tag == f'{{{ATOM_NS}}}feed':
        return _parse_atom(root, page_key)
    out = []
    for item in root.iter('item'):
        link = canonical_url((item.findtext('link') or '').strip())
        title = item.findtext('title') or ''
        pub = item.findtext('pubDate')
        if not (link and title and pub):
            continue
        try:
            published = _rfc822(pub)
        except (TypeError, ValueError):
            continue
        out.append(_article(link, page_key, title, item.findtext('description') or '', published,
                            section=_url_section(link)))
    return out


def _parse_atom(root, page_key):
    ns = {'a': ATOM_NS}
    out = []
    for entry in root.findall('a:entry', ns):
        link_el = entry.find("a:link[@rel='alternate']", ns) or entry.find('a:link', ns)
        link = canonical_url((link_el.get('href') if link_el is not None else '') or '')
        title = entry.findtext('a:title', '', ns)
        published = _parse_iso(entry.findtext('a:published', '', ns) or entry.findtext('a:updated', '', ns))
        if not (link and title and published):
            continue
        summary = entry.findtext('a:summary', '', ns) or entry.findtext('a:content', '', ns)
        out.append(_article(link, page_key, title, summary, published, section=_url_section(link)))
    return out


def parse_register_section(html_text, page_key, section):
    """The Register section pages. Each <article> carries data-section and an
    exact <time datetime>; sidebar cards from other sections are dropped
    (the general RSS feed already covers those) and so is sponsored copy."""
    soup = BeautifulSoup(html_text, 'html.parser')
    out = []
    for art in soup.find_all('article'):
        if (art.get('data-section') or '').lower() != section:
            continue
        link = art.find('a', href=True)
        stamp = art.find('time')
        heading = art.find(['h1', 'h2', 'h3', 'h4'])
        if not (link and stamp and heading):
            continue
        url = link['href']
        if '/sponsored-' in url:
            continue
        published = _parse_iso(stamp.get('datetime'))
        if not published:
            continue
        sub = art.find('p', class_='subtitle')
        out.append(_article(url, page_key, heading.get_text(' ', strip=True),
                            sub.get_text(' ', strip=True) if sub else '', published,
                            section=_url_section(url),
                            extra={'tags': art.get('data-tag') or ''}))
    return out


def parse_toms_listing(html_text, page_key):
    """Tom's Hardware: the 'latest' list (div.listingResult) plus the widget
    lists (li.wdn-listv2-item) on the Tech Industry hub."""
    soup = BeautifulSoup(html_text, 'html.parser')
    out = []
    for card in soup.select('div.listingResult'):
        link = card.find('a', class_='article-link', href=True)
        name = card.find(class_='article-name')
        stamp = card.find('time')
        if not (link and name and stamp):
            continue
        published = _parse_iso(stamp.get('datetime'))
        if not published:
            continue
        syn = card.find('p', class_='synopsis')
        out.append(_article(link['href'], page_key, name.get_text(' ', strip=True),
                            syn.get_text(' ', strip=True) if syn else '', published))
    for card in soup.select('li.wdn-listv2-item'):
        link = card.find('a', class_='wdn-listv2-item-link', href=True)
        name = card.find(class_='wdn-listv2-item-content-title')
        stamp = card.find('time')
        if not (link and name and stamp):
            continue
        published = _parse_iso(stamp.get('datetime'))
        if not published:
            continue
        label = card.find(class_='wdn-listv2-item-content-title-label')
        out.append(_article(link['href'], page_key, name.get_text(' ', strip=True), '', published,
                            extra={'label': label.get_text(strip=True) if label else ''}))
    return _dedupe(out)


def parse_ked_listing(html_text, page_key='ked_companies'):
    """KED Global: each card has headline, description and an exact
    datePublished (KST, no offset)."""
    soup = BeautifulSoup(html_text, 'html.parser')
    out = []
    for link in soup.find_all('a', href=re.compile(r'/newsView/ked\d+')):
        art = link.find('article')
        if not art:
            continue
        title = art.find(class_='news__title')
        desc = art.find(class_='news__description')
        stamp = art.find('meta', attrs={'itemprop': 'datePublished'})
        if not (title and stamp):
            continue
        published = _parse_iso(stamp.get('content'), default_tz=KST)
        if not published:
            continue
        url = 'https://www.kedglobal.com' + link['href'] if link['href'].startswith('/') else link['href']
        out.append(_article(url, page_key, title.get_text(' ', strip=True),
                            desc.get_text(' ', strip=True) if desc else '', published,
                            section=_url_section(url)))
    return _dedupe(out)


def _dedupe(articles):
    seen, out = set(), []
    for a in articles:
        if a['url'] not in seen:
            seen.add(a['url'])
            out.append(a)
    return out


# --- fetching ----------------------------------------------------------
def make_session():
    s = requests.Session()
    s.headers.update({'User-Agent': USER_AGENT, 'Accept-Language': 'en-US,en;q=0.9'})
    return s


def http_get(session, url, params=None):
    """GET with one retry - every source page is fetched this way."""
    last_error = None
    for attempt in range(2):
        try:
            resp = session.get(url, params=params, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            return resp.text
        except requests.RequestException as e:
            last_error = e
            if attempt == 0:
                time.sleep(RETRY_PAUSE_SECONDS)
    raise last_error


def fetch_source(session, source, toms_rss_times=None):
    """One page -> list of articles. Raises on fetch/parse failure."""
    kind = source['kind']
    key = source['key']
    if kind == 'naver':
        # Two pages (120 reports): Korean brokers post most reports in one
        # morning burst, which can exceed one page between two runs.
        out = []
        for page in range(1, NAVER_PAGES_PER_RUN + 1):
            out += parse_naver(http_get(session, NAVER_API, params={
                'category': source['category'], 'page': page, 'pageSize': NAVER_PAGE_SIZE}), key)
        return _dedupe(out)
    url = source.get('fetch_url') or source['url']
    text = http_get(session, url)
    if kind == 'nikkei':
        return parse_nikkei(text, key)
    if kind == 'rss':
        return parse_rss(text, key)
    if kind == 'register_section':
        return parse_register_section(text, key, source['section'])
    if kind == 'toms':
        return apply_toms_rss_times(parse_toms_listing(text, key), toms_rss_times or {})
    if kind == 'ked':
        return parse_ked_listing(text, key)
    raise ValueError(f'unknown source kind {kind!r}')


def fetch_toms_rss_times(session):
    """url -> exact published_utc from Tom's site-wide RSS (the listing's
    own timestamps are sometimes rounded to the hour)."""
    try:
        items = parse_rss(http_get(session, TOMS_RSS), 'toms_news')
    except (requests.RequestException, ElementTree.ParseError, ValueError):
        return {}
    return {a['url']: a['published_utc'] for a in items}


def apply_toms_rss_times(articles, rss_times):
    return [dict(a, published_utc=rss_times.get(a['url'], a['published_utc'])) for a in articles]


def backfill_source(session, source, since_utc, max_pages=40):
    """Older pages for the sources that paginate cleanly (Naver API, KED
    ?page=N, Tom's Semiconductors /page/N) - used once to seed the Last
    week / Last quarter ranges. Stops at the first page older than since."""
    kind, key = source['kind'], source['key']
    out = []
    for page in range(2, max_pages + 1):
        time.sleep(BACKFILL_PAUSE_SECONDS)
        if kind == 'naver':
            batch = parse_naver(http_get(session, NAVER_API, params={
                'category': source['category'], 'page': page, 'pageSize': NAVER_PAGE_SIZE}), key)
        elif kind == 'ked':
            batch = parse_ked_listing(http_get(session, source['url'], params={'page': page}), key)
        elif kind == 'toms' and source.get('paged'):
            batch = parse_toms_listing(http_get(session, f"{source['url']}/page/{page}"), key)
        else:
            return out
        if not batch:
            break
        out.extend(batch)
        oldest = min(datetime.fromisoformat(a['published_utc']) for a in batch)
        if oldest < since_utc:
            break
    return [a for a in out if datetime.fromisoformat(a['published_utc']) >= since_utc]
