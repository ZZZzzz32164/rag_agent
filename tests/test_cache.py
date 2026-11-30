# -*- coding: utf-8 -*-
"""缓存层测试：内存命中/过期/LRU 淘汰；Redis 不可用时降级内存。"""
import time

from src.cache import MemoryCache, build_cache


def test_memory_hit_and_miss():
    mc = MemoryCache(ttl=60, max_size=3)
    mc.put(("q1", 3), {"answer": "a"})
    assert mc.get(("q1", 3)) == {"answer": "a"}
    assert mc.get(("missing", 3)) is None


def test_memory_expire():
    short = MemoryCache(ttl=0.2, max_size=3)
    short.put(("q2", 3), {"answer": "b"})
    time.sleep(0.25)
    assert short.get(("q2", 3)) is None


def test_memory_lru_evict():
    mc = MemoryCache(ttl=60, max_size=3)
    mc.put(("q1", 3), {"answer": "a"})
    mc.put(("q2", 3), {"answer": "b"})
    mc.put(("q3", 3), {"answer": "c"})
    # q1 最久未用，写入第 4 条应淘汰它
    mc.put(("q4", 3), {"answer": "d"})
    assert len(mc) == 3
    assert mc.get(("q1", 3)) is None
    assert mc.get(("q4", 3)) == {"answer": "d"}


def test_redis_fallback_to_memory(monkeypatch):
    monkeypatch.setenv("RAG_CACHE_BACKEND", "redis")
    monkeypatch.setenv("RAG_REDIS_URL", "redis://127.0.0.1:6379/0")
    cache, degraded = build_cache()
    assert degraded is True
    assert cache.name == "memory"
    cache.put(("q9", 3), {"answer": "z"})
    assert cache.get(("q9", 3)) == {"answer": "z"}
