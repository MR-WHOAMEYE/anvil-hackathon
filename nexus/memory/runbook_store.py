"""
NEXUS Runbook Store — ChromaDB Vector Memory

Manages the vector memory database for incident embeddings using ChromaDB.
Stores resolved incidents so future similar incidents recall the fix instantly.
Uses incident_id as document ID for upsert semantics.
"""

import os
from datetime import date
from typing import Dict, List, Any, Optional

import chromadb

from nexus.tracing.structured_logger import get_logger

logger = get_logger("RunbookStore")


class RunbookStore:
    """
    Vector memory store backed by ChromaDB.

    Stores resolved incident embeddings (hypothesis + stack trace + fix) for
    semantic similarity search. When a new incident arrives, the Investigator
    queries top-k similar past incidents to accelerate root cause analysis.

    Args:
        persist_path: Directory for ChromaDB persistence. Created if not exists.
        collection_name: Name of the ChromaDB collection.
    """

    def __init__(
        self,
        persist_path: str = "./nexus_data/chroma_db",
        collection_name: str = "incidents"
    ):
        os.makedirs(persist_path, exist_ok=True)
        self._persist_path = persist_path
        self._collection_name = collection_name

        try:
            self.chroma_client = chromadb.PersistentClient(path=persist_path)
            self.collection = self.chroma_client.get_or_create_collection(
                name=collection_name,
                metadata={"hnsw:space": "cosine"}
            )
            logger.info(
                "chroma_initialized",
                path=persist_path,
                collection=collection_name,
                count=self.collection.count()
            )
        except Exception as e:
            logger.error("chroma_init_failed", error=str(e))
            self.chroma_client = None
            self.collection = None

    @property
    def is_available(self) -> bool:
        """Check if ChromaDB is properly initialized."""
        return self.collection is not None

    def embed(self, incident: Dict[str, Any]) -> bool:
        """
        Store a resolved incident in vector memory.

        Creates a composite document from hypothesis, stack trace summary,
        and suggested fix. Uses incident_id as document ID for upsert semantics.

        Args:
            incident: Dict containing at minimum:
                - id: Incident UUID
                - hypothesis: Root cause hypothesis text
                - stack_trace_summary: Abbreviated stack trace
                - suggested_fix: Description of the applied fix
                - severity: P0-P3
                - root_cause_cat: Root cause category
                - pr_url: GitHub PR URL (optional)

        Returns:
            True if stored successfully, False otherwise
        """
        if not self.is_available:
            logger.warning("chroma_unavailable", action="embed_skipped")
            return False

        try:
            document = " | ".join([
                incident.get("hypothesis", ""),
                incident.get("stack_trace_summary", ""),
                incident.get("suggested_fix", "")
            ])

            metadata = {
                "incident_id": incident["id"],
                "severity": incident.get("severity", "P3"),
                "root_cause_category": incident.get("root_cause_cat", "unknown"),
                "date": str(date.today()),
                "pr_url": incident.get("pr_url", ""),
                "signal_type": incident.get("signal_type", ""),
            }

            self.collection.upsert(
                documents=[document],
                metadatas=[metadata],
                ids=[incident["id"]]
            )

            count = self.collection.count()
            logger.info(
                "incident_embedded",
                incident_id=incident["id"],
                collection_size=count
            )
            return True

        except Exception as e:
            logger.error(
                "embed_failed",
                incident_id=incident.get("id", "unknown"),
                error=str(e)
            )
            return False

    def search(self, query: str, top_k: int = 2) -> List[Dict[str, Any]]:
        """
        Find similar past incidents by semantic similarity.

        Args:
            query: Search query text (typically stack trace summary or error message)
            top_k: Maximum number of similar incidents to return

        Returns:
            List of dicts with keys: document, metadata, distance.
            Empty list if collection is empty or unavailable.
        """
        if not self.is_available:
            logger.warning("chroma_unavailable", action="search_skipped")
            return []

        try:
            current_count = self.collection.count()
            if current_count == 0:
                logger.info("chroma_empty", action="search_returned_empty")
                return []

            n_results = min(top_k, current_count)

            results = self.collection.query(
                query_texts=[query],
                n_results=n_results,
                include=["documents", "metadatas", "distances"]
            )

            if not results or not results.get("documents") or not results["documents"][0]:
                return []

            formatted = []
            for i, doc in enumerate(results["documents"][0]):
                entry = {
                    "document": doc,
                    "metadata": results["metadatas"][0][i] if results["metadatas"] else {},
                    "distance": results["distances"][0][i] if results["distances"] else 1.0,
                    "similarity": 1.0 - (results["distances"][0][i] if results["distances"] else 1.0)
                }
                formatted.append(entry)

            logger.info(
                "memory_search_complete",
                query_length=len(query),
                results_found=len(formatted),
                top_similarity=formatted[0]["similarity"] if formatted else 0.0
            )

            return formatted

        except Exception as e:
            logger.error("search_failed", error=str(e))
            return []

    def get_collection_size(self) -> int:
        """
        Get the current number of documents in the collection.

        Returns:
            Document count, or 0 if unavailable
        """
        if not self.is_available:
            return 0
        try:
            return self.collection.count()
        except Exception:
            return 0

    def delete_incident(self, incident_id: str) -> bool:
        """
        Remove an incident embedding from the collection.

        Args:
            incident_id: UUID of the incident to remove

        Returns:
            True if deletion succeeded, False otherwise
        """
        if not self.is_available:
            return False
        try:
            self.collection.delete(ids=[incident_id])
            logger.info("incident_deleted_from_memory", incident_id=incident_id)
            return True
        except Exception as e:
            logger.error("delete_failed", incident_id=incident_id, error=str(e))
            return False
