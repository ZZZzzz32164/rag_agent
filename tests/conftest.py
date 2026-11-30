# -*- coding: utf-8 -*-
"""pytest 公共配置：临时 SQLite、假 Agent 注入（不加载真实模型/索引、不调 LLM）。"""
import os
import pathlib
import tempfile
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

_TMP = pathlib.Path(tempfile.gettempdir()) / "rag_pytest.db"
if _TMP.exists():
    _TMP.unlink()
os.environ["RAG_DATABASE_URL"] = "sqlite:///" + str(_TMP).replace("\\", "/")

import api  # noqa: E402


class FakeIndex(object):
    embedder = SimpleNamespace(name="bge")
    vectors = np.zeros((1, 512))
    chunks = [{"heading": "标题", "source": "a.md", "text": "正文"}]


class FakeAgent(object):
    """替身：只实现 /ask、/retrieve 用到的接口，避免下载模型与调大模型。"""

    def __init__(self):
        self.top_k = 3
        self.threshold = 0.55
        self.index = FakeIndex()

    def ask(self, question):
        if "拒答" in question:
            return {"answer": "资料中没有相关内容。", "hits": [],
                    "cited": {"valid": [], "invalid": [], "has_citation": False},
                    "refused": True}
        return {"answer": "依据资料回答[1]",
                "hits": [{"rank": 1, "score": 0.8, "heading": "标题",
                          "source": "a.md", "text": "正文"}],
                "cited": {"valid": [1], "invalid": [], "has_citation": True},
                "refused": False}

    def retrieve(self, question):
        return [{"rank": 1, "score": 0.8, "heading": "标题",
                 "source": "a.md", "text": "正文"}]


@pytest.fixture(autouse=True)
def _fake_agent(monkeypatch):
    monkeypatch.setattr(api, "_agent", FakeAgent())


@pytest.fixture()
def client():
    return TestClient(api.app)
