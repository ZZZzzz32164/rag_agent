# -*- coding: utf-8 -*-
"""问答缓存层：可插拔后端，内存 LRU/TTL 为默认，Redis 可选，连不上自动降级。

为什么抽一层：
    现有缓存是进程内 OrderedDict，单进程演示够用；要横向扩展就得换外部缓存。
    把存取抽象成 ``CacheBackend`` 接口，内存实现与 Redis 实现可互换，
    业务接口（api.py）只面对 get/put，不关心后端。

后端选择（环境变量）：
    RAG_CACHE_BACKEND  memory（默认）| redis
    RAG_REDIS_URL      redis://localhost:6379/0
    RAG_CACHE_TTL      缓存有效期秒数，默认 3600
    RAG_CACHE_MAX      内存缓存最大条数，默认 500（仅内存后端生效）

降级口径：
    选了 redis 但连不上 / 驱动缺失时，不报错、不影响主流程，
    退回内存缓存，并在 /metrics 里标 ``cache_degraded=true``。
"""
import json
import logging
import os
import threading
import time
from collections import OrderedDict

log = logging.getLogger("rag-cache")


class CacheBackend(object):
    """缓存接口：get 返回值或 None；put 写入；len 返回条目数。"""

    name = "base"

    def get(self, key):
        raise NotImplementedError

    def put(self, key, value, ttl=None):
        raise NotImplementedError

    def __len__(self):
        raise NotImplementedError


class MemoryCache(CacheBackend):
    """进程内 LRU + TTL。线程安全；命中刷新位置，超容量淘汰最久未用。"""

    name = "memory"

    def __init__(self, ttl=3600.0, max_size=500):
        self.ttl = float(ttl)
        self.max_size = int(max_size)
        self._d = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key):
        now = time.time()
        with self._lock:
            item = self._d.get(key)
            if item and item[0] > now:
                self._d.move_to_end(key)
                return item[1]
            if item:
                self._d.pop(key, None)
        return None

    def put(self, key, value, ttl=None):
        ttl = self.ttl if ttl is None else float(ttl)
        if ttl <= 0:
            return
        with self._lock:
            while len(self._d) >= self.max_size:
                self._d.popitem(last=False)
            self._d[key] = (time.time() + ttl, value)

    def __len__(self):
        return len(self._d)


class RedisCache(CacheBackend):
    """Redis 后端：值走 JSON 序列化；key 由问题 + top_k 派生。"""

    name = "redis"

    def __init__(self, url, ttl=3600.0, max_size=500):
        import redis  # 延迟导入：没装 redis-py 时工厂能降级到内存

        self._r = redis.Redis.from_url(
            url, socket_timeout=2, socket_connect_timeout=2)
        self.ttl = float(ttl)
        self.max_size = int(max_size)

    @staticmethod
    def _key(key):
        return "rag:cache:" + json.dumps(key, ensure_ascii=False, sort_keys=True)

    def get(self, key):
        raw = self._r.get(self._key(key))
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return None

    def put(self, key, value, ttl=None):
        self._r.set(self._key(key),
                    json.dumps(value, ensure_ascii=False),
                    ex=int(self.ttl if ttl is None else ttl))

    def __len__(self):
        try:
            return int(self._r.dbsize())
        except Exception:  # noqa: BLE001
            return 0


def build_cache():
    """返回 ``(cache, degraded)``；degraded=True 表示 Redis 不可用、已退回内存。"""
    backend = os.environ.get("RAG_CACHE_BACKEND", "memory").lower()
    ttl = os.environ.get("RAG_CACHE_TTL", "3600")
    max_size = os.environ.get("RAG_CACHE_MAX", "500")

    if backend == "redis":
        try:
            return RedisCache(os.environ.get("RAG_REDIS_URL", "redis://localhost:6379/0"),
                              ttl, max_size), False
        except Exception as exc:  # noqa: BLE001
            log.warning("Redis 不可用，降级内存缓存：%s", exc)
            return MemoryCache(ttl, max_size), True
    return MemoryCache(ttl, max_size), False
