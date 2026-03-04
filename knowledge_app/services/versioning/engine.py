"""
Versioning Engine  (Module 4 of the Knowledge Engine Service)
â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
Tracks every document's content hash in Google Cloud Firestore.
Before chunking, M4 checks whether a document is NEW, CHANGED, or UNCHANGED.
UNCHANGED documents skip re-chunking entirely â€” saving time and cost.

Firestore structure
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
document_versions/                       â† settings.firestore_versions_collection
  <doc_id>/                              â† latest state for this document
    content_hash, version_number, ...
    history/                             â† subcollection â€” one doc per version
      1/  {content_hash, normalized_at, ...}
      2/  {content_hash, normalized_at, ...}

Graceful degradation
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
If google_project_id is empty in config, or if the Firestore client fails to
initialise (e.g. no credentials), the engine logs a warning and falls back to
returning VersionStatus.NEW for every document.  The pipeline continues without
interruption â€” versioning just acts as a no-op.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime
from typing import TYPE_CHECKING

from knowledge_app.core.config import settings
from knowledge_app.models.document import NormalizedDocument, VersionRecord, VersionStatus

if TYPE_CHECKING:
    from google.cloud import firestore as _fs

logger = logging.getLogger(__name__)


def _compute_hash(text: str) -> str:
    """SHA-256 hex digest of the document's clean text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class VersioningEngine:
    """
    Module 4 â€” document versioning backed by Google Cloud Firestore.

    Usage
    -----
    versioner = VersioningEngine()

    status = versioner.check(doc)        # VersionStatus.NEW / CHANGED / UNCHANGED
    if status != VersionStatus.UNCHANGED:
        record = versioner.record(doc, status)   # write to Firestore
    """

    def __init__(self) -> None:
        self._db: "_fs.Client | None" = None
        self._online: bool = False
        self._init_client()

    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # Initialisation
    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _init_client(self) -> None:
        """Lazy-initialise the Firestore client.  Logs a warning on failure."""
        if not settings.google_project_id:
            logger.warning(
                "[M4] google_project_id not set in config â€” versioning running in"
                " offline mode (all documents will be treated as NEW)."
            )
            return

        try:
            from google.cloud import firestore
            from google.oauth2 import service_account

            if settings.google_credentials_path:
                creds = service_account.Credentials.from_service_account_file(
                    settings.google_credentials_path
                )
                self._db = firestore.Client(
                    project=settings.google_project_id, credentials=creds
                )
            else:
                # Use Application Default Credentials
                self._db = firestore.Client(project=settings.google_project_id)

            self._online = True
            logger.info(
                "[M4] Firestore client initialised â€” project=%s  collection=%s",
                settings.google_project_id,
                settings.firestore_versions_collection,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[M4] Firestore client failed to initialise (%s) â€” running in offline mode.",
                exc,
            )

    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # Public API
    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def check(self, doc: NormalizedDocument) -> VersionStatus:
        """
        Compute the content hash of *doc* and compare with the Firestore record.

        Returns
        -------
        VersionStatus.NEW       â€” document never seen before
        VersionStatus.CHANGED   â€” hash differs from the stored version
        VersionStatus.UNCHANGED â€” hash is identical; skip re-chunking
        """
        if not self._online or self._db is None:
            return VersionStatus.NEW

        content_hash = _compute_hash(doc.full_clean_text)

        try:
            ref = self._db.collection(settings.firestore_versions_collection).document(doc.doc_id)
            snap = ref.get()
            if not snap.exists:
                return VersionStatus.NEW
            stored_hash = snap.to_dict().get("content_hash", "")
            return VersionStatus.UNCHANGED if stored_hash == content_hash else VersionStatus.CHANGED
        except Exception as exc:  # noqa: BLE001
            logger.warning("[M4] check() failed for %s (%s) â€” treating as NEW.", doc.doc_id, exc)
            return VersionStatus.NEW

    def record(self, doc: NormalizedDocument, status: VersionStatus) -> VersionRecord:
        """
        Write or update the Firestore version record for *doc*.

        - NEW      â†’ version_number = 1
        - CHANGED  â†’ version_number = previous + 1
        Also saves a snapshot in the ``history/`` subcollection.

        Always returns a VersionRecord even when offline (no Firestore write).
        """
        content_hash = _compute_hash(doc.full_clean_text)
        now = datetime.utcnow()

        previous_hash: str | None = None
        previous_version: int | None = None
        new_version = 1

        if self._online and self._db is not None:
            try:
                ref = self._db.collection(settings.firestore_versions_collection).document(doc.doc_id)
                snap = ref.get()
                if snap.exists:
                    data = snap.to_dict()
                    previous_hash = data.get("content_hash")
                    previous_version = data.get("version_number", 1)
                    new_version = previous_version + 1 if status == VersionStatus.CHANGED else 1

                record_data = {
                    "doc_id": doc.doc_id,
                    "source_path": doc.source_path,
                    "ministry": doc.ministry,
                    "ministry_slug": doc.ministry_slug,
                    "content_hash": content_hash,
                    "version_number": new_version,
                    "status": status.value,
                    "normalized_at": now.isoformat(),
                    "previous_content_hash": previous_hash,
                    "previous_version_number": previous_version,
                }

                # Update the main document (latest state)
                ref.set(record_data)

                # Write an immutable snapshot to history subcollection
                ref.collection("history").document(str(new_version)).set(record_data)

                logger.info(
                    "[M4] Recorded %s â€” doc_id=%s  version=%d",
                    status.value,
                    doc.doc_id,
                    new_version,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[M4] record() failed for %s (%s) â€” skipping Firestore write.", doc.doc_id, exc)

        return VersionRecord(
            doc_id=doc.doc_id,
            source_path=doc.source_path,
            ministry=doc.ministry,
            ministry_slug=doc.ministry_slug,
            content_hash=content_hash,
            version_number=new_version,
            status=status,
            normalized_at=now,
            previous_content_hash=previous_hash,
            previous_version_number=previous_version,
        )

    def get_history(self, doc_id: str) -> list[VersionRecord]:
        """
        Return all historical version records for *doc_id*, sorted oldest first.
        Returns an empty list when offline or if the document has never been recorded.
        """
        if not self._online or self._db is None:
            return []

        try:
            history_ref = (
                self._db
                .collection(settings.firestore_versions_collection)
                .document(doc_id)
                .collection("history")
            )
            records: list[VersionRecord] = []
            for snap in history_ref.stream():
                data = snap.to_dict()
                records.append(
                    VersionRecord(
                        doc_id=data["doc_id"],
                        source_path=data["source_path"],
                        ministry=data["ministry"],
                        ministry_slug=data["ministry_slug"],
                        content_hash=data["content_hash"],
                        version_number=data["version_number"],
                        status=VersionStatus(data["status"]),
                        normalized_at=datetime.fromisoformat(data["normalized_at"]),
                        previous_content_hash=data.get("previous_content_hash"),
                        previous_version_number=data.get("previous_version_number"),
                    )
                )
            return sorted(records, key=lambda r: r.version_number)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[M4] get_history() failed for %s (%s).", doc_id, exc)
            return []

    def ping(self) -> bool:
        """Return True if Firestore is reachable.  Used by /health."""
        if not self._online or self._db is None:
            return False
        try:
            # Lightweight read â€” collection reference only, no document I/O
            self._db.collection(settings.firestore_versions_collection).limit(1).get()
            return True
        except Exception:  # noqa: BLE001
            return False

