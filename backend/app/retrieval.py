"""Layer 4: heading-aware chunking and hybrid (keyword + embedding) retrieval."""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

MAX_CHARS = 1600  # roughly 400 tokens
EMBED_MODEL = "gemini-embedding-001"


@dataclass(frozen=True)
class Chunk:
    id: int
    path: str  # "3. Our programs > 3.1 AI FDE Accelerator > The two plans"
    text: str

    @property
    def full(self) -> str:
        return f"[{self.path}]\n{self.text}"


def _clean(line: str) -> str:
    return re.sub(r"\*\*|\\", "", line).rstrip()


def _split(body: str) -> list[str]:
    """Split a long section at blank lines; a table that must be cut keeps its header row."""
    blocks = [b for b in re.split(r"\n\s*\n", body) if b.strip()]
    pieces = []
    for block in blocks:
        rows = block.split("\n")
        if len(block) > MAX_CHARS and rows[0].startswith("|"):
            head, part = rows[:2], []
            for row in rows[2:]:
                if part and len("\n".join(head + part + [row])) > MAX_CHARS:
                    pieces.append("\n".join(head + part))
                    part = []
                part.append(row)
            pieces.append("\n".join(head + part))
        else:
            pieces.append(block)
    out = [""]
    for piece in pieces:
        if out[-1] and len(out[-1]) + len(piece) > MAX_CHARS:
            out.append("")
        out[-1] = (out[-1] + "\n\n" + piece).strip()
    return out


def chunk(markdown: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    path: list[str] = ["Overview"]
    body: list[str] = []

    def flush():
        text = "\n".join(body).strip()
        if text:
            for part in _split(text):
                chunks.append(Chunk(len(chunks), " > ".join(path), part))
        body.clear()

    for raw in markdown.splitlines():
        line = _clean(raw)
        m = re.match(r"^(#{1,3})\s+(.*)", line)
        if m:
            flush()
            level = len(m.group(1))
            path[:] = path[: level - 1] + [m.group(2)]
        else:
            body.append(line)
    flush()
    return chunks


_STOP = set("a an and are at be can do does for from have how i in is it me much my of on or the to "
            "what when where which who will with you your".split())


def _words(text: str) -> list[str]:
    return [w.rstrip("s") for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP]


class Index:
    """A few dozen chunks: search them all in memory, no vector database needed."""

    def __init__(self, chunks: list[Chunk], vectors: list[list[float]] | None = None):
        self.chunks = chunks
        self.vectors = vectors
        self.docs = [Counter(_words(c.path + " " + c.text)) for c in chunks]
        self.avg = sum(sum(d.values()) for d in self.docs) / len(self.docs)
        self.df = Counter(w for d in self.docs for w in d)

    def _bm25(self, query: str) -> list[float]:
        n, scores = len(self.docs), []
        for d in self.docs:
            length, s = sum(d.values()), 0.0
            for w in set(_words(query)):
                if w in d:
                    idf = math.log(1 + (n - self.df[w] + 0.5) / (self.df[w] + 0.5))
                    s += idf * d[w] * 2.5 / (d[w] + 1.5 * (0.25 + 0.75 * length / self.avg))
            scores.append(s)
        return scores

    def search(self, query: str, query_vector=None, k: int = 4) -> list[Chunk]:
        """Reciprocal rank fusion of keyword and embedding rankings."""
        rankings = [self._bm25(query)]
        if query_vector is not None and self.vectors:
            rankings.append([_cosine(query_vector, v) for v in self.vectors])
        fused = Counter()
        for i, scores in enumerate(rankings):
            order = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)
            for rank, idx in enumerate(order):
                if i > 0 or scores[idx] > 0:  # keyword ranking only counts real matches
                    fused[idx] += 1 / (60 + rank)
        return [self.chunks[i] for i, _ in fused.most_common(k)]


def _cosine(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)) or 1)


def embed_with_usage(client, texts: list[str], *, is_query: bool) -> tuple[list[list[float]], list]:
    """Embed texts in batches of up to 100 and return (vectors, usage_metadata_list)."""
    task = "RETRIEVAL_QUERY" if is_query else "RETRIEVAL_DOCUMENT"
    out, usages = [], []
    for i in range(0, len(texts), 100):
        batch = texts[i : i + 100]
        res = client.models.embed_content(
            model=EMBED_MODEL, contents=batch,
            config={"task_type": task, "output_dimensionality": 768})
        out.extend(e.values for e in res.embeddings)
        usages.append(getattr(res, "usage_metadata", None))
    return out, usages


def embed(client, texts: list[str], *, is_query: bool) -> list[list[float]]:
    vectors, _ = embed_with_usage(client, texts, is_query=is_query)
    return vectors
