"""
Core configuration for the Knowledge Service.
All paths, tunable thresholds, and feature flags live here.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Merged app layout:
# <repo_root>/RAG&Agents/knowledge_app/core/config.py
# parents[0] = core/
# parents[1] = knowledge_app/
# parents[2] = RAG&Agents/
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_MINISTRIES_DIR = _PROJECT_ROOT / "data" / "ministries"
_DEFAULT_NORMALIZED_DIR = _PROJECT_ROOT / "data" / "normalized"
_DEFAULT_CHUNK_DIR = _PROJECT_ROOT / "data" / "chunks"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="KNOWLEDGE_",
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # Service identity
    # ------------------------------------------------------------------
    service_name: str = "knowledge-engine-service"
    debug: bool = False

    # ------------------------------------------------------------------
    # Data paths
    # ------------------------------------------------------------------
    ministries_data_dir: Path = Field(
        default=_DEFAULT_MINISTRIES_DIR,
        description="Root folder that contains one sub-folder per ministry.",
    )
    normalized_data_dir: Path = Field(
        default=_DEFAULT_NORMALIZED_DIR,
        description="Root folder where normalized JSON outputs are stored (one sub-folder per ministry).",
    )
    chunk_data_dir: Path = Field(
        default=_DEFAULT_CHUNK_DIR,
        description="Root folder where chunked JSON outputs are stored (one sub-folder per ministry).",
    )

    # ------------------------------------------------------------------
    # Normalization Engine
    # ------------------------------------------------------------------
    max_chars_per_document: int = 500_000
    min_clean_chars: int = 50

    # ------------------------------------------------------------------
    # Chunking Engine (Module 5)
    # ------------------------------------------------------------------
    chunk_max_tokens: int = 512          # max tokens per chunk
    chunk_overlap_tokens: int = 75       # tokens prepended from previous chunk
    chunk_min_tokens: int = 30           # micro-chunks below this merge into previous
    chunk_semantic_threshold: float = 0.35  # cosine similarity drop triggers a split
    chunk_semantic_window: int = 2       # sentences to average on each side for smoothing
    chars_per_token: float = 3.5         # fallback when tiktoken not available
    semantic_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

    # ------------------------------------------------------------------
    # Embedding / Vector DB  (wired in Module 6)
    # ------------------------------------------------------------------
    vertex_embedding_model: str = "gemini-embedding-001"
    vertex_embedding_batch_size: int = 5
    vertex_index_endpoint: str = ""          # Vertex AI Vector Search endpoint
    vertex_deployed_index_id: str = ""       # deployed index ID
    vector_db_collection: str = "knowledge_chunks"

    # ------------------------------------------------------------------
    # Google Cloud
    # ------------------------------------------------------------------
    google_project_id: str = "government-tower-a"
    google_location: str = "us-central1"
    google_credentials_path: str = ""        # empty = use Application Default Credentials
    # Google AI Studio API key (free tier, no billing needed).
    # When set, the embedding engine uses generativelanguage.googleapis.com
    # instead of Vertex AI.  Get a free key at https://aistudio.google.com/apikey
    google_api_key: str = ""

    # ------------------------------------------------------------------
    # Firestore (Module 4 — Versioning  |  Module 6 — Embedding)
    # ------------------------------------------------------------------
    firestore_versions_collection: str = "document_versions"
    firestore_sources_collection: str = "monitored_sources"
    firestore_chunks_collection: str = "knowledge_chunks"

    # ------------------------------------------------------------------
    # Search (Module 7 — Retrieval)
    # ------------------------------------------------------------------
    search_top_k: int = 10             # default number of results returned


# Singleton instance imported everywhere else in the service
settings = Settings()
