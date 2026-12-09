"""The LinkedIn worker: a separate process that owns every browser.

Run with ``uvicorn app.linkedin.worker.app:app --port 8100``. The API never opens
LinkedIn itself; it calls this worker, so every action passes through the same
browser-slot limit, delays and per-account identity.
"""
