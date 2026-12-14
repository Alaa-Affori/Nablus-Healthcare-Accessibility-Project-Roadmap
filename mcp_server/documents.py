"""
search_documents - the 8th MCP tool (Phase 4.2 RAG). Registered only when the persistent index exists
(data/processed/rag_index/index_manifest.json, built by analysis/14_build_rag_index.py).
Returns verbatim passages with document title, exact PDF page (and printed page label), source URL and scores.
Never invents citations: below the calibrated evidence threshold the status is "no_results".
"""

from pathlib import Path
from typing import Annotated, Optional

from pydantic import Field

DOC_INDEX = Path(__file__).resolve().parents[1] / "data/processed/rag_index"


def available() -> bool:
    return (DOC_INDEX / "index_manifest.json").exists()


def search_documents_impl(query: str, k: int = 5, doc_ids: Optional[list[str]] = None, max_chars: int = 700) -> dict:
    from . import rag
    from .engine import ToolError
    from .service import envelope
    if not query or not query.strip():
        raise ToolError("invalid_parameters", "query must not be empty.")
    try:
        man, hits, best = rag.search(query.strip(), k=k, doc_ids=doc_ids)
    except Exception as e:  # Ollama down / model missing
        raise ToolError("embedding_service_unavailable",
                        f"The local embedding service (Ollama {rag.EMBED_MODEL} at {rag.OLLAMA_URL}) did not respond: {type(e).__name__}. "
                        "No document evidence can be returned.")
    for h in hits:
        if len(h["text"]) > max_chars:
            h["text"] = h["text"][:max_chars] + " …"
    docs = [{"doc_id": d, "title_ar": m["title_ar"], "title_en": m["title_en"], "publisher": m["publisher"],
             "reference_year": m["reference_year"], "url": m["url"], "retrieved": m["retrieved_utc"][:10]}
            for d, m in man["documents"].items()]
    status = "ok" if hits else "no_results"
    warns = [] if hits else [f"No passage reached the evidence threshold (best semantic score {best:.2f} < "
                             f"{man['retrieval']['evidence_gate']}). The indexed documents do not answer this question."]
    return envelope("search_documents", {"query": query, "k": k, "doc_ids": doc_ids},
                    {"passages": hits, "best_semantic_score": round(best, 4) if best is not None else None,
                     "evidence_threshold": man["retrieval"]["evidence_gate"], "indexed_documents": docs},
                    status=status, units={"scores": "cosine similarity (0-1), BM25, reciprocal-rank fusion"},
                    model=man["retrieval"]["method"] + f"; embeddings {man['embedding']['model']}",
                    warnings=warns, sources=("moh_docs",),
                    extra_limits=["Only 2 MoH documents are indexed (Annual Health Report 2021, National Health Strategy 2021-2025); "
                                  "statements are as of their reference years, not 2026.",
                                  "Arabic PDF text has extraction artifacts (reversed lam-alef ligature, repeated letters); "
                                  "passages are quoted verbatim from the PDF text layer; text inside images/charts is not indexed."])


def register(mcp, annotations, response_model, runner):
    if not available():
        return False

    @mcp.tool(annotations=annotations)
    def search_documents(
        query: Annotated[str, Field(description="Question or keywords, Arabic or English")],
        k: Annotated[int, Field(ge=1, le=10, description="Number of passages")] = 5,
        doc_ids: Annotated[Optional[list[str]], Field(None, description="Restrict to doc_ids (moh_annual_2021, moh_strategy_2021_2025)")] = None,
    ) -> response_model:
        """Search the indexed official Ministry of Health documents and return verbatim passages with document title,
        exact PDF page reference, source URL and relevance scores. Returns status 'no_results' when evidence is insufficient."""
        return runner("search_documents", search_documents_impl, query=query, k=k, doc_ids=doc_ids)

    return True
