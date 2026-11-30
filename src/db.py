# -*- coding: utf-8 -*-
"""持久化层：SQLAlchemy 2.0 ORM。

DSN 由环境变量 ``RAG_DATABASE_URL`` 决定，默认 SQLite（``data/qa_log.db``）；
切 PostgreSQL / MySQL 只改 DSN，模型与查询代码不动。

表设计：
    documents  知识库源文档（一篇文档一行，source 为相对路径，唯一）
    chunks    切块（归属文档，保留标题、正文、切块序号、向量化后端）
    qa_log    每次问答的落库记录（与旧版裸 sqlite3 表结构兼容，可直接续用旧库）
    feedback  对某条问答的点赞/点踩或文字反馈（可选，演示评论用）
"""
import os
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import (Boolean, DateTime, Float, ForeignKey, Integer, String,
                        Text, create_engine, event)
from sqlalchemy.orm import (DeclarativeBase, Mapped, mapped_column,
                            relationship, sessionmaker)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _default_sqlite_url() -> str:
    db_path = os.path.join(ROOT, "data", "qa_log.db")
    # SQLite URL 用正斜杠，Windows 路径反斜杠要替换掉
    return "sqlite:///" + db_path.replace("\\", "/")


DATABASE_URL = os.environ.get("RAG_DATABASE_URL", _default_sqlite_url())

_engine = None
_SessionFactory = None


class Base(DeclarativeBase):
    pass


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(512), unique=True, index=True)
    title: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))

    chunks: Mapped[List["Chunk"]] = relationship(back_populates="document")


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, default=0)
    heading: Mapped[str] = mapped_column(String(512), default="")
    text: Mapped[str] = mapped_column(Text)
    embedder: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))

    document: Mapped[Document] = relationship(back_populates="chunks")


class QaLog(Base):
    """问答记录。列名与旧版裸 sqlite3 的 qa_log 表保持一致，旧库可直接续用。"""

    __tablename__ = "qa_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    rid: Mapped[str] = mapped_column(String(32), index=True)
    ts: Mapped[float] = mapped_column(Float, index=True)
    question: Mapped[str] = mapped_column(String(500))
    answer_len: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    refused: Mapped[bool] = mapped_column(Boolean, default=False)
    backend: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    hits: Mapped[int] = mapped_column(Integer, default=0)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False)

    feedback: Mapped[List["Feedback"]] = relationship(back_populates="qa_log")


class Feedback(Base):
    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(primary_key=True)
    qa_log_id: Mapped[int] = mapped_column(ForeignKey("qa_log.id"), index=True)
    score: Mapped[int] = mapped_column(Integer)  # 1=踩, 5=赞，预留区间
    comment: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))

    qa_log: Mapped[QaLog] = relationship(back_populates="feedback")


def _init_engine():
    global _engine, _SessionFactory
    if _engine is None:
        connect_args = {}
        if DATABASE_URL.startswith("sqlite"):
            connect_args["check_same_thread"] = False
        _engine = create_engine(DATABASE_URL, connect_args=connect_args, future=True)
        if DATABASE_URL.startswith("sqlite"):
            @event.listens_for(_engine, "connect")
            def _set_wal(dbapi_conn, _record):  # noqa: ANN001
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.close()
        _SessionFactory = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def init_db() -> None:
    """建表（IF NOT EXISTS）。幂等，可在启动或首次写库时调用。"""
    engine = _init_engine()
    Base.metadata.create_all(engine)


def get_session():
    """返回一个新的 ORM 会话；用法：``with get_session() as s: ...``。"""
    _init_engine()
    return _SessionFactory()


def display_url() -> str:
    """给 /metrics、/logs 展示用：非 SQLite 的 DSN 抹掉口令，避免泄露。"""
    if DATABASE_URL.startswith("sqlite"):
        return DATABASE_URL
    # postgresql+psycopg://user:pass@host/db -> 去掉 :pass
    scheme, rest = DATABASE_URL.split("://", 1)
    if "@" in rest:
        _auth, host = rest.split("@", 1)
        if ":" in _auth:
            _user, _ = _auth.split(":", 1)
            _auth = _user + ":***"
        return scheme + "://" + _auth + "@" + host
    return scheme + "://" + rest
