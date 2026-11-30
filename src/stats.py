# -*- coding: utf-8 -*-
"""运行时可观测性：请求指标（内存）+ 问答日志（SQLAlchemy 落库）。

为什么要有这个文件：
    接口能跑不等于能上线。上线之后要回答三个问题 ——
    "现在多少 QPS""慢在哪""拒答率是多少"。
    这里用最小的代码把三件事做完：内存里滚动统计（/metrics 直接读）、
    每次问答写一条日志到数据库（默认 SQLite，零依赖单机可跑；
    线上换 PostgreSQL/MySQL 只改 RAG_DATABASE_URL）。

设计取舍：
    - 不引 Prometheus 客户端：本项目只有一个进程一个接口，内存直方图够用，
      多一个依赖就多一层部署失败的可能。
    - 持久化走 SQLAlchemy ORM：模型集中在 src/db.py，字段可扩展（反馈表等），
      换库只改 DSN；写一行日志约 0.1ms，相比一次 LLM 调用（秒级）可以忽略。
    - 统计与日志都在后台线程之外同步写；真要做高并发再换队列。
"""
import os
import threading
import time
from collections import Counter, deque

from sqlalchemy import select

from .db import DATABASE_URL, QaLog, display_url, get_session, init_db

WINDOW = int(os.environ.get("QA_METRICS_WINDOW", "200"))  # 滚动窗口大小

# 兼容旧引用：api.py 的 /logs 仍读 stats.DB_PATH
DB_PATH = DATABASE_URL

_lock = threading.Lock()
_lat = deque(maxlen=WINDOW)          # 最近 N 次耗时（ms）
_total = 0                            # 累计请求数
_refused = 0                          # 累计拒答数
_cache_hit = 0                        # 缓存命中数
_errors = 0
_top = Counter()                      # 高频问题
_paths = Counter()                    # 各路径次数
_started = time.time()

_db_ready = False
_db_lock = threading.Lock()


def _ensure_db() -> bool:
    """惰性建库建表；失败标记不可用，避免每次请求都重试。"""
    global _db_ready
    if _db_ready:
        return True
    with _db_lock:
        if not _db_ready:
            try:
                init_db()
                _db_ready = True
            except Exception:  # noqa: BLE001
                return False
    return True


def record(rid, question, answer, latency_ms, refused, backend, hits, cache_hit):
    """一次问答落一条；同时更新内存指标。任何异常都不能影响接口返回。"""
    global _total, _refused, _cache_hit
    with _lock:
        _total += 1
        if refused:
            _refused += 1
        if cache_hit:
            _cache_hit += 1
        _lat.append(float(latency_ms))
        _top[(question or "")[:40]] += 1
        _paths["/ask"] += 1

    if not _ensure_db():
        return
    try:
        with get_session() as s:
            s.add(QaLog(
                rid=rid,
                ts=time.time(),
                question=(question or "")[:200],
                answer_len=len(answer or ""),
                latency_ms=float(latency_ms),
                refused=bool(refused),
                backend=backend,
                hits=int(hits or 0),
                cache_hit=bool(cache_hit),
            ))
            s.commit()
    except Exception:  # noqa: BLE001
        pass


def record_path(path):
    with _lock:
        _paths[path] += 1


def record_error():
    global _errors
    with _lock:
        _errors += 1


def _pct(sorted_vals, q):
    if not sorted_vals:
        return 0.0
    i = min(len(sorted_vals) - 1, int(round((len(sorted_vals) - 1) * q)))
    return round(sorted_vals[i], 1)


def snapshot():
    """给 /metrics 用：返回可直接 JSON 化的字典。"""
    with _lock:
        vals = sorted(_lat)
        total, refused, hit, errors = _total, _refused, _cache_hit, _errors
        top = _top.most_common(5)
        paths = dict(_paths)
    uptime = time.time() - _started
    return {
        "uptime_s": round(uptime, 1),
        "requests": total,
        "errors": errors,
        "qps_avg": round(total / uptime, 2) if uptime > 0 else 0.0,
        "latency_ms": {
            "p50": _pct(vals, 0.50), "p90": _pct(vals, 0.90),
            "p95": _pct(vals, 0.95), "p99": _pct(vals, 0.99),
            "max": round(vals[-1], 1) if vals else 0.0,
            "samples": len(vals),
        },
        "refused": refused,
        "refused_rate": round(refused / total, 3) if total else 0.0,
        "cache_hits": hit,
        "cache_hit_rate": round(hit / total, 3) if total else 0.0,
        "top_questions": [{"q": q, "n": n} for q, n in top],
        "paths": paths,
        "db": display_url() if _db_ready else None,
    }


def recent(n=20):
    """最近的问答日志（演示 / 排查用）。"""
    if not _ensure_db():
        return []
    try:
        with get_session() as s:
            rows = s.execute(
                select(QaLog).order_by(QaLog.id.desc()).limit(int(n))
            ).scalars().all()
    except Exception:  # noqa: BLE001
        return []
    return [
        {"rid": r.rid, "ts": r.ts, "question": r.question,
         "latency_ms": round(r.latency_ms or 0, 1),
         "refused": bool(r.refused), "backend": r.backend,
         "hits": r.hits, "cache_hit": bool(r.cache_hit)}
        for r in rows
    ]
