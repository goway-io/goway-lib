import asyncio
import gc
import weakref

import pytest

from goway_lib.heap import freeze_startup_heap
from goway_lib.worker import run_worker


class Node:
    pass


@pytest.fixture(autouse=True)
def thaw():
    yield
    gc.unfreeze()


def test_the_startup_heap_leaves_the_collectors_sight():
    kept = Node()
    freeze_startup_heap()

    assert gc.get_freeze_count() > 0
    assert not any(item is kept for item in gc.get_objects())


def test_a_cycle_made_after_the_freeze_is_still_collected():
    freeze_startup_heap()
    node = Node()
    node.itself = node
    gone = weakref.ref(node)
    del node
    gc.collect()

    assert gone() is None


def test_a_worker_freezes_its_heap_before_its_work_starts():
    seen = []

    async def main() -> None:
        seen.append(gc.get_freeze_count())
        await asyncio.sleep(0)

    run_worker(main)
    assert seen[0] > 0
