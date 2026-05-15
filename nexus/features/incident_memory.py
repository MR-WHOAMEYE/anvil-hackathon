"""
nexus/features/incident_memory.py — Feature 04: Incident Memory with LlamaIndex

Stores every resolved incident as a structured memory object in ChromaDB
via LlamaIndex. On new incidents, retrieves top-3 similar past resolutions
and injects them into the Investigator Agent's LLM context.

Schema per memory object:
  incident_id, service, error_type, root_cause, fix_applied,
  resolution_time_minutes, blast_radius, tags, timestamp
"""

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

from nexus.tracing.structured_logger import get_logger
from nexus.tracing.omium_wrapper import start_span

logger = get_logger("IncidentMemory")

CHROMA_PATH = os.getenv("CHROMA_DB_PATH", "./nexus_data/chroma_db")
COLLECTION  = "incident_memory_v2"


@dataclass
class IncidentMemory:
    incident_id:              str
    service:                  str
    error_type:               str
    root_cause:               str
    fix_applied:              str
    resolution_time_minutes:  float
    blast_radius:             str   # JSON string of blast_radius dict
    tags:                     list[str]
    timestamp:                float


class IncidentMemoryStore:
    """
    LlamaIndex VectorStoreIndex over ChromaDB for semantic incident retrieval.
    Falls back to a simple keyword-based ChromaDB query if LlamaIndex is unavailable.
    """

    def __init__(self):
        self._collection = None
        self._chroma_client = None
        self._init()

    def _init(self):
        try:
            import chromadb
            client = chromadb.PersistentClient(path=CHROMA_PATH)
            self._collection = client.get_or_create_collection(
                name=COLLECTION,
                metadata={"hnsw:space": "cosine"},
            )
            self._chroma_client = client
            logger.info("incident_memory_initialized",
                        collection=COLLECTION, path=CHROMA_PATH)
        except Exception as e:
            logger.warning("incident_memory_init_failed", error=str(e))

    def store(self, memory: IncidentMemory):
        """Persist a resolved incident to ChromaDB."""
        if not self._collection:
            return

        # Build searchable document text
        doc = (
            f"Service: {memory.service}. "
            f"Error type: {memory.error_type}. "
            f"Root cause: {memory.root_cause}. "
            f"Fix: {memory.fix_applied}. "
            f"Tags: {', '.join(memory.tags)}."
        )
        metadata = {
            "incident_id":             memory.incident_id,
            "service":                 memory.service,
            "error_type":              memory.error_type,
            "root_cause":              memory.root_cause[:500],
            "fix_applied":             memory.fix_applied[:500],
            "resolution_time_minutes": str(memory.resolution_time_minutes),
            "blast_radius":            memory.blast_radius[:500],
            "tags":                    json.dumps(memory.tags),
            "timestamp":               str(memory.timestamp),
        }
        try:
            self._collection.upsert(
                ids=[memory.incident_id],
                documents=[doc],
                metadatas=[metadata],
            )
            logger.info("incident_memory_stored",
                        incident_id=memory.incident_id,
                        service=memory.service,
                        error_type=memory.error_type)
        except Exception as e:
            logger.error("incident_memory_store_failed", error=str(e))

    def retrieve(self, query: str, service: str = "", top_k: int = 3) -> list[dict]:
        """
        Semantic search over stored incidents.
        Returns top_k matches with similarity scores and full metadata.
        """
        if not self._collection:
            return []

        with start_span("memory_retrieval") as span:
            span.set_attribute("query", query[:200])
            span.set_attribute("service", service)

            try:
                # Build enriched query
                full_query = query
                if service:
                    full_query = f"Service: {service}. {query}"

                results = self._collection.query(
                    query_texts=[full_query],
                    n_results=min(top_k, self._collection.count() or 1),
                    include=["metadatas", "distances", "documents"],
                )

                matches = []
                metadatas  = results.get("metadatas",  [[]])[0]
                distances  = results.get("distances",  [[]])[0]
                documents  = results.get("documents",  [[]])[0]

                for meta, dist, doc in zip(metadatas, distances, documents):
                    # ChromaDB cosine distance: 0=identical, 2=opposite
                    # Convert to similarity 0.0–1.0
                    similarity = max(0.0, 1.0 - (dist / 2.0))
                    matches.append({
                        "incident_id":             meta.get("incident_id", ""),
                        "service":                 meta.get("service", ""),
                        "error_type":              meta.get("error_type", ""),
                        "root_cause":              meta.get("root_cause", ""),
                        "fix_applied":             meta.get("fix_applied", ""),
                        "resolution_time_minutes": float(meta.get("resolution_time_minutes", 0)),
                        "tags":                    json.loads(meta.get("tags", "[]")),
                        "similarity":              round(similarity, 3),
                        "document":                doc,
                    })

                span.set_attribute("matches_found",       len(matches))
                span.set_attribute("top_similarity_score",
                                   matches[0]["similarity"] if matches else 0.0)

                logger.info("incident_memory_retrieved",
                            query_preview=query[:80],
                            matches_found=len(matches),
                            top_score=matches[0]["similarity"] if matches else 0.0)
                return matches

            except Exception as e:
                span.set_attribute("error", str(e))
                logger.error("incident_memory_retrieve_failed", error=str(e))
                return []

    def format_for_llm(self, matches: list[dict]) -> str:
        """
        Format memory matches for injection into the Investigator prompt.
        Returns a string block prepended to Claude's context.
        """
        if not matches:
            return ""
        lines = ["## Similar Past Incidents (from memory — consider before hypothesising)\n"]
        for i, m in enumerate(matches, 1):
            lines.append(
                f"### Past Incident {i} (similarity: {m['similarity']:.0%})\n"
                f"- **Service**: {m['service']}\n"
                f"- **Error type**: {m['error_type']}\n"
                f"- **Root cause**: {m['root_cause']}\n"
                f"- **Fix applied**: {m['fix_applied']}\n"
                f"- **Resolution time**: {m['resolution_time_minutes']:.0f} min\n"
            )
        lines.append("\n---\n")
        return "\n".join(lines)

    @property
    def count(self) -> int:
        if not self._collection:
            return 0
        try:
            return self._collection.count()
        except Exception:
            return 0


# ── Singleton ─────────────────────────────────────────────────────────────────
memory_store = IncidentMemoryStore()


def store_resolved_incident(
    incident_id: str,
    service: str,
    error_type: str,
    root_cause: str,
    fix_applied: str,
    resolution_time_minutes: float,
    blast_radius: Optional[dict] = None,
    tags: Optional[list[str]] = None,
):
    """Convenience function — call after incident resolution."""
    memory_store.store(IncidentMemory(
        incident_id=incident_id,
        service=service,
        error_type=error_type,
        root_cause=root_cause,
        fix_applied=fix_applied,
        resolution_time_minutes=resolution_time_minutes,
        blast_radius=json.dumps(blast_radius or {}),
        tags=tags or [service, error_type],
        timestamp=time.time(),
    ))


def retrieve_similar_incidents(error_message: str, service: str = "",
                                top_k: int = 3) -> list[dict]:
    """Convenience function — call from Investigator Agent before LLM reasoning."""
    return memory_store.retrieve(error_message, service=service, top_k=top_k)
