# -*- coding: utf-8 -*-
"""ORM 持久化测试：问答落库读回、文档/切块/反馈关联。"""
from src.db import Chunk, Document, Feedback, QaLog, get_session, init_db
from src import stats


def test_qa_log_write_and_recent():
    init_db()
    stats.record("rid-t1", "测试问题", "回答内容", 12.3, False, "bge", 2, False)
    rows = stats.recent(10)
    assert rows, "recent 应返回记录"
    latest = rows[0]
    assert latest["rid"] == "rid-t1"
    assert latest["refused"] is False
    assert latest["cache_hit"] is False
    assert latest["hits"] == 2


def test_document_chunk_feedback_relation():
    doc_id = None
    with get_session() as s:
        doc = Document(source="x.md", title="X 文档")
        s.add(doc)
        s.flush()
        doc_id = doc.id
        s.add(Chunk(document_id=doc.id, chunk_index=0, heading="标题",
                    text="正文片段", embedder="bge"))
        log = QaLog(rid="r2", ts=1.0, question="问题", answer_len=1,
                    latency_ms=1.0, refused=False, backend="bge",
                    hits=1, cache_hit=False)
        s.add(log)
        s.flush()
        s.add(Feedback(qa_log_id=log.id, score=5, comment="回答准确"))
        s.commit()

    with get_session() as s:
        log = s.query(QaLog).filter_by(rid="r2").one()
        assert log.feedback[0].score == 5
        chunk = s.query(Chunk).filter_by(document_id=doc_id).one()
        assert chunk.heading == "标题"
