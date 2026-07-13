"""Background job dispatch — decouples slow work (PDF parsing/indexing) from
the request cycle.

    QUEUE_BACKEND=thread   (default) — run in a daemon thread in-process.
    QUEUE_BACKEND=rq                 — enqueue to Redis; a separate worker
                                       process (see worker.py) executes it.

The thread backend is fine for a single node; RQ is the horizontal-scale path
where a server restart or multiple instances must not drop/duplicate jobs.
"""
import os
import logging
import threading

logger = logging.getLogger("synapse.jobs")

QUEUE_BACKEND = os.getenv("QUEUE_BACKEND", "thread").lower()
QUEUE_NAME = os.getenv("QUEUE_NAME", "synapse")

_queue = None


def _rq_queue():
    global _queue
    if _queue is None:
        from redis import Redis
        from rq import Queue
        _queue = Queue(QUEUE_NAME, connection=Redis.from_url(os.environ["REDIS_URL"]))
    return _queue


def enqueue_index(user_id: str, doc_id: str, key: str, kind: str):
    """Schedule document parsing + indexing."""
    if QUEUE_BACKEND == "rq":
        # Reference by dotted path so the worker imports it lazily.
        _rq_queue().enqueue("documents.index_document", user_id, doc_id, key, kind, job_timeout=600)
        logger.info(f"Enqueued indexing job for doc {doc_id} (rq)")
        return
    # Default: run off the request thread so upload responds immediately.
    import documents
    threading.Thread(
        target=documents.index_document,
        args=(user_id, doc_id, key, kind),
        name=f"index-{doc_id[:8]}",
        daemon=True,
    ).start()
