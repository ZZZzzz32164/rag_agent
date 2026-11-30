# -*- coding: utf-8 -*-
"""FastAPI 接口测试：健康检查、入参校验、问答缓存命中、拒答、指标。"""


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["backend"] == "bge"
    assert body["chunks"] == 1
    assert "threshold" in body


def test_ask_validation_empty_question(client):
    r = client.post("/ask", json={"question": "", "top_k": 3})
    assert r.status_code == 422


def test_ask_validation_top_k_out_of_range(client):
    r = client.post("/ask", json={"question": "q", "top_k": 99})
    assert r.status_code == 422
    r = client.post("/ask", json={"question": "q", "top_k": 0})
    assert r.status_code == 422


def test_ask_first_then_cache_hit(client):
    r1 = client.post("/ask", json={"question": "怎么调用接口", "top_k": 3})
    assert r1.status_code == 200
    assert r1.json()["cached"] is False

    r2 = client.post("/ask", json={"question": "怎么调用接口", "top_k": 3})
    body = r2.json()
    assert body["cached"] is True
    assert body["answer"] == r1.json()["answer"]


def test_refused_answer(client):
    r = client.post("/ask", json={"question": "资料里没有拒答相关内容", "top_k": 3})
    body = r.json()
    assert body["refused"] is True
    assert body["hits"] == []


def test_metrics_expose_cache_backend(client):
    r = client.get("/metrics")
    assert r.status_code == 200
    body = r.json()
    assert "cache_backend" in body
    assert "cache_degraded" in body
    assert "cache_entries" in body


def test_logs_endpoint(client):
    client.post("/ask", json={"question": "日志接口问题", "top_k": 3})
    r = client.get("/logs", params={"n": 5})
    assert r.status_code == 200
    assert isinstance(r.json()["rows"], list)
