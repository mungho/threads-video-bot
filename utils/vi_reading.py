"""Respell the English words that the Vietnamese neural voice gets wrong.

Microsoft's vi-VN voices already say many English words well ("video", "stress", "review") but read
others by Vietnamese letter rules ("deadline" -> "đét li", "IT" -> "ít"). `utils/en_reading.json`
lists only words where a Vietnamese phonetic spelling was measurably clearer than the voice's own
reading, plus chat acronyms. To add a word, add a line there: "word": "cách đọc".

Only the text sent to the voice changes; on-screen text is never touched.
"""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Dict, List

READING_FILE = Path(__file__).resolve().parent / "en_reading.json"

_TONES = "\u0300\u0301\u0303\u0309\u0323"
_SYLLABLE_RE = re.compile(
    r"^(?:ngh|ng|nh|ch|gh|gi|kh|ph|qu|th|tr|[bcdđghklmnpqrstvx])?"
    r"(?:iê|yê|uyê|uya|uyu|uy|uê|uơ|uâ|uô|ươ|oai|oay|oao|oeo|oa|oă|oe|oo|ia|ya|ua|ưa|ai|ay|ao|au|âu|ây|eo|êu|iu|"
    r"oi|ôi|ơi|ui|ưi|ưu|iêu|yêu|uôi|ươi|ươu|uây|[aăâeêioôơuưy])"
    r"(ch|nh|ng|[cmnpt])?$"
)
# Vietnamese typed without accents ("nguyen", "duong").
_UNACCENTED_RE = re.compile(
    r"^(?:ngh|ng|nh|ch|gh|gi|kh|ph|qu|th|tr|[bcdghklmnpqrstvx])?(?:ie|ye|uye|uo)(?:ch|nh|ng|[cmnptu])$"
)
_WORD_RE = re.compile(r"[^\W\d_]+(?:['’][a-zA-Z]+)?")
# Function words that may close an English phrase ("work with me", "do it").
_CLOSERS = frozenset({"me", "it", "on", "in", "up", "to", "so", "no", "go", "do", "be", "hi", "man", "men", "can"})
# Capitals decide the meaning: "AI" / "ai" (who), "IT" / "it".
_CASED = {"AI": "ây ai", "IT": "ai ti"}


def is_vietnamese_syllable(word: str) -> bool:
    """True when `word` can be a correctly spelled Vietnamese syllable, tone rules included."""
    decomposed = unicodedata.normalize("NFD", word.lower())
    tone = next((c for c in decomposed if c in _TONES), "")
    base = unicodedata.normalize("NFC", "".join(c for c in decomposed if c not in _TONES))
    match = _SYLLABLE_RE.match(base)
    if not match:
        return False
    # Syllables closed by c/ch/p/t always carry sắc or nặng, so "hot", "top", "it" are not Vietnamese.
    return match.group(1) not in ("c", "ch", "p", "t") or tone in ("\u0301", "\u0323")


@lru_cache(maxsize=1)
def _readings() -> Dict[str, str]:
    try:
        data = json.loads(READING_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k).lower(): str(v) for k, v in data.items()}


def _is_shouting(words: List[str]) -> bool:
    """Whole post typed in capitals, so capitals say nothing about acronyms."""
    long_words = [w for w in words if len(w) >= 2]
    return len(long_words) >= 3 and sum(w.isupper() for w in long_words) / len(long_words) >= 0.6


def _is_foreign(word: str) -> bool:
    return (
        len(word) >= 2
        and word.isascii()
        and bool(re.search(r"[aeiouy]", word.lower()))
        and not is_vietnamese_syllable(word)
        and not _UNACCENTED_RE.match(word.lower())
    )


def respell_for_vietnamese_voice(text: str) -> str:
    """Rewrite the English words and acronyms in `text` that a vi-VN voice misreads."""
    table = _readings()
    tokens = list(_WORD_RE.finditer(text or ""))
    words = [t.group(0) for t in tokens]
    shouting = _is_shouting(words)
    foreign = [_is_foreign(w) for w in words]
    # "to", "by", "me"... are spelled like Vietnamese words: they need an English phrase around them.
    shared = [not f and w.isascii() and is_vietnamese_syllable(w) for w, f in zip(words, foreign)]
    respell = [w.lower() in table and not s for w, s in zip(words, shared)]

    start = 0
    while start < len(words):
        end = start
        while (
            end + 1 < len(words)
            and (foreign[end] or shared[end])
            and (foreign[end + 1] or shared[end + 1])
            and not re.search(r"[.!?,;:\n]", text[tokens[end].end():tokens[end + 1].start()])
        ):
            end += 1
        sure = [i for i in range(start, end + 1) if foreign[i]]
        if len(sure) >= 2 and len(sure) / (end + 1 - start) >= 0.3:
            for i in range(start, end + 1):
                inside = sure[0] - 1 <= i < sure[-1]
                closes = i == sure[-1] + 1 and words[i].lower() in _CLOSERS
                if shared[i] and (inside or closes) and words[i].lower() in table:
                    respell[i] = True
        start = end + 1

    out: List[str] = []
    pos = 0
    for tok, word, wanted in zip(tokens, words, respell):
        spoken = word
        if not shouting and word in _CASED:
            spoken = _CASED[word]
        elif wanted:
            spoken = table[word.lower()]
        gap = text[pos:tok.start()]
        out.append(gap)
        if spoken != word and gap[-1:].isdigit():
            out.append(" ")
        out.append(spoken)
        if spoken != word and text[tok.end():tok.end() + 1].isdigit():  # "GPT5" -> "chi pi ti 5"
            out.append(" ")
        pos = tok.end()
    out.append((text or "")[pos:])
    result = "".join(out)
    return result.lower() if shouting else result
