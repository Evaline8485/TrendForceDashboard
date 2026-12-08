"""
Machine translation for the Hot News tab: English/Korean headlines and
ledes -> Traditional Chinese with Taiwan tech-media terms.

Uses Google Translate's free web endpoint (no key, no account). Only public
headlines and article ledes are sent - nothing about the user or the
dashboard. Results are cached on each article in the store, so a headline
is translated once, and only articles that actually appear on the tab get
translated at all.

Google's zh-TW output still mixes in mainland phrasing (數據中心, 英偉達), so
every result goes through to_taiwan_terms(): OpenCC round-trip to Taiwan
phrasing, then a company-name table matching the 晨報's style (輝達, 超微,
SK 海力士, 美光). If the endpoint is down or rate-limits, the tab simply
shows the original headline for that article and the next run retries.
"""
import re
import time

import requests
from opencc import OpenCC

ENDPOINT = 'https://translate.googleapis.com/translate_a/single'
REQUEST_TIMEOUT = 20
MAX_CHARS_PER_REQUEST = 1800
PAUSE_BETWEEN_REQUESTS = 1.0
SEPARATOR = '\n'

_T2S = OpenCC('t2s')
_S2TWP = OpenCC('s2twp')

# Applied after the OpenCC round-trip; order matters (longer names first).
TW_TERMS = [
    ('英偉達', '輝達'),
    ('超威半導體', '超微'),
    ('超威', '超微'),
    ('美光科技', '美光'),
    ('SK海力士', 'SK 海力士'),
    ('SK Hynix', 'SK 海力士'),
    ('SK hynix', 'SK 海力士'),
    ('臺積電', '台積電'),
    ('臺灣', '台灣'),
    ('臺', '台'),
    ('三星電子公司', '三星電子'),
    ('人工智慧晶片', 'AI 晶片'),
    ('數據中心', '資料中心'),
    ('數據機房', '資料中心'),
    ('芯片', '晶片'),
    ('光刻', '微影'),
    ('存儲', '儲存'),
    ('內存', '記憶體'),
    ('服務器', '伺服器'),
    ('交換機', '交換器'),
    ('線纜', '纜線'),
    ('高頻寬記憶體', 'HBM'),
]
# Company names Google leaves in English inside a Chinese sentence -> the
# names Taiwan media use. Whole-word only (not inside e.g. "AMDX").
TW_COMPANY_NAMES = [
    ('Nvidia', '輝達'), ('NVIDIA', '輝達'), ('AMD', '超微'), ('Kioxia', '鎧俠'), ('Micron', '美光'),
    ('Qualcomm', '高通'), ('Broadcom', '博通'), ('MediaTek', '聯發科'), ('Foxconn', '鴻海'),
    ('TSMC', '台積電'), ('Samsung', '三星'), ('Intel', '英特爾'), ('Huawei', '華為'),
]
_COMPANY_RES = [(re.compile(rf'(?<![A-Za-z]){re.escape(en)}(?![A-Za-z])'), zh) for en, zh in TW_COMPANY_NAMES]
_CJK = '\u4e00-\u9fff'
_CJK_GAP = re.compile(rf'(?<=[{_CJK}])\s+(?=[{_CJK}])')
_CJK_LATIN = re.compile(rf'(?<=[{_CJK}])(?=[A-Za-z0-9])|(?<=[A-Za-z0-9%])(?=[{_CJK}])')


def to_taiwan_terms(text):
    """Mainland phrasing -> Taiwan phrasing, Taiwan company names, and the
    晨報's spacing (a space between Chinese and Latin/digits, none between
    two Chinese characters)."""
    if not text:
        return text
    text = _S2TWP.convert(_T2S.convert(text))
    for src, dst in TW_TERMS:
        text = text.replace(src, dst)
    for rx, zh in _COMPANY_RES:
        text = rx.sub(zh, text)
    text = text.replace('人工智慧', 'AI')
    for src, dst in (('“', '「'), ('”', '」'), ('‘', '『'), ('’', '』'), ('"', '')):
        text = text.replace(src, dst)
    text = re.sub(r'\s+', ' ', text).strip()
    text = _CJK_GAP.sub('', text)
    return _CJK_LATIN.sub(' ', text)


def _request(session, joined, source_lang):
    resp = session.post(ENDPOINT, params={'client': 'gtx', 'sl': source_lang, 'tl': 'zh-TW', 'dt': 't'},
                        data={'q': joined}, timeout=REQUEST_TIMEOUT)
    if resp.status_code == 429:
        raise RateLimited()
    resp.raise_for_status()
    data = resp.json()
    return ''.join(seg[0] for seg in data[0] if seg and seg[0])


class RateLimited(Exception):
    pass


# True once a translate_many call in this run was cut short by rate limiting
# or an error. hot_news.py's optional passes (the rising-topic table) check
# it and leave the endpoint alone, instead of queueing more 429s or 20 s
# timeouts behind a failure. build_outputs resets it at the start of a run.
_stopped = False


def stopped():
    return _stopped


def reset_stopped():
    global _stopped
    _stopped = False


def _chunks(texts):
    batch, size = [], 0
    for t in texts:
        if batch and size + len(t) + 1 > MAX_CHARS_PER_REQUEST:
            yield batch
            batch, size = [], 0
        batch.append(t)
        size += len(t) + 1
    if batch:
        yield batch


def translate_many(session, texts, source_lang='auto', max_requests=60):
    """texts -> {original: translated}. Batches lines into one request when
    the line count survives the round trip, else falls back to one request
    per line. Stops quietly on rate limiting or after max_requests; whatever
    is missing is retried next run."""
    global _stopped
    clean = [t.replace('\n', ' ').strip() for t in texts if t and t.strip()]
    unique = list(dict.fromkeys(clean))
    out, requests_made = {}, 0
    try:
        for batch in _chunks(unique):
            if requests_made >= max_requests:
                break
            translated = _request(session, SEPARATOR.join(batch), source_lang).split(SEPARATOR)
            requests_made += 1
            time.sleep(PAUSE_BETWEEN_REQUESTS)
            if len(translated) == len(batch) and all(t.strip() for t in translated):
                out.update({src: to_taiwan_terms(dst) for src, dst in zip(batch, translated)})
                continue
            for src in batch:
                if requests_made >= max_requests:
                    break
                out[src] = to_taiwan_terms(_request(session, src, source_lang))
                requests_made += 1
                time.sleep(PAUSE_BETWEEN_REQUESTS)
    except RateLimited:
        _stopped = True
        print('[hot_news] translation rate-limited - remaining headlines retry next run')
    except (requests.RequestException, ValueError, IndexError, TypeError, KeyError, AttributeError) as e:
        # KeyError/AttributeError: a reply that is JSON but not the expected list (an error object)
        _stopped = True
        print(f'[hot_news] translation stopped: {e!r} - remaining headlines retry next run')
    return out
