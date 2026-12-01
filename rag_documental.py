"""Documental RAG Engine using Hybrid TF-IDF + Lexical Keyword Scoring with explicit source citations."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.models import RAGDocumentChunk


class DocumentRAG:
    """Ingests markdown policy documents, splits by semantic section, and retrieves grounded chunks."""

    def __init__(self, docs_dir: Path) -> None:
        self.docs_dir = docs_dir
        self.chunks: list[dict[str, str]] = []
        self.vectorizer = TfidfVectorizer(
            ngram_range=(1, 2),
            lowercase=True,
            sublinear_tf=True,
        )
        self.tfidf_matrix = None
        self._ingest_documents()

    def _ingest_documents(self) -> None:
        self.chunks.clear()
        if not self.docs_dir.exists():
            return

        for md_file in sorted(self.docs_dir.glob("*.md")):
            raw_text = md_file.read_text(encoding="utf-8")
            sections = re.split(r"(?=^##\s+)", raw_text, flags=re.MULTILINE)
            doc_title = md_file.stem
            chunk_idx = 0
            for sec in sections:
                cleaned = sec.strip()
                if not cleaned or (cleaned.startswith("# ") and "\n##" not in cleaned and len(sections) > 1):
                    # Header preamble
                    lines = cleaned.splitlines()
                    if lines:
                        doc_title = lines[0].lstrip("# ").strip()
                    if len(lines) <= 2:
                        continue
                lines = cleaned.splitlines()
                sec_header = lines[0].lstrip("# ").strip() if lines else doc_title
                chunk_idx += 1
                self.chunks.append(
                    {
                        "chunk_id": f"{md_file.stem}#sec{chunk_idx}",
                        "source_document": md_file.name,
                        "section": sec_header,
                        "content": cleaned,
                    }
                )

        if self.chunks:
            corpus = [f"{c['section']} {c['content']}" for c in self.chunks]
            self.tfidf_matrix = self.vectorizer.fit_transform(corpus)

    def retrieve(self, query: str, top_k: int = 3) -> list[RAGDocumentChunk]:
        """Retrieve top_k relevant policy chunks using hybrid TF-IDF cosine + keyword overlap boost."""
        if not self.chunks or self.tfidf_matrix is None:
            return []

        q_vec = self.vectorizer.transform([query])
        cos_scores = cosine_similarity(q_vec, self.tfidf_matrix).flatten()

        query_tokens = {
            tok
            for tok in re.findall(r"[a-záéíóúñ0-9]+", query.lower())
            if len(tok) > 2
        }

        hybrid_scores: list[float] = []
        for idx, chunk in enumerate(self.chunks):
            chunk_tokens = set(
                re.findall(r"[a-záéíóúñ0-9]+", chunk["content"].lower())
            )
            overlap = (
                len(query_tokens & chunk_tokens) / max(len(query_tokens), 1)
                if query_tokens
                else 0.0
            )
            score = float(0.65 * cos_scores[idx] + 0.35 * overlap)
            hybrid_scores.append(score)

        ranked_indices = np.argsort(hybrid_scores)[::-1][:top_k]
        return self._build_results(ranked_indices, hybrid_scores)

    # Domain anchors used by the deterministic abstention fallback (when Vertex AI is unavailable).
    DOMAIN_ANCHORS = (
        "garant", "reembols", "devoluc", "devolv", "nota de cr", "exclus", "licencia", "liquido", "líquido",
        "ip68", "umbral", "aprobaci", "supervisor", "sla", "despacho", "penaliz", "compensa", "re-ruteo",
        "reruteo", "centro de distribuci", "bodega", "falla", "defect", "satisfacci", "tarjeta", "cvv",
        "auditor", "pii", "datos personales", "indemniza", "atraso", "retraso", "b2b", "b2c", "cupón", "cupon",
    )

    @classmethod
    def has_domain_anchor(cls, query: str) -> bool:
        q = query.lower()
        return any(a in q for a in cls.DOMAIN_ANCHORS)

    @staticmethod
    def best_sentences(chunk: RAGDocumentChunk, query: str, n: int = 2) -> list[str]:
        """Verbatim sentences of the chunk with the highest lexical overlap with the query (for faithful citation)."""
        body = "\n".join(line for line in chunk.excerpt.splitlines() if not line.startswith("#"))
        sentences = [s.strip(" -\n") for s in re.split(r"(?<=[.:])\s+|\n", body) if len(s.strip()) > 25]
        q_tokens = {t for t in re.findall(r"[a-záéíóúñ0-9]+", query.lower()) if len(t) > 3}
        scored = sorted(
            sentences,
            key=lambda s: -len(q_tokens & set(re.findall(r"[a-záéíóúñ0-9]+", s.lower()))),
        )
        return scored[:n]

    def _build_results(self, ranked_indices: Any, hybrid_scores: list[float]) -> list[RAGDocumentChunk]:
        results: list[RAGDocumentChunk] = []
        for idx in ranked_indices:
            sc = round(hybrid_scores[int(idx)], 4)
            if sc <= 0.01:
                continue
            ch = self.chunks[int(idx)]
            results.append(
                RAGDocumentChunk(
                    chunk_id=ch["chunk_id"],
                    source_document=ch["source_document"],
                    section=ch["section"],
                    score=sc,
                    excerpt=ch["content"],
                )
            )
        return results
