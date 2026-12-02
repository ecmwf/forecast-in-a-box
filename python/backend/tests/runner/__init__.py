"""Standalone scenario runner for the backend service tests (and, potentially, the largeE2E suite).

The core modules (`spec`, `waits`, `http`, `context`, `executor`, `report`, `discovery`) depend only on the
standard library and `httpx`. Modules that need more (`supervisor`, `notifications`, `fake_registry`) are
imported only by those who use them.
"""
