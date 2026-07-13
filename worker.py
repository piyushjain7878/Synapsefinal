"""RQ worker entrypoint for background document indexing (production).

Run alongside the web server when QUEUE_BACKEND=rq:

    REDIS_URL=redis://localhost:6379 QUEUE_BACKEND=rq python worker.py

It consumes jobs enqueued by jobs.enqueue_index (documents.index_document).
Not needed for the default thread backend.
"""
import os
import logging

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

if __name__ == "__main__":
    from redis import Redis
    from rq import Queue, Worker

    redis_url = os.environ["REDIS_URL"]
    queue_name = os.getenv("QUEUE_NAME", "synapse")
    conn = Redis.from_url(redis_url)
    worker = Worker([Queue(queue_name, connection=conn)], connection=conn)
    print(f"--- Synapse worker listening on queue '{queue_name}' ---")
    worker.work(with_scheduler=True)
