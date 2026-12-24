"""Keeps Python's full garbage collection off the start-up heap.

A full collection walks every tracked object while holding the GIL. Imports alone leave 130–320 thousand of them, alive
until the process ends. The host pages idle guest memory out, so a collection after a quiet spell waits for that heap to
come back: 1.3–2.3 s in demo's processes after 44 hours, 0.1–0.2 s for the next one (2026-12-24)."""

import gc


def freeze_startup_heap() -> None:
    """Call once, when start-up is done and before the first request or job: collects what start-up left behind, then
    moves the survivors where no later collection looks. Objects made afterwards are collected as usual."""
    gc.collect()
    gc.freeze()
