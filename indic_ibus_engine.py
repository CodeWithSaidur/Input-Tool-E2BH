#!/usr/bin/env python3
"""
Google Input Tools-style phonetic IBus engine for 12 Indic languages.

Supports system-wide typing on Ubuntu (Wayland & X11) with an inline preedit
buffer, cursor-positioned numbered candidate popup, arrow/number selection,
and non-blocking Google Input Tools API lookups.
"""

from __future__ import annotations

import argparse
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
import threading
import time
import xml.sax.saxutils as saxutils

import gi

gi.require_version("IBus", "1.0")
from gi.repository import GLib, GObject, IBus  # noqa: E402
import requests  # noqa: E402


COMPONENT_NAME = "org.freedesktop.IBus.GoogleIndicInput"
API_URL = "https://inputtools.google.com/request"
STATE_FILE = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "google_indic_active"
CACHE_FILE = (
    Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    / "google-indic-cache.json"
)


def is_indic_mode_active() -> bool:
    """Return True when Indic transliteration is active, False when paused (English)."""
    try:
        return STATE_FILE.read_text(encoding="utf-8").strip() != "0"
    except OSError:
        return True


def set_indic_mode_active(active: bool) -> None:
    """Persist Indic/English toggle state across engine instances and GUI."""
    try:
        STATE_FILE.write_text("1" if active else "0", encoding="utf-8")
    except OSError:
        pass


@dataclass(frozen=True)
class LanguageSpec:
    engine_name: str
    longname: str
    description: str
    language: str
    itc: str
    symbol: str


LANGUAGES: tuple[LanguageSpec, ...] = (
    LanguageSpec(
        engine_name="google-indic-as",
        longname="Assamese (inputTool)",
        description="inputTool phonetic transliteration for Assamese (অসমীয়া)",
        language="as",
        itc="as-t-i0-und",
        symbol="অ",
    ),
    LanguageSpec(
        engine_name="google-indic-bn",
        longname="Bengali (inputTool)",
        description="inputTool phonetic transliteration for Bengali (বাংলা)",
        language="bn",
        itc="bn-t-i0-und",
        symbol="বা",
    ),
    LanguageSpec(
        engine_name="google-indic-hi",
        longname="Hindi (inputTool)",
        description="inputTool phonetic transliteration for Hindi (हिन्दी)",
        language="hi",
        itc="hi-t-i0-und",
        symbol="हि",
    ),
)


_BN_VOWELS = {
    "aa": ("আ", "া"),
    "a": ("অ", ""),
    "ii": ("ঈ", "ী"),
    "ee": ("ঈ", "ী"),
    "i": ("ই", "ি"),
    "uu": ("ঊ", "ূ"),
    "oo": ("ঊ", "ূ"),
    "u": ("উ", "ু"),
    "ri": ("ঋ", "ৃ"),
    "oi": ("ঐ", "ৈ"),
    "ai": ("ঐ", "ৈ"),
    "ou": ("ঔ", "ৌ"),
    "au": ("ঔ", "ৌ"),
    "e": ("এ", "ে"),
    "o": ("ও", "ো"),
}

_BN_CONSONANTS = {
    "chh": "ছ",
    "ksh": "ক্ষ",
    "kh": "খ",
    "gh": "ঘ",
    "ng": "ঙ",
    "ch": "চ",
    "jh": "ঝ",
    "th": "থ",
    "dh": "ধ",
    "ph": "ফ",
    "bh": "ভ",
    "sh": "শ",
    "k": "ক",
    "g": "গ",
    "c": "চ",
    "j": "জ",
    "t": "ত",
    "d": "দ",
    "n": "ন",
    "p": "প",
    "f": "ফ",
    "b": "ব",
    "v": "ভ",
    "m": "ম",
    "y": "য",
    "r": "র",
    "l": "ল",
    "s": "স",
    "h": "হ",
    "w": "ও",
    "z": "জ",
    "q": "ক",
    "x": "ক্স",
}

_HI_VOWELS = {
    "aa": ("आ", "ा"),
    "a": ("अ", ""),
    "ii": ("ई", "ी"),
    "ee": ("ई", "ी"),
    "i": ("इ", "ि"),
    "uu": ("ऊ", "ू"),
    "oo": ("ऊ", "ू"),
    "u": ("उ", "ु"),
    "ri": ("ऋ", "ृ"),
    "ai": ("ऐ", "ै"),
    "au": ("औ", "ौ"),
    "ou": ("औ", "ौ"),
    "e": ("ए", "े"),
    "o": ("ओ", "ो"),
}

_HI_CONSONANTS = {
    "chh": "छ",
    "ksh": "क्ष",
    "kh": "ख",
    "gh": "घ",
    "ng": "ङ",
    "ch": "च",
    "jh": "झ",
    "th": "थ",
    "dh": "ध",
    "ph": "फ",
    "bh": "भ",
    "sh": "श",
    "k": "क",
    "g": "ग",
    "c": "च",
    "j": "ज",
    "t": "त",
    "d": "द",
    "n": "न",
    "p": "प",
    "f": "फ",
    "b": "ब",
    "v": "व",
    "w": "व",
    "m": "म",
    "y": "य",
    "r": "र",
    "l": "ल",
    "s": "स",
    "h": "ह",
    "z": "ज़",
    "q": "क",
    "x": "क्स",
}

_SCHEMES = {
    "bn": (_BN_VOWELS, _BN_CONSONANTS, "্"),
    "as": (_BN_VOWELS, {**_BN_CONSONANTS, "r": "ৰ", "w": "ৱ"}, "্"),
    "hi": (_HI_VOWELS, _HI_CONSONANTS, "्"),
}


def instant_transliterate(word: str, lang: str) -> str:
    """Compute an immediate 0ms local phonetic preview while Google API responds."""
    scheme = _SCHEMES.get(lang)
    if not scheme or not word:
        return word

    vowels, consonants, virama = scheme
    tokens = sorted({*vowels.keys(), *consonants.keys()}, key=len, reverse=True)
    text = word.lower()
    out: list[str] = []
    i = 0
    prev_was_consonant = False

    while i < len(text):
        matched = None
        for tok in tokens:
            if text.startswith(tok, i):
                matched = tok
                break

        if matched is None:
            if text[i] != "'":
                out.append(text[i])
            prev_was_consonant = False
            i += 1
            continue

        if matched in vowels:
            indep, matra = vowels[matched]
            out.append(matra if prev_was_consonant else indep)
            prev_was_consonant = False
        else:
            if prev_was_consonant:
                out.append(virama)
            out.append(consonants[matched])
            prev_was_consonant = True
        i += len(matched)

    return "".join(out) or word


_BN_VOWEL_MATRAS = ("া", "ি", "ী", "ু", "ূ", "ৃ", "ে", "ৈ", "ো", "ৌ")
_BN_DIACRITICS = ("্", "ঁ", "ং", "ঃ")
_BN_MATRAS = _BN_VOWEL_MATRAS + _BN_DIACRITICS

_HI_VOWEL_MATRAS = ("ा", "ि", "ी", "ु", "ू", "ृ", "े", "ै", "ो", "ौ")
_HI_DIACRITICS = ("्", "ँ", "ं", "ः", "़")
_HI_MATRAS = _HI_VOWEL_MATRAS + _HI_DIACRITICS

_BN_CONJUNCTS: dict[str, tuple[str, ...]] = {
    "ক": ("ক্ক", "ক্ট", "ক্ত", "ক্ত্র", "ক্ন", "ক্ম", "ক্ষ", "ক্ষ্ম", "ক্স", "ঙ্ক্ষ", "ঙ্ক", "ক্ব", "স্ক", "র্ক"),
    "খ": ("ঙ্খ", "স্খ"),
    "গ": ("গ্ধ", "গ্ন", "গ্ম", "গ্ব", "ঙ্গ", "দ্গ", "র্গ"),
    "ঘ": ("ঘ্ন", "ঙ্ঘ"),
    "ঙ": ("ঙ্ক", "ঙ্ক্ষ", "ঙ্খ", "ঙ্গ", "ঙ্ঘ", "ঙ্ম"),
    "চ": ("চ্চ", "চ্ছ", "চ্ব", "ঞ্চ", "শ্চ"),
    "ছ": ("চ্ছ", "ঞ্ছ"),
    "জ": ("জ্জ", "জ্ঝ", "জ্ঞ", "জ্ব", "ঞ্জ", "ব্জ", "র্জ"),
    "ঝ": ("জ্ঝ", "ঞ্ঝ"),
    "ঞ": ("ঞ্চ", "ঞ্ছ", "ঞ্জ", "ঞ্ঝ"),
    "ট": ("ট্ট", "ট্ম", "ক্ট", "ণ্ট", "ষ্ট", "স্ট"),
    "ড": ("ড্ড", "ন্ড", "ল্ড"),
    "ণ": ("ণ্ট", "ণ্ঠ", "ণ্ড", "ণ্ণ", "ণ্ম", "ষ্ণ", "হ্ণ"),
    "ত": ("ত্ত", "ত্ত্র", "ত্থ", "ত্ন", "ত্ম", "ত্ব", "ক্ত", "ক্ত্র", "ন্ত", "ন্ত্র", "স্ত", "স্ত্র", "র্ত"),
    "থ": ("ত্থ", "ন্থ", "স্থ"),
    "দ": ("দ্দ", "দ্ধ", "দ্ব", "দ্ম", "দ্ভ", "ন্দ", "ন্দ্র", "ব্দ", "র্দ"),
    "ধ": ("ধ্ন", "ধ্ম", "ধ্ব", "দ্ধ", "ন্ধ", "ব্ধ", "র্ধ"),
    "ন": ("ন্ত", "ন্ত্র", "ন্থ", "ন্দ", "ন্দ্র", "ন্ধ", "ন্ন", "ন্ম", "ন্ব", "ন্স", "ন্ট", "ন্ড", "গ্ন", "ত্ন", "স্ন", "হ্ন"),
    "প": ("প্ত", "প্ন", "প্প", "প্স", "ম্প", "ল্প", "ষ্প", "স্প", "র্প"),
    "ফ": ("ম্ফ", "ষ্ফ", "স্ফ"),
    "ব": ("ব্জ", "ব্দ", "ব্ধ", "ব্ব", "ম্ব", "র্ব"),
    "ভ": ("দ্ভ", "ম্ভ"),
    "ম": ("ম্প", "ম্ফ", "ম্ব", "ম্ভ", "ম্ম", "ম্ন", "ক্ম", "ক্ষ্ম", "দ্ম", "স্ম", "হ্ম", "র্ম"),
    "য": ("য্য", "র্য"),
    "র": ("র্ক", "র্গ", "র্চ", "র্জ", "র্ত", "র্দ", "র্ধ", "র্ন", "র্প", "র্ব", "র্ম", "র্য", "র্শ", "র্ষ", "র্স", "র্হ"),
    "ৰ": ("ৰ্ক", "ৰ্গ", "ৰ্চ", "ৰ্জ", "ৰ্ত", "ৰ্দ", "ৰ্ধ", "ৰ্ন", "ৰ্প", "ৰ্ব", "ৰ্ম", "ৰ্য", "ৰ্শ", "ৰ্ষ", "ৰ্স", "ৰ্হ"),
    "ল": ("ল্ক", "ল্গ", "ল্ট", "ল্ড", "ল্প", "ল্ম", "ল্ল"),
    "শ": ("শ্চ", "শ্ন", "শ্ম", "শ্ব", "র্শ"),
    "ষ": ("ষ্ক", "ষ্ট", "ষ্ঠ", "ষ্ণ", "ষ্প", "ষ্ফ", "ষ্ম", "ক্ষ", "ক্ষ্ম", "ঙ্ক্ষ", "র্ষ"),
    "স": ("স্ক", "স্খ", "স্ট", "স্ত", "স্ত্র", "স্থ", "স্ন", "স্প", "স্ফ", "স্ব", "স্ম", "ক্স", "ন্স", "র্স"),
    "হ": ("হ্ণ", "হ্ন", "হ্ম", "হ্ব", "র্হ"),
}

_HI_CONJUNCTS: dict[str, tuple[str, ...]] = {
    "क": ("क्क", "क्ट", "क्त", "क्त्र", "क्न", "क्म", "क्ष", "क्ष्ण", "क्ष्म", "क्स", "क्व", "ङ्क्ष", "स्क", "र्क"),
    "ख": ("ख्न", "स्ख"),
    "ग": ("ग्ल", "ग्न", "ग्व", "ग्द", "ङ्ग", "र्ग"),
    "घ": ("घ्न", "ङ्घ"),
    "च": ("च्च", "च्छ", "ञ्च", "श्च"),
    "ज": ("ज्ज", "ज्ञ", "ज्व", "ञ्ज", "र्ज"),
    "ट": ("ट्ट", "ष्ट", "स्ट", "ण्ट"),
    "ड": ("ड्ड", "ण्ड"),
    "त": ("त्त", "त्त्र", "त्थ", "त्न", "त्म", "त्व", "त्स", "क्त", "न्त", "न्त्र", "स्त", "स्त्र", "त्र", "र्त"),
    "द": ("द्द", "द्ध", "द्व", "द्म", "द्भ", "न्द", "र्द्र"),
    "ध": ("ध्न", "ध्म", "ध्व", "द्ध", "न्ध", "र्ध"),
    "न": ("न्त", "न्त्र", "न्द", "न्ध", "न्न", "न्म", "न्व", "न्स", "ग्न", "स्न", "ह्न"),
    "प": ("प्त", "प्न", "प्प", "प्स", "म्प", "ल्प", "ष्प", "स्प", "र्प"),
    "ब": ("ब्द", "ब्ध", "ब्ब", "म्ब", "र्ब"),
    "भ": ("द्भ", "म्भ"),
    "म": ("म्प", "म्ब", "म्भ", "म्म", "क्म", "क्ष्म", "त्म", "द्म", "स्म", "ह्म", "र्म"),
    "र": ("र्क", "र्ग", "र्च", "र्ज", "र्त", "र्द", "र्ध", "र्न", "र्प", "र्ब", "र्म", "र्य", "र्श", "र्ष", "र्स", "र्ह"),
    "ल": ("ल्क", "ल्ग", "ल्प", "ल्म", "ल्ल"),
    "व": ("व्व", "त्व", "द्व", "स्व", "ह्व"),
    "श": ("श्र", "श्च", "श्न", "श्म", "श्व", "र्श"),
    "ष": ("ष्क", "ष्ट", "ष्ठ", "ष्ण", "ष्प", "ष्म", "क्ष", "क्ष्म", "र्ष"),
    "स": ("स्क", "स्ट", "स्त", "स्त्र", "स्थ", "स्न", "स्प", "स्व", "स्म", "क्स", "न्स", "र्स"),
    "ह": ("ह्ण", "ह्न", "ह्म", "ह्व", "र्ह"),
}

_STANDALONE_SYMBOLS = {
    "bn": ["অ", "আ", "ই", "ঈ", "উ", "ঊ", "ঋ", "এ", "ঐ", "ও", "ঔ", "ং", "ঃ", "ঁ", "্", "ৎ", "।", "॥", "৳"],
    "as": ["অ", "আ", "ই", "ঈ", "উ", "ঊ", "ঋ", "এ", "ঐ", "ও", "ঔ", "ং", "ঃ", "ঁ", "্", "ৎ", "ৰ", "ৱ", "।", "॥"],
    "hi": ["अ", "आ", "इ", "ई", "उ", "ऊ", "ऋ", "ए", "ऐ", "ओ", "औ", "अं", "अः", "ँ", "्", "़", "।", "॥", "₹"],
}


def _extract_base_consonant(text: str, lang: str) -> tuple[str, str]:
    """Return `(prefix, base_char)` stripping trailing matras/diacritics if present."""
    if not text:
        return "", ""
    trailing_signs = set(_HI_MATRAS if lang == "hi" else _BN_MATRAS)
    end = len(text)
    while end > 1 and text[end - 1] in trailing_signs:
        end -= 1
    return text[: end - 1], text[end - 1]


def suggest_symbol_combinations(text: str, lang: str) -> list[str]:
    """Return vowel matras, phalas, diacritics, and conjuncts that combine with `text`."""
    if not text:
        return list(_STANDALONE_SYMBOLS.get(lang, []))

    prefix, base = _extract_base_consonant(text, lang)
    scheme = _SCHEMES.get(lang)
    if not scheme:
        return [text]

    _, consonants, virama = scheme
    consonant_chars = set(consonants.values()) | {"ড়", "ঢ়", "য়", "শ", "ষ", "স", "হ", "ঙ", "ঞ", "ণ", "ड़", "ढ़", "य़"}
    vowel_matras = _HI_VOWEL_MATRAS if lang == "hi" else _BN_VOWEL_MATRAS
    diacritics = _HI_DIACRITICS if lang == "hi" else _BN_DIACRITICS
    conjuncts_map = _HI_CONJUNCTS if lang == "hi" else _BN_CONJUNCTS

    if base not in consonant_chars:
        standalone = _STANDALONE_SYMBOLS.get(lang, [])
        return [text, *standalone] if text not in standalone else list(standalone)

    items: list[str] = [base]
    for m in vowel_matras:
        items.append(base + m)

    # Common phala combinations (ya, ra, la) right after vowel matras
    phalas = ("य", "र", "ल") if lang == "hi" else ("য", "ৰ" if lang == "as" else "র", "ল")
    for p in phalas:
        if base != p:
            items.append(base + virama + p)

    for d in diacritics:
        items.append(base + d)

    conjuncts = conjuncts_map.get(base)
    if conjuncts:
        for conj in conjuncts:
            if lang == "as":
                conj = conj.replace("র", "ৰ").replace("্ব", "্ৱ")
            items.append(conj)

    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        full = prefix + item
        if full not in seen:
            seen.add(full)
            result.append(full)
    return result


class TransliterationClient:
    """Thread-safe Google Input Tools HTTP client with memory + disk LRU cache."""

    def __init__(
        self,
        max_cache: int = 2000,
        timeout: float = 1.5,
        cache_path: Path | None = CACHE_FILE,
    ) -> None:
        self._max_cache = max_cache
        self._timeout = timeout
        self._cache_path = cache_path
        self._cache: OrderedDict[tuple[str, str], list[str]] = OrderedDict()
        self._lock = threading.Lock()
        self._local = threading.local()
        self._last_save = 0.0
        self._dirty = False
        self._load_disk_cache()

    def _load_disk_cache(self) -> None:
        if self._cache_path is None or not self._cache_path.is_file():
            return
        try:
            raw = json.loads(self._cache_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw[-self._max_cache :]:
                    if (
                        isinstance(item, list)
                        and len(item) == 3
                        and isinstance(item[0], str)
                        and isinstance(item[1], str)
                        and isinstance(item[2], list)
                    ):
                        self._cache[(item[0], item[1])] = [str(c) for c in item[2]]
        except Exception:
            pass

    def _save_disk_cache_if_needed(self, force: bool = False) -> None:
        if self._cache_path is None:
            return
        now = time.monotonic()
        with self._lock:
            if not self._dirty or (not force and now - self._last_save < 2.0):
                return
            snapshot = [[k[0], k[1], v] for k, v in self._cache.items()]
            self._dirty = False
            self._last_save = now
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._cache_path)
        except OSError:
            pass

    def _session(self) -> requests.Session:
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            self._local.session = sess
        return sess

    def warm_up(self, itc: str) -> None:
        """Open and keep alive the HTTPS socket before the first keystroke."""
        try:
            self._session().get(
                API_URL,
                params={
                    "text": "a",
                    "itc": itc,
                    "num": 5,
                    "cp": 0,
                    "cs": 1,
                    "ie": "utf-8",
                    "oe": "utf-8",
                    "app": "demopage",
                },
                timeout=self._timeout,
            )
        except Exception:
            pass

    def get_cached(self, itc: str, word: str) -> list[str] | None:
        key = (itc, word)
        with self._lock:
            val = self._cache.get(key)
            if val is not None:
                self._cache.move_to_end(key)
                return list(val)
        return None

    def _put_cache(self, itc: str, word: str, candidates: list[str]) -> None:
        key = (itc, word)
        with self._lock:
            self._cache[key] = list(candidates)
            self._cache.move_to_end(key)
            while len(self._cache) > self._max_cache:
                self._cache.popitem(last=False)
            self._dirty = True
        self._save_disk_cache_if_needed()

    def fetch(self, word: str, itc: str, num: int = 6) -> list[str]:
        """Fetch phonetic transliteration candidates for `word` and cache on success."""
        cached = self.get_cached(itc, word)
        if cached is not None:
            return cached

        params = {
            "text": word,
            "itc": itc,
            "num": num,
            "cp": 0,
            "cs": 1,
            "ie": "utf-8",
            "oe": "utf-8",
            "app": "demopage",
        }
        try:
            response = self._session().get(API_URL, params=params, timeout=self._timeout)
            response.raise_for_status()
            data = response.json()
            if data and data[0] == "SUCCESS":
                raw_list = data[1][0][1]
                candidates = self._normalize_candidates(raw_list, word)
                self._put_cache(itc, word, candidates)
                return candidates
        except Exception:
            pass
        return [word]

    @staticmethod
    def _normalize_candidates(
        raw_list: list[str], word: str, max_items: int = 6
    ) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for item in raw_list:
            if item and item != word and item not in seen:
                seen.add(item)
                result.append(item)
                if len(result) >= max_items:
                    break
        if not result and word:
            result.append(word)
        return result


_CLIENT = TransliterationClient()
_EXECUTOR = ThreadPoolExecutor(max_workers=2)
_PREVIEW_BAR = None

_DIGIT_MAPS = {
    "as": "০১২৩৪৫৬৭৮৯",
    "bn": "০১২৩৪৫৬৭৮৯",
    "hi": "०१२३४५६७८९",
}


class BaseIndicEngine(IBus.Engine):
    """Base IBus engine implementing Google Input Tools-style phonetic popup."""

    LANG_SPEC: LanguageSpec = LANGUAGES[1]  # Default fallback

    def __init__(self) -> None:
        super().__init__()
        self.preedit: str = ""
        self.candidates: list[str] = []
        self.request_seq: int = 0
        self.pending_word: str | None = None
        self.pending_event: threading.Event | None = None
        self.password_mode: bool = False
        self.symbol_mode: bool = False
        self.symbol_header: str = ""
        self._replace_surrounding_count: int = 0
        self._replace_suffix: str = ""
        self._client_caps: int = 0

        self.lookup_table = IBus.LookupTable.new(6, 0, True, True)
        self.lookup_table.set_orientation(IBus.Orientation.HORIZONTAL)

    # --- UI & async lookup helpers ---

    def _update_inline_preedit(self) -> None:
        if not self.preedit:
            self.hide_preedit_text()
            return
        inline = self._selected_candidate() or self.preedit
        preedit_text = IBus.Text.new_from_string(inline)
        attrs = IBus.AttrList()
        attrs.append(
            IBus.Attribute.new(
                IBus.AttrType.UNDERLINE,
                IBus.AttrUnderline.SINGLE,
                0,
                len(inline),
            )
        )
        preedit_text.set_attributes(attrs)
        self.update_preedit_text(preedit_text, len(inline), True)

    def _refresh_selection_ui(self) -> None:
        if _PREVIEW_BAR is not None:
            header = self.symbol_header if self.symbol_mode else ""
            _PREVIEW_BAR.show_candidates(
                header,
                self.candidates,
                self.lookup_table.get_cursor_pos(),
                self.lookup_table.get_page_size(),
                self.LANG_SPEC.language,
                on_click=lambda idx: self.do_candidate_clicked(idx, 1, 0),
            )
        else:
            self.update_lookup_table(self.lookup_table, True)
        self._update_inline_preedit()

    def _update_ui(self) -> None:
        if not self.preedit and not self.symbol_mode:
            self.hide_preedit_text()
            self.hide_auxiliary_text()
            self.hide_lookup_table()
            if _PREVIEW_BAR is not None:
                _PREVIEW_BAR.hide()
            return

        header = self.symbol_header if self.symbol_mode else ""

        # Keep normal typing preview to a single page of selected-language words only
        visible_candidates = self.candidates
        if not self.symbol_mode and visible_candidates:
            visible_candidates = TransliterationClient._normalize_candidates(
                visible_candidates, self.preedit, max_items=6
            )
            self.candidates = visible_candidates

        self.lookup_table.clear()
        for cand in visible_candidates:
            self.lookup_table.append_candidate(IBus.Text.new_from_string(cand))

        if visible_candidates:
            self.lookup_table.set_cursor_pos(0)

        if _PREVIEW_BAR is not None:
            self.hide_auxiliary_text()
            self.hide_lookup_table()
            if visible_candidates:
                _PREVIEW_BAR.show_candidates(
                    header,
                    visible_candidates,
                    0,
                    self.lookup_table.get_page_size(),
                    self.LANG_SPEC.language,
                    on_click=lambda idx: self.do_candidate_clicked(idx, 1, 0),
                )
            else:
                _PREVIEW_BAR.hide()
        else:
            if header:
                self.update_auxiliary_text(IBus.Text.new_from_string(header), True)
            else:
                self.hide_auxiliary_text()
            if visible_candidates:
                self.update_lookup_table(self.lookup_table, True)
            else:
                self.hide_lookup_table()

        self._update_inline_preedit()

    def _start_lookup(self) -> None:
        word = self.preedit
        if not word:
            self.request_seq += 1
            self.candidates = []
            self.pending_word = None
            self.pending_event = None
            self._update_ui()
            return

        itc = self.LANG_SPEC.itc
        cached = _CLIENT.get_cached(itc, word)
        if cached is not None:
            self.request_seq += 1
            self.candidates = cached
            self.pending_word = None
            self.pending_event = None
            self._update_ui()
            return

        self.request_seq += 1
        seq = self.request_seq
        ev = threading.Event()
        self.pending_word = word
        self.pending_event = ev

        # Show instant 0ms local phonetic preview while Google Input Tools fetches
        local_guess = instant_transliterate(word, self.LANG_SPEC.language)
        self.candidates = [local_guess] if local_guess else [word]
        self._update_ui()

        _EXECUTOR.submit(self._fetch_worker, seq, word, itc, ev)

    def _fetch_worker(self, seq: int, word: str, itc: str, ev: threading.Event) -> None:
        if seq != self.request_seq:
            ev.set()
            return
        candidates = _CLIENT.fetch(word, itc)
        ev.set()
        if seq == self.request_seq:
            GLib.idle_add(self._on_lookup_done, seq, word, candidates)

    def _on_lookup_done(self, seq: int, word: str, candidates: list[str]) -> bool:
        if seq == self.request_seq and word == self.preedit:
            self.candidates = candidates
            self.pending_word = None
            self.pending_event = None
            self._update_ui()
        return False

    def _ensure_candidates_ready(self, timeout: float = 0.8) -> None:
        if not self.preedit:
            return
        if self.pending_word == self.preedit and self.pending_event is not None:
            self.pending_event.wait(timeout=timeout)
            cached = _CLIENT.get_cached(self.LANG_SPEC.itc, self.preedit)
            if cached is not None:
                self.candidates = cached
            self.pending_word = None
            self.pending_event = None

    def _selected_candidate(self) -> str:
        if self.candidates and self.lookup_table.get_number_of_candidates() > 0:
            pos = self.lookup_table.get_cursor_pos()
            if 0 <= pos < len(self.candidates):
                return self.candidates[pos]
        return self.preedit

    def _commit_and_clear(self, text: str) -> None:
        replace_count = self._replace_surrounding_count
        replace_suffix = self._replace_suffix
        self.request_seq += 1
        self.preedit = ""
        self.candidates = []
        self.pending_word = None
        self.pending_event = None
        self.symbol_mode = False
        self.symbol_header = ""
        self._replace_surrounding_count = 0
        self._replace_suffix = ""
        self.lookup_table.set_page_size(6)
        self._update_ui()
        if replace_count > 0:
            self.delete_surrounding_text(-replace_count, replace_count)
        final_text = f"{text}{replace_suffix}" if (text and replace_suffix) else text
        if final_text:
            self.commit_text(IBus.Text.new_from_string(final_text))

    def _clear_state(self) -> None:
        self.request_seq += 1
        self.preedit = ""
        self.candidates = []
        self.pending_word = None
        self.pending_event = None
        self.symbol_mode = False
        self.symbol_header = ""
        self._replace_surrounding_count = 0
        self._replace_suffix = ""
        self.lookup_table.set_page_size(6)
        self._update_ui()

    def _open_symbol_combinations(self) -> None:
        lang = self.LANG_SPEC.language
        self.request_seq += 1
        self.pending_word = None
        self.pending_event = None
        self._replace_surrounding_count = 0
        self._replace_suffix = ""

        if self.preedit:
            base = next(
                (c for c in self.candidates if c and not c.isascii()),
                instant_transliterate(self.preedit, lang),
            )
            self.candidates = suggest_symbol_combinations(base, lang)
            self.symbol_mode = True
            self.symbol_header = f"{base} + symbols"
            self.lookup_table.set_page_size(max(6, len(self.candidates)))
            self._update_ui()
            return

        base_char = ""
        if self._client_caps & IBus.Capabilite.SURROUNDING_TEXT:
            try:
                surr_text, cursor_pos, _anchor = self.get_surrounding_text()
                full = surr_text.get_text() if surr_text is not None else ""
                if 0 < cursor_pos <= len(full):
                    before = full[:cursor_pos]
                    stripped = before.rstrip(" ")
                    trailing = len(before) - len(stripped)
                    if trailing <= 1 and stripped:
                        prev_ch = stripped[-1]
                        if not prev_ch.isspace() and not prev_ch.isascii():
                            base_char = prev_ch
                            self._replace_surrounding_count = trailing + 1
                            self._replace_suffix = " " * trailing
            except Exception:
                base_char = ""

        self.candidates = suggest_symbol_combinations(base_char, lang)
        self.symbol_mode = True
        self.symbol_header = f"{base_char} + symbols" if base_char else "Symbols"
        self.lookup_table.set_page_size(max(6, len(self.candidates)))
        self._update_ui()

    # --- IBus.Engine virtual handlers ---

    def do_process_key_event(self, keyval: int, keycode: int, state: int) -> bool:
        # Ignore key release events
        if state & IBus.ModifierType.RELEASE_MASK:
            return False

        # Toggle Active (Indic) / Inactive (English pass-through) on Ctrl + Tab
        relevant_mods = state & (
            IBus.ModifierType.CONTROL_MASK
            | IBus.ModifierType.MOD1_MASK
            | IBus.ModifierType.SUPER_MASK
            | IBus.ModifierType.HYPER_MASK
            | IBus.ModifierType.META_MASK
            | IBus.ModifierType.SHIFT_MASK
        )
        if keyval == IBus.KEY_Tab and relevant_mods == IBus.ModifierType.CONTROL_MASK:
            new_active = not is_indic_mode_active()
            set_indic_mode_active(new_active)
            if not new_active:
                if self.preedit:
                    self._commit_and_clear(self.preedit)
                else:
                    self._clear_state()
            return True

        # In English (Inactive) mode or password/PIN fields, pass keys through untouched
        if not is_indic_mode_active() or self.password_mode:
            if self.preedit or self.symbol_mode:
                self._clear_state()
            return False

        # Ctrl + Space suggests matras, diacritics, and conjuncts for the active char
        if keyval == IBus.KEY_space and relevant_mods == IBus.ModifierType.CONTROL_MASK:
            self._open_symbol_combinations()
            return True

        # Pass through other shortcuts (Ctrl, Alt, Super, Hyper, Meta)
        ignore_mods = (
            IBus.ModifierType.CONTROL_MASK
            | IBus.ModifierType.MOD1_MASK
            | IBus.ModifierType.SUPER_MASK
            | IBus.ModifierType.HYPER_MASK
            | IBus.ModifierType.META_MASK
        )
        if state & ignore_mods:
            return False

        # Navigation & editing while preedit or symbol popup is active
        popup_active = bool(self.preedit or self.symbol_mode)
        if popup_active:
            if keyval == IBus.KEY_BackSpace:
                if self.preedit:
                    self.symbol_mode = False
                    self.symbol_header = ""
                    self.lookup_table.set_page_size(6)
                    self.preedit = self.preedit[:-1]
                    self._start_lookup()
                else:
                    self._clear_state()
                return True

            if keyval == IBus.KEY_Escape:
                self._clear_state()
                return True

            if keyval == IBus.KEY_Left:
                if self.candidates:
                    self.lookup_table.cursor_up()
                    self._refresh_selection_ui()
                return True

            if keyval == IBus.KEY_Right:
                if self.candidates:
                    self.lookup_table.cursor_down()
                    self._refresh_selection_ui()
                return True

            if keyval == IBus.KEY_Up:
                if self.candidates:
                    if self.symbol_mode and len(self.candidates) > 6:
                        pos = self.lookup_table.get_cursor_pos()
                        self.lookup_table.set_cursor_pos((pos - 9) % len(self.candidates))
                    else:
                        self.lookup_table.page_up()
                    self._refresh_selection_ui()
                return True

            if keyval == IBus.KEY_Down:
                if self.candidates:
                    if self.symbol_mode and len(self.candidates) > 6:
                        pos = self.lookup_table.get_cursor_pos()
                        self.lookup_table.set_cursor_pos((pos + 9) % len(self.candidates))
                    else:
                        self.lookup_table.page_down()
                    self._refresh_selection_ui()
                return True

            if keyval == IBus.KEY_Page_Up:
                if self.candidates:
                    self.lookup_table.page_up()
                    self._refresh_selection_ui()
                return True

            if keyval == IBus.KEY_Page_Down:
                if self.candidates:
                    self.lookup_table.page_down()
                    self._refresh_selection_ui()
                return True

            if keyval == IBus.KEY_space:
                self._ensure_candidates_ready()
                chosen = self._selected_candidate()
                suffix = "" if self.symbol_mode else " "
                self._commit_and_clear(chosen + suffix)
                return True

            if keyval in (IBus.KEY_Return, IBus.KEY_KP_Enter):
                self._ensure_candidates_ready()
                self._commit_and_clear(self._selected_candidate())
                return True

            if keyval == IBus.KEY_Tab:
                self._ensure_candidates_ready()
                self._commit_and_clear(self._selected_candidate())
                return False

            if keyval in (IBus.KEY_Home, IBus.KEY_End):
                self._ensure_candidates_ready()
                self._commit_and_clear(self._selected_candidate())
                return False

        ch = IBus.keyval_to_unicode(keyval)

        # Digit 1-6 (or 1-9 in symbol grid) picks candidate when popup is visible
        digit_limit = 9 if self.symbol_mode else 6
        if popup_active and ch and ("1" <= ch <= str(digit_limit)):
            self._ensure_candidates_ready()
            page_size = self.lookup_table.get_page_size()
            pos = self.lookup_table.get_cursor_pos()
            page_start = (pos // page_size) * page_size
            target = page_start + (int(ch) - 1)
            if 0 <= target < len(self.candidates):
                self._commit_and_clear(self.candidates[target])
                return True

        # Standalone digits (0-9) type the active language's native numerals
        if not popup_active and ch and ("0" <= ch <= "9"):
            digit_map = _DIGIT_MAPS.get(self.LANG_SPEC.language)
            if digit_map:
                self.commit_text(IBus.Text.new_from_string(digit_map[int(ch)]))
                return True

        # Letters (and mid-word apostrophe) extend the phonetic buffer
        if ch and (("a" <= ch <= "z") or ("A" <= ch <= "Z") or (ch == "'" and self.preedit)):
            if self.symbol_mode:
                self.symbol_mode = False
                self.symbol_header = ""
                self._replace_surrounding_count = 0
                self._replace_suffix = ""
                self.lookup_table.set_page_size(6)
            self.preedit += ch
            self._start_lookup()
            return True

        # Printable punctuation commits current word + punctuation atomically
        if popup_active and ch and ch.isprintable():
            self._ensure_candidates_ready()
            self._commit_and_clear(self._selected_candidate() + ch)
            return True

        return False

    def do_candidate_clicked(self, index: int, button: int, state: int) -> None:
        if not (self.preedit or self.symbol_mode):
            return
        page_size = self.lookup_table.get_page_size()
        pos = self.lookup_table.get_cursor_pos()
        page_start = (pos // page_size) * page_size
        target = page_start + index
        if 0 <= target < len(self.candidates):
            self._commit_and_clear(self.candidates[target])

    def do_cursor_up(self) -> None:
        if (self.preedit or self.symbol_mode) and self.candidates:
            self.lookup_table.cursor_up()
            self._refresh_selection_ui()

    def do_cursor_down(self) -> None:
        if (self.preedit or self.symbol_mode) and self.candidates:
            self.lookup_table.cursor_down()
            self._refresh_selection_ui()

    def do_page_up(self) -> None:
        if (self.preedit or self.symbol_mode) and self.candidates:
            self.lookup_table.page_up()
            self._refresh_selection_ui()

    def do_page_down(self) -> None:
        if (self.preedit or self.symbol_mode) and self.candidates:
            self.lookup_table.page_down()
            self._refresh_selection_ui()

    def do_set_capabilities(self, caps: int) -> None:
        self._client_caps = caps

    def do_set_content_type(self, purpose: int, hints: int) -> None:
        is_password = purpose in (
            IBus.InputPurpose.PASSWORD,
            IBus.InputPurpose.PIN,
        ) or bool(hints & (IBus.InputHints.HIDDEN_TEXT | IBus.InputHints.PRIVATE))
        self.password_mode = is_password
        if is_password and (self.preedit or self.symbol_mode):
            self._clear_state()

    def do_focus_out(self) -> None:
        self.password_mode = False
        self._clear_state()

    def do_reset(self) -> None:
        self._clear_state()

    def do_enable(self) -> None:
        _EXECUTOR.submit(_CLIENT.warm_up, self.LANG_SPEC.itc)

    def do_disable(self) -> None:
        self.password_mode = False
        self._clear_state()
        _CLIENT._save_disk_cache_if_needed(force=True)


def make_engine_class(spec: LanguageSpec) -> type[BaseIndicEngine]:
    """Create a dedicated GObject subclass bound to a specific Indic language."""
    class_name = "IndicEngine_" + spec.language.replace("-", "_")
    return type(class_name, (BaseIndicEngine,), {"LANG_SPEC": spec})


ENGINE_CLASSES: dict[str, type[BaseIndicEngine]] = {
    spec.engine_name: make_engine_class(spec) for spec in LANGUAGES
}


def build_engines_xml() -> str:
    lines = ["<engines>"]
    for spec in LANGUAGES:
        lines.extend(
            [
                "    <engine>",
                f"        <name>{saxutils.escape(spec.engine_name)}</name>",
                f"        <language>{saxutils.escape(spec.language)}</language>",
                "        <license>MIT</license>",
                "        <author>inputTool</author>",
                "        <layout>us</layout>",
                f"        <longname>{saxutils.escape(spec.longname)}</longname>",
                f"        <description>{saxutils.escape(spec.description)}</description>",
                "        <icon>ibus-keyboard</icon>",
                f"        <symbol>{saxutils.escape(spec.symbol)}</symbol>",
                "        <rank>90</rank>",
                "    </engine>",
            ]
        )
    lines.append("</engines>")
    return "\n".join(lines)


def build_component(exec_cmd: str) -> IBus.Component:
    component = IBus.Component.new(
        COMPONENT_NAME,
        "inputTool",
        "1.0.0",
        "MIT",
        "inputTool",
        "",
        exec_cmd,
        "google-indic-input",
    )
    for spec in LANGUAGES:
        desc = IBus.EngineDesc.new(
            spec.engine_name,
            spec.longname,
            spec.description,
            spec.language,
            "MIT",
            "inputTool",
            "ibus-keyboard",
            "us",
        )
        component.add_engine(desc)
    return component


def run_ibus_service(exec_by_ibus: bool) -> int:
    global _PREVIEW_BAR
    try:
        from preview_bar import BottomPreviewBar

        _PREVIEW_BAR = BottomPreviewBar()
    except Exception:
        _PREVIEW_BAR = None

    IBus.init()
    bus = IBus.Bus()
    if not bus.is_connected():
        print("Error: Cannot connect to IBus daemon.", file=sys.stderr)
        return 1

    loop = GLib.MainLoop()
    bus.connect("disconnected", lambda _bus: loop.quit())

    factory = IBus.Factory.new(bus.get_connection())
    for engine_name, cls in ENGINE_CLASSES.items():
        factory.add_engine(engine_name, GObject.type_from_name(cls.__gtype__.name))

    if exec_by_ibus:
        bus.request_name(COMPONENT_NAME, 0)
    else:
        exec_cmd = f"{sys.executable} {__file__} --ibus"
        component = build_component(exec_cmd)
        bus.register_component(component)
        print("Registered Google Indic Input engines with running IBus daemon.")
        print("Press Ctrl+C to stop standalone mode.")

    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Google Indic Phonetic IBus Engine")
    parser.add_argument("--ibus", action="store_true", help="Launched by ibus-daemon")
    parser.add_argument("--xml", action="store_true", help="Print IBus engines XML")
    args = parser.parse_args()

    if args.xml:
        print(build_engines_xml())
        return 0

    return run_ibus_service(exec_by_ibus=args.ibus)


if __name__ == "__main__":
    raise SystemExit(main())
