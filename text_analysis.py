"""What a post's text says: its mood (positive / neutral / negative) and the
names in it. Split from nlp_sentiment.py 2027-01-01.

analyse_texts() works each text out once and keeps the answers in
.text_answers.json. jieba takes about 60 ms to tag a Chinese post, there are
over 20,000 of them and their text never changes, yet every pipeline run did
all of them again: 21 of the 22 minutes of a 'scan', 42 of the 50 of a 'core'.

The answers are dropped when this file, the word list or a library changes;
the next run then takes that long once. So anything new that an answer depends
on belongs in this file or in STAMPED_FILES. Deleting .text_answers.json is
always safe.
"""
import hashlib
import json
import os
import re
from importlib import metadata

from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
from cnsenti import Sentiment as ChineseSentiment
from opencc import OpenCC
import jieba
import jieba.posseg as pseg

BASE = os.path.dirname(os.path.abspath(__file__))
USERDICT_FILE = os.path.join(BASE, 'jieba_userdict.txt')
ANSWERS_FILE = os.path.join(BASE, '.text_answers.json')
STAMPED_FILES = (os.path.abspath(__file__), USERDICT_FILE)
LIBRARIES = ('jieba', 'cnsenti', 'vaderSentiment', 'opencc-python-reimplemented')
# A run that is cut off halfway through a long first pass keeps what it had.
SAVE_EVERY = 2000

try:
    import spacy
    _NLP_EN = spacy.load('en_core_web_sm', disable=['parser', 'lemmatizer'])
except Exception:
    # Missing/unavailable model - degrade to Chinese-only entity extraction
    # rather than failing the whole pipeline over an optional enrichment.
    _NLP_EN = None

# Proper-noun POS tags jieba can assign: nr=person, ns=place, nt=organization,
# nz=other proper noun.
CHINESE_ENTITY_POS_TAGS = {'nr', 'ns', 'nt', 'nz'}
EN_ENTITY_LABELS = {'PERSON', 'ORG', 'GPE', 'PRODUCT', 'NORP', 'FAC', 'LOC'}

# jieba's default dictionary either splits known company names apart
# (e.g. "台積電" -> "台積" + "電") or tags them with a non-proper-noun POS
# (e.g. "輝達" comes back as an adjective) - either way extract_entities
# silently drops them, since it only keeps CHINESE_ENTITY_POS_TAGS. Loading
# this covers TrendForce's actual semiconductor/tech beat; see the file
# itself for the reasoning on the forced pos=nz.
jieba.load_userdict(USERDICT_FILE)

_analyzer = SentimentIntensityAnalyzer()
_zh_analyzer = ChineseSentiment()
_tw2sp = OpenCC('tw2sp')  # Traditional (Taiwan) -> Simplified, for cnsenti's dictionary
CJK_RE = re.compile(r'[一-鿿]')
LATIN_RE = re.compile(r'[A-Za-z]')


def extract_entities(text):
    """Named-entity-like terms for one post's text, routed by script: mostly
    Chinese text goes through jieba's POS tagger (proper-noun tags), mostly
    English/translated text through spaCy's NER model. Same CJK-vs-Latin
    routing signal as score_sentiment, reused here rather than duplicated."""
    text = text or ''
    if not text:
        return []
    if len(CJK_RE.findall(text)) > len(LATIN_RE.findall(text)):
        return [w for w, flag in pseg.cut(text) if flag in CHINESE_ENTITY_POS_TAGS and len(w) > 1]
    if _NLP_EN is not None:
        doc = _NLP_EN(text[:2000])  # cap input length - entity extraction, not full-doc NLP
        return [ent.text for ent in doc.ents if ent.label_ in EN_ENTITY_LABELS]
    return []


def score_sentiment(text):
    """NFR-07 requires supporting both Traditional Chinese and English -
    VADER's lexicon is English-only and silently scores all-Chinese text as
    neutral (compound 0.0), which was happening for every Facebook post.
    Route by actual character composition (not platform - self-service
    uploads and mixed-language text have no reliable platform signal)."""
    text = text or ''
    if len(CJK_RE.findall(text)) > len(LATIN_RE.findall(text)):
        return _score_sentiment_zh(text)
    return _score_sentiment_en(text)


def _score_sentiment_en(text):
    compound = _analyzer.polarity_scores(text)['compound']
    if compound >= 0.05:
        label = 'positive'
    elif compound <= -0.05:
        label = 'negative'
    else:
        label = 'neutral'
    return label, compound


def _score_sentiment_zh(text):
    """cnsenti's bundled dictionary is simplified-Chinese only; our data is
    Traditional Chinese (Taiwan Facebook pages), so convert first or every
    lookup silently misses. Compound-style score: (pos - neg) / (pos + neg),
    same [-1, 1] range and thresholds as the English VADER path.

    cnsenti's bundled pos.pkl contains a literal whitespace character as a
    "positive word" - jieba tokenizes each run of spaces (common here since
    clean_text() replaces stripped digits/punctuation with spaces) into
    individual space tokens, and every one matched, making nearly all
    Chinese text score as strongly positive regardless of content. Collapse
    whitespace before scoring; Chinese segmentation doesn't need it anyway."""
    simplified = re.sub(r'\s+', '', _tw2sp.convert(text))
    counts = _zh_analyzer.sentiment_count(simplified)
    pos, neg = counts['pos'], counts['neg']
    compound = (pos - neg) / (pos + neg) if (pos + neg) else 0.0
    if compound >= 0.05:
        label = 'positive'
    elif compound <= -0.05:
        label = 'negative'
    else:
        label = 'neutral'
    return label, compound


def analyse_text(text):
    """[label, score, entities] - what analyse_texts() keeps for a text."""
    return [*score_sentiment(text), extract_entities(text)]


def library_versions():
    """Of LIBRARIES, then of spaCy and its English model (None if that is not in use)."""
    def version(name):
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            return None
    return [*map(version, LIBRARIES), (version('spacy'), _NLP_EN.meta['version']) if _NLP_EN else None]


def make_stamp(files, versions):
    """Changes with the content of `files` and with `versions`."""
    stamp = hashlib.sha1(repr(versions).encode())
    for path in files:
        with open(path, 'rb') as f:
            stamp.update(hashlib.sha1(f.read()).digest())
    return stamp.hexdigest()


def _key(text):
    return hashlib.sha1((text or '').encode('utf-8', 'surrogatepass')).hexdigest()


def _read_answers(path, stamp):
    """{key: answer}; empty if there are none yet, or they are damaged or made under another stamp."""
    try:
        with open(path, encoding='utf-8') as f:
            kept = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        print(f'[WARN] could not read {path} - working everything out again: {exc}')
        return {}
    if isinstance(kept, dict) and kept.get('stamp') == stamp and isinstance(kept.get('answers'), dict):
        return kept['answers']
    return {}


def _write_answers(path, stamp, answers):
    tmp = f'{path}.{os.getpid()}.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'stamp': stamp, 'answers': answers}, f)
        os.replace(tmp, path)
    except OSError as exc:
        print(f'[WARN] could not save {path} - the next run works these out again: {exc}')


def analyse_texts(texts, path=None, stamp=None):
    """{text: [label, score, entities]}, worked out only for texts not seen before."""
    path = path or ANSWERS_FILE
    stamp = stamp or make_stamp(STAMPED_FILES, library_versions())
    keys = {text: _key(text) for text in texts}
    answers = _read_answers(path, stamp)
    new = [(text, key) for text, key in keys.items() if key not in answers]
    print(f'Analysing {len(new)} new text(s), {len(keys) - len(new)} known.')
    for i in range(0, len(new), SAVE_EVERY):
        answers = {**answers, **{key: analyse_text(text) for text, key in new[i:i + SAVE_EVERY]}}
        _write_answers(path, stamp, answers)
    return {text: answers[key] for text, key in keys.items()}
