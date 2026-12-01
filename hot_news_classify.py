"""
Keyword rules for the Hot News tab: which articles count as tech /
semiconductor news, how relevant each is to TrendForce's beat, and which
category (one of nine) and topic each story gets.

Mirrors the inclusion rules of the 科技／半導體新聞晨報 (semiconductor full
supply chain, AI chips/servers/data centers, PCs/phones, networking,
components/displays, big-tech business news, tech policy, robot/self-driving
hardware) and its exclusions (deals, buying guides, reviews, games, general
security incidents, biotech, pure energy/auto, space, broker daily/weekly
wrap-ups). Plain keyword rules, no model - every decision is explainable
from the lists below.
"""
import re

# --- relevance tiers ---------------------------------------------------
# Tier A = semiconductors/memory/foundry/equipment, B = AI infrastructure,
# C = wider tech. Relevance = 3*A + 2*B + 1*C distinct hits, capped at 10.
EN_TIER_A = [
    r'semiconductors?', r'chips?', r'chipmakers?', r'foundr(y|ies)', r'wafers?', r'\bfabs?\b',
    r'lithography', r'\beuv\b', r'\bhbm\d?e?\b', r'\bdram\b', r'\bnand\b', r'\bmemory\b',
    r'\btsmc\b', r'\basml\b', r'sk ?hynix', r'\bmicron\b', r'samsung electronics', r'\bintel\b',
    r'\bamd\b', r'\bnvidia\b', r'\bqualcomm\b', r'\bbroadcom\b', r'\bmediatek\b', r'\bsmic\b',
    r'globalfoundries', r'\brapidus\b', r'\bkioxia\b', r'\bsandisk\b', r'\bpackaging\b', r'\bcowos\b',
    r'\bsubstrates?\b', r'\b\d+ ?nm\b', r'\b(?:a|n)\d{1,2}p?\b(?= (?:node|process))', r'\bgpus?\b',
    r'\bcpus?\b', r'(?<!word )processors?', r'accelerators?', r'export controls?', r'\bchiplets?\b',
    r'circuit boards?', r'\bpcbs?\b', r'\bedas?\b',
    r'applied materials', r'lam research', r'tokyo electron', r'\bkla\b', r'\barm holdings\b',
]
EN_TIER_B = [
    r'data ?cent(er|re)s?', r'\bservers?\b', r'supercomput\w*', r'ai infrastructure', r'hyperscalers?',
    r'liquid cooling', r'\bcpo\b', r'co-packaged optics', r'optical', r'photonics?', r'\bracks?\b',
    r'\bnetworking\b', r'\bswitch(es)?\b', r'\bstorage\b', r'\bssds?\b', r'\bhpc\b',
    r'network operators?', r'robots?', r'robotics', r'humanoids?',
]
EN_TIER_C = [
    r'\bai\b', r'artificial intelligence', r'smartphones?', r'\biphone\b', r'\bpcs?\b', r'laptops?',
    r'notebooks?', r'displays?', r'\boled\b', r'\blcd\b',
    r'\b5g\b', r'\b6g\b', r'telecom\w*', r'\bapple\b', r'\bgoogle\b', r'\bmicrosoft\b', r'\bmeta\b',
    r'\bamazon\b', r'\baws\b', r'\bopenai\b', r'\banthropic\b', r'\bxai\b', r'\bcloud\b',
    r'\bfoxconn\b', r'hon hai', r'\bquanta\b', r'\bwistron\b', r'\bdell\b', r'\bhpe\b',
    r'supermicro', r'\blenovo\b', r'\bxiaomi\b', r'\bhuawei\b', r'\bsony\b', r'\blg\b', r'\bsamsung\b',
    r'autonomous', r'self-driving', r'robotaxis?', r'\blidar\b', r'\btariffs?\b', r'chips act',
    r'electronics?', r'\bsoftbank\b', r'\bcisco\b', r'\bericsson\b', r'\bnokia\b', r'\boracle\b',
]
KO_TIER_A = ['반도체', '메모리', 'D램', '디램', '낸드', 'HBM', '파운드리', '웨이퍼', '소부장', '후공정',
             '패키징', '기판', '삼성전자', 'SK하이닉스', '하이닉스', '엔비디아', 'TSMC', '마이크론', '인텔',
             'AMD', '장비', '테스트', '검사', 'GPU', 'CPU', '칩']
KO_TIER_B = ['데이터센터', '서버', 'AI', '광통신', '네트워크', '전력반도체', 'SSD', '냉각', '로봇']
KO_TIER_C = ['스마트폰', '디스플레이', 'OLED', '통신', '앤트로픽', '오픈AI', '구글', '애플',
             '마이크로소프트', '아마존', '메타', '5G', 'IT', '전자', '카메라모듈',
             'MLCC', 'PCB', '자율주행', '휴대폰', '플랫폼', '클라우드']

# Korean tech companies whose Naver company reports count even when the
# report title itself has no tech keyword ("다시 성장할 준비").
KO_TECH_COMPANIES = [
    '삼성전자', 'SK하이닉스', 'LG전자', '삼성전기', 'LG이노텍', 'LG디스플레이', '한미반도체', '리노공업',
    'ISC', '원익IPS', '주성엔지니어링', '이오테크닉스', '테크윙', '하나마이크론', 'DB하이텍', '솔브레인',
    '동진쎄미켐', 'NAVER', '카카오', '삼성SDS', 'LG CNS', 'SK텔레콤', 'KT', 'LG유플러스', '이수페타시스',
    '대덕전자', '심텍', '해성디에스', '파크시스템스', 'HPSP', '피에스케이', '유진테크', '고영', '에스앤에스텍',
    '티씨케이', '하나머티리얼즈', '덕산네오룩스', 'LX세미콘', '레인보우로보틱스', '두산로보틱스', 'SK스퀘어',
    '케이씨텍', '넥스틴', '오로스테크놀로지', '에프에스티', '와이씨', '제우스', '두산', 'SKC', '코리아써키트',
    '비에이치', '파트론', '엠씨넥스', '자화전자', '서진시스템', '실리콘투', '가온칩스', '에이디테크놀로지',
    '퀄리타스반도체', '칩스앤미디어', '오픈엣지테크놀로지', '삼성SDI', 'LS일렉트릭', 'HD현대일렉트릭',
    '효성중공업', '대한전선', 'LS', '포스코DX', '현대오토에버',
]
# Naver industry reports about these sectors stay out unless they also hit
# a tier-A chip keyword (e.g. 'AI 신약개발' is biotech, not AI hardware).
KO_OFFBEAT_WORDS = ['헬스케어', '의료', '신약', '바이오', '제약', '화장품', '조선', '방산', '해운', '항공',
                    '건설', '리츠', '우주', '위성', '음식료', '유통', '금융', '은행', '보험', '증권', '게임',
                    '엔터', '미디어', '여행', '자동차', '2차전지', '배터리', '에너지', '원전', '수소']
NAVER_TECH_INDUSTRY_CATEGORIES = {'반도체', 'IT', '디스플레이', '통신', '휴대폰', '전기전자', 'IT부품',
                                  '인터넷포탈', '컴퓨터', '전자', 'IT서비스'}

# --- exclusions --------------------------------------------------------
EXCLUDE_URL_PARTS = ['/deals', '/live/news/best-', '/best-picks', '/reviews/', '/video-games/',
                     '/how-to/', '/coupons', '/sponsored', '/podcasts/', '/buying-guide']
EXCLUDE_TITLE = re.compile(
    r"\b(deals|deal alert|sale|coupons?|giveaway|discount(ed)?|on sale|lowest price|cheapest|"
    r"black friday|cyber monday|prime day|buying guide|review:?|hands-on|tested)\b|"
    r"^(nab|grab|snag|score|get|save)\b|\$\d[\d,.]*\s*(off|discount)|\bsave (up to )?\$?\d|"
    r"\d+% off", re.I)
GAMING = re.compile(r'\b(games?|gaming|gamers?|steam|playstation|xbox|nintendo|switch 2)\b', re.I)
# Site sections that are off-beat unless the headline itself is clearly
# chip/AI-hardware news (e.g. a security story about a chipmaker's fab).
SOFT_EXCLUDE_SECTIONS = {
    # The Register
    'security', 'cyber-crime', 'offbeat', 'bofh', 'columnists', 'on-call',
    # KED Global
    'bio-pharma', 'aerospace-defense', 'hydrogen', 'energy', 'batteries', 'shipping-shipbuilding',
    'food-beverage', 'retail', 'entertainment', 'fraud-scandals', 'real-estate', 'construction',
    'mobility', 'steel', 'chemicals', 'machinery', 'airlines',
    # Nikkei Asia (first two path segments)
    'business/energy', 'business/automobiles', 'business/aerospace-defense-industries',
    'business/food-beverage', 'business/retail', 'business/travel-leisure', 'business/finance',
    'business/markets', 'business/construction', 'business/transportation', 'spotlight/cybersecurity',
    'business/media-entertainment', 'business/health-care',
}
BROKER_WRAPUP = re.compile(r'(weekly|daily|monthly|주간|일간|월간|데일리|위클리|preview|모닝|morning|'
                           r'chart ?book|차트북|top ?picks|탑픽|전략|strategy|outlook 20\d\d)', re.I)

# --- categories (九選一) ------------------------------------------------
CATEGORY_ORDER = ['政策/監管', '人事', '財報/營運', '投資/合作', '市場/股價', '供應鏈',
                  '產品發表', '技術/研發', '產業趨勢']
DEFAULT_CATEGORY = '產業趨勢'
CATEGORY_PATTERNS = {
    '政策/監管': [r'export controls?', r'tariffs?', r'sanctions?', r'\bbans?\b', r'\bbanned\b',
               r'regulat\w*', r'antitrust', r'\bprobes?\b', r'investigat\w*', r'congress\w*',
               r'\bsenat\w*', r'lawmakers?', r'subsid\w*', r'chips act', r'legislat\w*', r'\bpolicy\b',
               r'commerce department', r'entity list', r'\bcourt\b', r'lawsuits?', r'\bfined?\b',
               r'\brestricts?\b', r'\brestrictions?\b', r'government', r'ministry', r'\brules?\b',
               r'hearings?', r'\btestif\w*', r'testimony', r'democrats?', r'republicans?',
               r'blacklist\w*', r'smuggl\w*', r'loophole', r'\bwhite house\b',
               '규제', '수출', '관세', '정부', '정책'],
    '人事': [r'\bnew ceo\b', r'\bceo (?:steps|resigns|retires|departs|exits|returns)', r'\bappoint\w*',
           r'\b(?:names|appoints|taps|hires|picks) .{0,40}(?:ceo|chief|head|president|chair)',
           r'(?:back|returns?) as (?:\w+ )?(?:ceo|boss|chief|chair\w*)', r'\bretak\w* (?:the )?(?:lead|helm)',
           r'resign\w*', r'steps? down', r'\bretir\w*', r'successor', r'succession',
           r'chief \w+ officer', '대표이사', '선임'],
    '財報/營運': [r'earnings', r'revenue', r'\bprofits?\b', r'quarter\w*', r'\bq[1-4]\b', r'guidance',
              r'\bresults\b', r'\bsales\b', r'\bmargins?\b', r'fiscal', r'operating income',
              '실적', '영업이익', '매출', '분기', '어닝'],
    '投資/合作': [r'acqui\w*', r'merger', r'\bstakes?\b', r'invest\w*', r'funding', r'raises? \$',
              r'partner\w*', r'joint venture', r'\bmou\b', r'agreement', r'contracts?', r'alliance',
              r'\bsigns?\b', r'\bteam(s|ed)? up\b', r'\blease\w*', '투자', '인수', '협력', '계약', '수주'],
    '市場/股價': [r'\bshares?\b', r'\bstocks?\b', r'market cap', r'valuation', r'\brally\w*', r'plung\w*',
              r'\bsurg\w*', r'slump\w*', r'investors?', r'\bipo\b', r'kospi', r'nasdaq', r'sell-?off',
              r'\bclimbs?\b', r'\bjumps?\b', r'\bsoars?\b', r'tumbl\w*', r'credit rating', r'\bthe ai trade\b',
              '주가', '목표주가', '밸류에이션', '상장'],
    '供應鏈': [r'supply', r'suppliers?', r'shortages?', r'capacity', r'production', r'\bplants?\b',
            r'factor(y|ies)', r'\boutput\b', r'\borders?\b', r'shipments?', r'inventor(y|ies)',
            r'\bprices?\b', r'chipflation', r'lead times?', r'\bfabs?\b', '공급', '증설', '가격', '출하', '재고'],
    '產品發表': [r'\blaunch\w*', r'unveil\w*', r'\bdebut\w*', r'\breleas\w*', r'introduc\w*',
             r'rolls? out', r'sneak peek', r'\bannounces?\b', '출시', '신제품'],
    '技術/研發': [r'research\w*', r'breakthrough', r'develop\w*', r'prototype', r'patents?',
              r'\b\d+ ?nm\b', r'process technology', r'r&d', r'scientists?', r'demonstrat\w*',
              r'\bpaper\b', r'design kit', '개발', '기술'],
}

# --- topics (主題, first match wins, most specific first) ----------------
TOPIC_RULES = [
    ('記憶體', [r'\bhbm\d?e?\b', r'\bdram\b', r'\bnand\b', r'memory', r'\bssds?\b', r'flash',
             '메모리', 'D램', '디램', '낸드', 'HBM']),
    ('晶圓代工', [r'foundr(y|ies)', r'\btsmc\b', r'wafers?', r'\b[1-9] ?nm\b', r'\brapidus\b',
              r'globalfoundries', r'\bsmic\b', r'\bfabs?\b', '파운드리', '웨이퍼']),
    ('半導體設備', [r'\basml\b', r'lithography', r'\beuv\b', r'(?:chip|semiconductor|fab|wafer|chipmaking) (?:equipment|tools?)',
               r'tool ?makers?', r'applied materials',
               r'lam research', r'tokyo electron', r'\bkla\b', '장비', '소부장']),
    ('先進封裝', [r'packaging', r'\bcowos\b', r'substrates?', r'chiplets?', r'hybrid bonding',
              '패키징', '후공정', '기판']),
    ('機器人', [r'robots?', r'robotics', r'humanoids?', '로봇']),
    ('自駕車', [r'autonomous', r'self-driving', r'robotaxis?', r'\blidar\b', '자율주행']),
    ('AI 晶片', [r'\bgpus?\b', r'ai chips?', r'accelerators?', r'\btpus?\b', r'blackwell', r'\brubin\b',
               r'\binstinct\b', r'trainium', r'\bnvidia\b', 'GPU', '엔비디아']),
    ('CPU', [r'\bcpus?\b', r'(?<!word )processors?', r'\bx86\b', r'risc-v', r'\bxeon\b', r'\bepyc\b',
             r'\bryzen\b', r'core ultra', r'\barm\b', 'CPU']),
    ('AI 資料中心', [r'data ?cent(er|re)s?', r'\bservers?\b', r'supercomput\w*', r'ai infrastructure',
                 r'hyperscalers?', r'liquid cooling', r'\bracks?\b', '데이터센터', '서버']),
    ('通訊', [r'\b5g\b', r'\b6g\b', r'telecom\w*', r'networking', r'\bnetworks?\b', r'optical',
            r'photonics?', r'\bcpo\b', r'\bswitch(es)?\b', r'wi-?fi', '통신', '광통신', '네트워크']),
    ('手機', [r'smartphones?', r'\biphone\b', r'\bgalaxy\b', r'\bphones?\b', '스마트폰', '휴대폰']),
    ('PC', [r'\bpcs?\b', r'laptops?', r'notebooks?']),
    ('顯示器', [r'displays?', r'\boled\b', r'\blcd\b', r'micro ?led', r'\bpanels?\b', '디스플레이', 'OLED']),
    ('儲存', [r'\bstorage\b', r'hard drives?', r'\bhdds?\b']),
    ('科技政策', [r'export controls?', r'tariffs?', r'sanctions?', r'chips act', r'regulat\w*',
              '규제', '관세']),
    ('雲端', [r'\bcloud\b', r'\baws\b', r'\bazure\b', '클라우드']),
    ('電子零組件', [r'circuit boards?', r'\bpcbs?\b', r'passive components?', r'\bmlccs?\b',
                 r'connectors?', 'PCB', 'MLCC']),
    ('AI 平台', [r'\bopenai\b', r'\banthropic\b', r'chatgpt', r'\bclaude\b', r'\bgemini\b', r'\bllms?\b',
               r'\bagents?\b', r'(?<![a-z])ai(?![a-z])', r'artificial intelligence']),
    ('半導體', [r'semiconductors?', r'chips?', r'chipmakers?', '반도체', '칩']),
    ('消費電子', [r'consumer electronics', r'wearables?', r'headphones?', r'\btvs?\b', r'cameras?']),
    ('軟體', [r'software', r'\bapps?\b', r'\bwindows\b', r'\blinux\b', r'operating system']),
]
DEFAULT_TOPIC = '科技產業'


def _compile(patterns):
    return [re.compile(p, re.I) for p in patterns]


_EN_A, _EN_B, _EN_C = _compile(EN_TIER_A), _compile(EN_TIER_B), _compile(EN_TIER_C)
_CATEGORY_RES = {c: _compile(p) for c, p in CATEGORY_PATTERNS.items()}
_TOPIC_RES = [(t, _compile(p)) for t, p in TOPIC_RULES]


def _hits(compiled, text):
    return sum(1 for rx in compiled if rx.search(text))


def _ko_hits(words, text):
    return sum(1 for w in words if w in text)


def article_text(article):
    return f"{article.get('title', '')} {article.get('summary', '')}"


def relevance(article):
    """0-10: how close the story is to semiconductors / AI hardware."""
    text = article_text(article)
    if article.get('lang') == 'ko':
        a = _ko_hits(KO_TIER_A, text)
        b = _ko_hits(KO_TIER_B, text)
        c = _ko_hits(KO_TIER_C, text)
        item = (article.get('extra') or {}).get('item', '')
        if item in KO_TECH_COMPANIES:
            a += 1
        if article.get('section') in NAVER_TECH_INDUSTRY_CATEGORIES:
            b += 1
    else:
        a, b, c = _hits(_EN_A, text), _hits(_EN_B, text), _hits(_EN_C, text)
    return min(10, 3 * a + 2 * b + c)


def exclusion_reason(article):
    """Why an article is out of scope, or None if it's in."""
    url = article.get('url', '').lower()
    title = article.get('title', '')
    if any(part in url for part in EXCLUDE_URL_PARTS):
        return 'deals/reviews/guides'
    if article.get('lang') == 'ko':
        if BROKER_WRAPUP.search(title):
            return 'broker wrap-up'
        return None
    if EXCLUDE_TITLE.search(title):
        return 'deals/reviews/guides'
    strong = _hits(_EN_A, title) + _hits(_EN_B, title)
    if GAMING.search(title) and strong == 0:
        return 'gaming'
    if article.get('section') in SOFT_EXCLUDE_SECTIONS and strong == 0:
        return f"off-beat section ({article.get('section')})"
    return None


def is_relevant(article):
    if exclusion_reason(article):
        return False
    if article.get('lang') == 'ko':
        extra = article.get('extra') or {}
        if extra.get('item'):  # company report: tech company, or tech words in the title
            return extra['item'] in KO_TECH_COMPANIES or relevance(article) >= 3
        if article.get('section') in NAVER_TECH_INDUSTRY_CATEGORIES:
            return True
        offbeat = any(w in article.get('title', '') for w in KO_OFFBEAT_WORDS)
        chip_hit = _ko_hits(KO_TIER_A, article.get('title', '')) > 0
        return relevance(article) >= 2 and (chip_hit or not offbeat)
    return relevance(article) >= 1


def category(texts):
    """One of CATEGORY_ORDER for a story (list of 'title summary' strings,
    titles count double)."""
    best, best_score = DEFAULT_CATEGORY, 0
    for cat in CATEGORY_ORDER[:-1]:
        score = 0
        for i, text in enumerate(texts):
            weight = 2 if i % 2 == 0 else 1
            score += weight * sum(1 for rx in _CATEGORY_RES[cat] if rx.search(text))
        if score > best_score:
            best, best_score = cat, score
    return best


def topic(text):
    for name, rules in _TOPIC_RES:
        if any(rx.search(text) for rx in rules):
            return name
    return DEFAULT_TOPIC
