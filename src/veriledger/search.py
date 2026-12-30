"""Search inside one filing: BM25 over words, fused with character n-grams. No model, no network.

Words find exact terms and numbers. N-grams find other forms of a word ("restated", "restatement") and
survive hyphens and small spelling differences. Each score is divided by the best one, then both are added
with fixed weights, so a score is between 0 and 1 and says how a passage compares with the best.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Protocol

import numpy as np

from .models import Snippet

TARGET = 1500  # characters in a chunk
MAX_TABLE = 4000  # a table up to here stays in one chunk, with its title and its column headings
LONG_LINE = 2400  # longer lines of prose are cut at the end of a sentence
MAX_ROW = 8000  # a table row stays whole up to here

K1, B = 1.2, 0.75  # the usual BM25 settings
GRAM = 4
GRAM_BITS = 20  # size of the hash that stands for one n-gram
WORD_WEIGHT = 0.8  # n-grams get the rest; words alone rank real filings better than n-grams alone
MAX_QUERY = 1000

_LINE = re.compile(r"[^\n]*\n|[^\n]+")
_YEAR = re.compile(r"\b(?:19|20)\d\d\b")
_SENTENCE_END = re.compile(r"[.;:!?]\s+")
_WORD = re.compile(r"[^\W_]+(?:[.,'’\-][^\W_]+)*")


class SectionLike(Protocol):
    name: str
    start: int
    end: int


class Index:
    def __init__(self, accession: str, text: str, sections: Iterable[SectionLike]):
        self.accession = accession
        self.text = text
        self.chunks = [
            (name, start, end)
            for name, low, high in _spans(len(text), sections)
            for start, end in _chunks(text, low, high)
        ]
        self._vocabulary: dict[str, int] = {}
        word_ids: list[int] = []
        word_docs: list[int] = []
        plain: list[str] = []
        for number, (name, start, end) in enumerate(self.chunks):
            words = _words(text[start:end])
            plain.append(f" {' '.join(words)} ")
            # The section's name counts as part of the chunk, so "Note 7" finds what stands in note 7. So does
            # the heading of a table that is too long for one chunk.
            for word in words + _words(name) + _words(_table_heading(text, start)):
                word_ids.append(self._vocabulary.setdefault(word, len(self._vocabulary)))
                word_docs.append(number)
        count = len(self.chunks)
        self._words = _Postings(np.array(word_ids, np.int64), np.array(word_docs, np.int64), count)
        lengths = np.bincount(np.array(word_docs, np.int64), minlength=count).astype(float)
        self._length_norm = K1 * (1 - B + B * lengths / max(lengths.mean() if count else 1.0, 1.0))

        gram_ids, positions = _grams("".join(plain))
        edges = np.cumsum([len(part) for part in plain]) if plain else np.zeros(0, np.int64)
        docs = np.searchsorted(edges, positions, side="right")
        inside = docs == np.searchsorted(edges, positions + GRAM - 1, side="right")
        self._grams = _Postings(gram_ids[inside], docs[inside], count)
        weights = (1 + np.log(self._grams.counts)) * self._gram_idf(self._grams.terms)
        self._gram_weights = weights
        squares = np.bincount(self._grams.docs, weights=weights**2, minlength=count)
        self._gram_norm = np.sqrt(np.maximum(squares, 1e-12))

    def search(self, query: str, top_k: int = 5) -> list[Snippet]:
        """The best chunks, best first; equal scores keep the order of the filing."""
        if len(query) > MAX_QUERY:
            raise ValueError(f"the query is longer than {MAX_QUERY} characters")
        words = _words(query)
        if not words:
            raise ValueError("the query has no words")
        if top_k < 1:
            raise ValueError("top_k must be at least 1")
        if not self.chunks:
            return []
        fused = np.zeros(len(self.chunks))
        for weight, scores in ((WORD_WEIGHT, self._bm25(words)), (1 - WORD_WEIGHT, self._ngrams(words))):
            fused += weight * scores / max(scores.max(), 1e-12)
        fused = np.round(fused, 9)
        best = np.argsort(-fused, kind="stable")[:top_k]
        return [self._snippet(int(number), float(fused[number])) for number in best if fused[number] > 0]

    def passage(self, chunk_id: str) -> str | None:
        """The text of a chunk by the id that a search gave it."""
        for number, (_, start, end) in enumerate(self.chunks):
            if chunk_id == self._chunk_id(number):
                return self.text[start:end]
        return None

    def _chunk_id(self, number: int) -> str:
        return f"{self.accession}:{number:04d}"

    def _snippet(self, number: int, score: float) -> Snippet:
        name, start, end = self.chunks[number]
        return Snippet(
            accession=self.accession,
            section=name,
            chunk_id=self._chunk_id(number),
            start=start,
            end=end,
            text=self.text[start:end],
            score=round(score, 6),
        )

    def _bm25(self, words: list[str]) -> np.ndarray:
        scores = np.zeros(len(self.chunks))
        for word in dict.fromkeys(words):
            term = self._vocabulary.get(word)
            if term is None:
                continue
            found = self._words.of(term)
            docs, counts = self._words.docs[found], self._words.counts[found]
            idf = np.log(1 + (len(self.chunks) - len(docs) + 0.5) / (len(docs) + 0.5))
            scores[docs] += idf * counts * (K1 + 1) / (counts + self._length_norm[docs])
        return scores

    def _ngrams(self, words: list[str]) -> np.ndarray:
        scores = np.zeros(len(self.chunks))
        terms, counts = np.unique(_grams(f" {' '.join(words)} ")[0], return_counts=True)
        weights = (1 + np.log(counts)) * self._gram_idf(terms)
        for term, weight in zip(terms, weights, strict=True):
            found = self._grams.of(int(term))
            scores[self._grams.docs[found]] += weight * self._gram_weights[found]
        return scores / self._gram_norm

    def _gram_idf(self, terms: np.ndarray) -> np.ndarray:
        frequency = self._grams.frequency(terms)
        return np.log((1 + len(self.chunks)) / (1 + frequency)) + 0.1


class _Postings:
    """For each term the chunks that hold it and how often, as three parallel sorted arrays."""

    def __init__(self, terms: np.ndarray, docs: np.ndarray, doc_count: int):
        width = max(doc_count, 1)
        keys, self.counts = np.unique(terms * width + docs, return_counts=True)
        self.terms, self.docs = keys // width, keys % width

    def of(self, term: int) -> slice:
        return slice(*np.searchsorted(self.terms, [term, term + 1]))

    def frequency(self, terms: np.ndarray) -> np.ndarray:
        return np.searchsorted(self.terms, terms, side="right") - np.searchsorted(self.terms, terms)


def _words(text: str) -> list[str]:
    """Lower-case words; a number keeps its digits but loses its commas, so 8,384 and 8384 are the same."""
    return [
        word.replace(",", "") if word[0].isdigit() else word.replace("’", "'")
        for word in _WORD.findall(text.lower())
    ]


def _grams(text: str) -> tuple[np.ndarray, np.ndarray]:
    """A bucket for every run of GRAM characters, and where it starts."""
    codes = np.frombuffer(text.encode("utf-32-le", "replace"), dtype=np.uint32).astype(np.uint64)
    size = max(len(codes) - GRAM + 1, 0)
    hashed = np.zeros(size, np.uint64)
    for offset in range(GRAM if size else 0):
        hashed = hashed * np.uint64(1_000_003) + codes[offset : offset + size]
    hashed = (hashed * np.uint64(0x9E3779B97F4A7C15)) >> np.uint64(64 - GRAM_BITS)
    return hashed.astype(np.int64), np.arange(size)


def _spans(length: int, sections: Iterable[SectionLike]) -> list[tuple[str, int, int]]:
    """Cut the text at every section edge. Nested sections: the innermost one gives the name."""
    known = [(max(s.start, 0), min(s.end, length), s.name) for s in sections]
    known = [entry for entry in known if entry[0] < entry[1]]
    edges = sorted({0, length, *(e[0] for e in known), *(e[1] for e in known)})
    spans = []
    for low, high in zip(edges, edges[1:], strict=False):
        around = [entry for entry in known if entry[0] <= low and high <= entry[1]]
        name = max(around, key=lambda entry: (entry[0], -entry[1]))[2] if around else ""
        spans.append((name, low, high))
    return spans


def _chunks(text: str, low: int, high: int) -> Iterable[tuple[int, int]]:
    """Whole blocks up to the target size: a paragraph, or a table. Edges carry no whitespace."""
    start = end = low
    for block_start, block_end in _blocks(text, low, high):
        if end > start and block_end - start > TARGET:
            yield from _trimmed(text, start, end)
            start = block_start
        end = block_end
    yield from _trimmed(text, start, end)


def _blocks(text: str, low: int, high: int) -> Iterable[tuple[int, int]]:
    """Tables with the short lines around them as one block, unless too long; everything else by line."""
    table: list[tuple[int, int]] = []
    for piece in [*_pieces(text, low, high), None]:
        line = text[slice(*piece)].strip() if piece else ""
        if line and (_is_row(line) or (len(line) < 150 and line[-1] != ".")):
            table.append(piece)
            continue
        if table and table[-1][1] - table[0][0] <= MAX_TABLE:
            table = [(table[0][0], table[-1][1])]
        yield from table
        table = []
        if piece:
            yield piece


def _is_row(line: str) -> bool:
    return " | " in line or "\t" in line


def _table_heading(text: str, start: int) -> str:
    """For a chunk that begins inside a table: the last row above it that only names years, and its title."""
    above = text[max(start - 2 * MAX_TABLE, 0) : start].split("\n")[:-1]
    if not above or not _is_row(text[start:].partition("\n")[0][:MAX_ROW]) or not _is_row(above[-1]):
        return ""
    for number in range(len(above) - 1, -1, -1):
        line = above[number]
        if _is_row(line) and _YEAR.search(line) and not re.search(r"\d", _YEAR.sub("", line)):
            return " ".join(above[max(number - 1, 0) : number + 1])[:400]
    return ""


def _trimmed(text: str, start: int, end: int) -> Iterable[tuple[int, int]]:
    part = text[start:end]
    if part.strip():
        yield start + len(part) - len(part.lstrip()), end - len(part) + len(part.rstrip())


def _pieces(text: str, low: int, high: int) -> Iterable[tuple[int, int]]:
    for line in _LINE.finditer(text, low, high):
        start, end = line.span()
        row = _is_row(line[0])
        limit = MAX_ROW if row else LONG_LINE
        while end - start > limit:
            size = MAX_ROW if row else TARGET
            cuts = [m.end() for m in _SENTENCE_END.finditer(text, start + size // 2, start + size)]
            cut = cuts[-1] if cuts else text.rfind(" ", start + size // 2, start + size) + 1
            cut = cut or start + size
            yield start, cut
            start = cut
        yield start, end
