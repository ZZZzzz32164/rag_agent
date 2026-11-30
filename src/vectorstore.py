# -*- coding: utf-8 -*-
"""向量存储适配器：统一检索接口，numpy 自建索引与 FAISS 可互换。

设计目的：
    现有检索用 numpy 矩阵做余弦近邻；面试/生产里更常见 FAISS / Chroma 这类向量库。
    这里把「向量入库 -> 近邻检索 -> 落盘/读回」抽成 ``VectorStore`` 接口，
    上层 Index 只面对接口，换后端不改检索与混合召回逻辑。

实现：
    NumpyVectorStore  现有行为：内存矩阵 + 点积（嵌入已 L2 归一化，点积即余弦）。
    FaissVectorStore  FAISS IndexFlatIP，等价近邻，序列化走 faiss.write_index。

注意：
    嵌入向量在 embedder 侧已归一化，两个后端都不要再做归一化，避免重复缩放。
"""
import os
from abc import ABC, abstractmethod

import numpy as np


class VectorStore(ABC):
    name = "base"

    @abstractmethod
    def add(self, vectors: np.ndarray, chunks: list) -> None:
        """入库向量与对应切块。"""

    @abstractmethod
    def search(self, query: np.ndarray, top_k: int) -> list:
        """返回 ``[(chunk_index, score), ...]``，按分数从高到低。"""

    def score_all(self, query: np.ndarray) -> np.ndarray:
        """返回与 chunks 下标对齐的全量分数数组；后端不支持时抛 NotImplementedError。"""
        raise NotImplementedError

    @abstractmethod
    def save(self, path: str) -> None:
        """把索引写到目录 path。"""

    @classmethod
    @abstractmethod
    def load(cls, path: str, chunks: list) -> "VectorStore":
        """从目录 path 读回索引，切块由上层传入。"""


class NumpyVectorStore(VectorStore):
    """内存矩阵检索（与旧版 index.py 行为一致）。"""

    name = "numpy"

    def __init__(self, vectors: np.ndarray = None, chunks: list = None):
        self.vectors = vectors
        self.chunks = chunks or []

    def add(self, vectors, chunks):
        self.vectors = vectors
        self.chunks = chunks

    def score_all(self, query):
        return self.vectors.dot(query)

    def search(self, query, top_k):
        scores = self.score_all(query)
        order = np.argsort(-scores)[:top_k]
        return [(int(i), float(scores[int(i)])) for i in order]

    def save(self, path):
        os.makedirs(path, exist_ok=True)
        np.save(os.path.join(path, "vectors.npy"), self.vectors)

    @classmethod
    def load(cls, path, chunks):
        vectors = np.load(os.path.join(path, "vectors.npy"))
        return cls(vectors, chunks)


class FaissVectorStore(VectorStore):
    """FAISS 平面索引（IndexFlatIP）；嵌入已归一化，内积即余弦相似度。"""

    name = "faiss"

    def __init__(self, index=None, chunks: list = None):
        self._index = index
        self.chunks = chunks or []

    def add(self, vectors, chunks):
        import faiss

        self.chunks = chunks
        dim = int(vectors.shape[1])
        self._index = faiss.IndexFlatIP(dim)
        self._index.add(np.ascontiguousarray(vectors.astype("float32")))

    def score_all(self, query):
        """FAISS 全量检索后按 chunk 下标还原对齐分数数组。"""
        q = np.ascontiguousarray(query.reshape(1, -1).astype("float32"))
        n = len(self.chunks)
        scores, ids = self._index.search(q, n)
        out = np.full(n, -1e9, dtype="float32")
        for i, s in zip(ids[0], scores[0]):
            if i >= 0:
                out[int(i)] = float(s)
        return out

    def search(self, query, top_k):
        scores = self.score_all(query)
        order = np.argsort(-scores)[:top_k]
        return [(int(i), float(scores[int(i)])) for i in order]

    def save(self, path):
        import faiss

        os.makedirs(path, exist_ok=True)
        faiss.write_index(self._index, os.path.join(path, "vectors.faiss"))

    @classmethod
    def load(cls, path, chunks):
        import faiss

        index = faiss.read_index(os.path.join(path, "vectors.faiss"))
        return cls(index, chunks)


def build_store(kind: str, vectors: np.ndarray = None, chunks: list = None) -> VectorStore:
    """按名字构造后端；kind: numpy | faiss。"""
    kind = (kind or "numpy").lower()
    if kind == "numpy":
        return NumpyVectorStore(vectors, chunks)
    if kind == "faiss":
        store = FaissVectorStore()
        if vectors is not None:
            store.add(vectors, chunks)
        return store
    raise ValueError("未知向量库: %s（支持 numpy / faiss）" % kind)
