"""
Whether a video on X is about semiconductors: only those are ranked.

The videos come from searching all of X for words like PCB, ASIC, Intel or
Samsung, and those mean other things too: the Pakistan Cricket Board, the
Australian Securities and Investments Commission, "any intel on this?", a
phone's fan event. On 2026-12-30 about six in ten of the videos that could be
ranked had nothing to do with chips.

A video counts when its text has
- one thing that only means chips (SURE), or
- two different kinds of words that often do (LIKELY). "Samsung" alone does
  not count, "Samsung" with "foundry" does.
Posts about crypto coins or computers for sale name chips and chip makers
without being about them (PASSING), so they need two kinds of SURE words.

Plain word lists, no model: every decision can be explained from here.
"""
import re

_START, _END = r'(?<![A-Za-z0-9_])(?:', r')(?![A-Za-z0-9_])'


def _words(*patterns):
    """Whole words in any case. '#', '$' and '@' may come before them."""
    return re.compile(_START + '|'.join(patterns) + _END, re.IGNORECASE).search


def _exact(*patterns):
    """Whole words in exactly this case: Intel the company, not "any intel"."""
    return re.compile(_START + '|'.join(patterns) + _END).search


def _part(*patterns):
    """Anywhere in the text, for languages written without spaces."""
    return re.compile('|'.join(patterns), re.IGNORECASE).search


def _both(one, other):
    return lambda text: one(text) and other(text)


# Taken out before anything else is looked up.
_OTHER_CHIPS = re.compile(
    r'\b(?:potato|tortilla|chocolate|mint|corn|banana|poker|casino|gold|bargaining|blue)[ -]?chips?\b|'
    r'\bchip (?:roy|kelly|gaines|(?:and|&|n) ?dale)\b|\bmemory lane\b', re.IGNORECASE)

# "chip" is also a snack or a poker chip. Next to one of these it is not.
_CHIP_THEN = (r'war|stocks?|makers?|making|designers?|design|export\w*|industry|sector|law|bill|bans?|curbs?|'
              r'restrictions?|rules?|controls?|sanctions?|tariffs?|remarks|supply|suppliers?|shortages?|demand|crisis|scandal|'
              r'smuggl\w+|sales|deals?|firms?|compan(?:y|ies)|giants?|startups?|plants?|factor(?:y|ies)|fabs?|'
              r'production|manufactur\w+|packaging|equipment|technology|architecture|testimony|hearings?|probe')
_THEN_CHIP = (r'ai|nvidia(?:\'s)?|amd(?:\'s)?|intel(?:\'s)?|tsmc(?:\'s)?|samsung(?:\'s)?|huawei(?:\'s)?|apple(?:\'s)?|'
              r'google(?:\'s)?|chinese|china(?:\'s)?|taiwan(?:ese|\'s)?|american|advanced|cutting-edge|custom|in-house|'
              r'memory|logic|computer|computing|silicon|server|inference|training|graphics|processor|analog|'
              r'automotive|photonic|optical|quantum|teknologi|industri')

# Brands that are phones, laptops and graphics cards as often as chip news.
_DEVICE_BRAND = _exact('Intel', 'INTEL', 'AMD', '[Ss]amsung', 'SAMSUNG')
_MARKET = _words(r'stocks?', r'earnings', r'revenues?', r'market (?:cap|value)', r'trading days?', r'investors?', r'wall street',
                 r'nasdaq', r'shares (?:r[io]se|fell|fall|jump|surg|slid|drop|climb|tumbl|plung)\w*')
_MEMORY_CHIP = _exact('HBM', 'DRAM', 'NAND')  # also a cement maker, a drama and a crypto game
_TRADE = _words(r'pric(?:es?|ing)', r'shortages?', r'supply', r'shipments?', r'stocks?', r'fiyat\w*')
_TRADE_ASIA = _part('價', '价', '產能', '产能', '供應', '供应', '가격', '공급')

SURE = {
    'semiconductor': [
        _words(r'semi-?conduct\w*', r'semicondut\w*', r'semikonduktor\w*', r'halbleiter\w*', r'(?<=\$)(?:soxx|soxl|soxs|smh)'),
        _part('半導體', '半导体', '半導体', '반도체', 'bán dẫn', 'полупроводник', 'सेमीकंडक्टर', 'સેમિકન્ડક્ટર', 'เซมิคอนดักเตอร์'),
    ],
    'chip': [
        _words(rf'chips?[ -](?:{_CHIP_THEN})', rf'(?:{_THEN_CHIP})[ -]?chips?', r'chip-?makers?', r'microchips?', r'chiplets?',
               r'chips act', r'chips? (?:to|for) china'),
        _exact(r'U\.?S\.? [Cc]hips?'),
        _words(r'google(?:\'s)? tpus?', r'trainium\w*'),
        _part('晶片', '芯片', 'AI ?칩'),
    ],
    'memory': [
        _exact(r'HBM\d[eE]?'),
        _words(r'high[- ]bandwidth[- ]memory', r'nand flash', r'[34]d nand',
               r'(?:hbm|dram|nand) (?:capacity|output|demand|makers?|chips?)',
               r'memory (?:chips?|makers?|stocks?|prices?|shortages?|supply|demand|market|business)'),
        _part('高頻寬記憶體', '高带宽内存', 'D램', '낸드', '記憶體(?:價|漲|跌|缺|供|產|股|大?廠|市)', '内存(?:价|涨|跌|缺|供|产|股|大?厂|市)'),
        _both(_MEMORY_CHIP, _TRADE), _both(_MEMORY_CHIP, _TRADE_ASIA),
    ],
    'making': [
        _words(r'wafers?', r'lithography', r'cowos', r'advanced packaging', r'terafab', r'gigafabs?'),
        _part('晶圓', '晶圆', '光刻', '微影', '先進封裝', '先进封装', '웨이퍼', '파운드리', r'(?<!\d)\d{1,2} ?(?:奈米|纳米)'),
    ],
    'maker': [
        _words(r'tsmc', r'(?:sk ?)?hynix', r'asml', r'broadcom', r'qualcomm', r'mediatek', r'marvell', r'smic', r'kioxia', r'sandisk',
               r'cxmt', r'ymtc', r'nanya', r'winbond', r'infineon', r'applied materials', r'lam research',
               r'tokyo electron', r'texas instruments', r'globalfoundries', r'rapidus', r'cerebras', r'moore threads', r'cambricon', r'lisa su',
               r'(?<=\$)(?:tsm|avgo|mu|intc|amd|sndk)'),
        _exact('Micron', 'MICRON'),
        _part('台積電', '台积电', '海力士', '하이닉스', '삼성전자', '美光', '마이크론', '博通', '聯發科', '联发科', '中芯', '長鑫', '长鑫',
              '聯電', '日月光', '南亞科', '華邦電', '旺宏', '力積電', '鎧俠', '铠侠', '長江存儲', '长江存储', '寒武纪', '摩尔线程', '英特爾', '英特尔', '인텔', '蘇姿丰', '苏姿丰'),
        _both(_DEVICE_BRAND, _MARKET),
    ],
    'nvidia': [
        # Not what a laptop, a game recording or a video tool runs on.
        _words(r'nvidia(?!\W{1,3}(?:rtx|geforce|warp|capture|shadowplay|drivers?|dlss|shield)\b)', r'(?<=\$)nvda', r'jensen huang'),
        _part('輝達', '英伟达', '英偉達', '엔비디아', 'エヌビディア', '黃仁勳', '黄仁勋', '젠슨 ?황'),
    ],
}

LIKELY = {
    'chip': [_words(r'chips?', r'chipsets?', r'silicon'), _part('チップ', '칩')],
    'device': [
        _DEVICE_BRAND, _exact('[CGNT]PUs?', 'SoCs?', 'SSDs?'),
        _words(r'processors?', r'accelerators?', r'rtx', r'geforce', r'radeon', r'ryzen', r'memory'),
        _part('三星', '삼성', 'サムスン', '記憶體', '内存', 'メモリ', '메모리'),
    ],
    'memory chip': [_MEMORY_CHIP],
    'asic': [_exact('ASICs?')],
    'board': [_exact('PCBs?', 'MLCC'), _words(r'circuit boards?'), _part('載板', '被動元件', '印刷電路板')],
    'making': [_exact('EUV'), _words(r'foundr(?:y|ies)', r'fabs?', r'\d{1,2}(?:\.\d)? ?nm')],
    'data center': [_words(r'data ?cent(?:er|re)s?', r'hyperscalers?', r'ai servers?', r'ai infrastructure'),
                    _part('資料中心', '数据中心', '伺服器', '服务器', '데이터센터', 'データセンター')],
    'export rules': [_words(r'export (?:controls?|curbs?|restrictions?|bans?|rules?)'), _part('出口管制')],
}

PASSING = [
    _words(r'crypto\w*', r'bitcoin', r'btc', r'ethereum', r'eth(?! z[uü]rich)', r'bnb', r'solana', r'xrp', r'kaspa\w*', r'on-?chain',
           r'web3', r'defi', r'nfts?', r'airdrops?', r'tokenized', r'stablecoins?', r'(?:meme|alt)coins?', r'usd[tc]', r'testnet',
           r'mainnet', r'wallets?', r'perps?', r'perpetuals?', r'polymarket', r'coinbase', r'binance',
           r'hash ?rate', r'hashboards?', r'miners?', r'mining', r'mineable', r'tape(?:forge|fly|mine|code)\w*'),
    _exact('SOL', 'LATCH', 'TapeOut', 'TAPEOUT'),  # a chip's tapeout is written in small letters
    _words(r'core\W{0,3}(?:i[3579]|ultra)', r'laptop gpu', r'\d+ ?[gt]b ?(?:ram|ssd|rom)', r'\d+ ?(?-i:GB|TB|gb|tb) ?(?:lp|g)?ddr\d\w?', r'elitebook', r'thinkpad',
           r'touchscreen'),
]


def _kinds(groups, text):
    return {kind for kind, tests in groups.items() if any(test(text) for test in tests)}


def about_chips(text):
    """True when a post's text is about semiconductors, by the rule above."""
    text = _OTHER_CHIPS.sub(' ', (text or '').replace('’', "'"))
    sure = _kinds(SURE, text)
    if any(test(text) for test in PASSING):
        return len(sure) >= 2
    return bool(sure) or len(_kinds(LIKELY, text)) >= 2
