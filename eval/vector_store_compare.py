# -*- coding: utf-8 -*-
"""向量库后端对比：numpy 自建索引 vs FAISS，同一评估集跑 Hit@K / MRR / 平均延迟。

用途：
    换向量库不是为了换而换，要能回答「召回有没有掉、快了还是慢了」。
    本脚本在同一索引、同一评估题上分别跑 numpy 与 FAISS，输出对比 JSON，
    作为 README 与简历里「向量库选型对比」的证据。

用法：
    python -m eval.vector_store_compare --index data/index_docs --qa eval/qa_docs.jsonl --k 3

输出：
    eval/results/vector_store_compare.json
"""
import argparse
import io
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.index import Index  # noqa: E402
from src.vectorstore import FaissVectorStore, NumpyVectorStore  # noqa: E402


def load_qa(path):
    items = []
    with io.open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def eval_store(idx, qa, k):
    hit, rr_sum, latencies = 0, 0.0, []
    for item in qa:
        q, expect = item["q"], item["expect"]
        t0 = time.perf_counter()
        hits = idx.search(q, k, mode="vector")
        latencies.append((time.perf_counter() - t0) * 1000)
        rank = 0
        for h in hits:
            if expect in (h["heading"] + h["text"]):
                rank = h["rank"]
                break
        if rank:
            hit += 1
            rr_sum += 1.0 / rank
    n = len(qa)
    return {
        "hit": hit,
        "n": n,
        "hit_rate": round(100.0 * hit / n, 1),
        "mrr": round(rr_sum / n, 4),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", default=os.path.join(ROOT, "data", "index_docs"))
    ap.add_argument("--qa", default=os.path.join(ROOT, "eval", "qa_docs.jsonl"))
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--out", default="eval/results/vector_store_compare.json")
    args = ap.parse_args()

    idx = Index.load(args.index)
    qa = load_qa(args.qa)
    results = {}

    for kind in ("numpy", "faiss"):
        if kind == "numpy":
            idx.store = NumpyVectorStore(idx.vectors, idx.chunks)
        else:
            idx.store = FaissVectorStore()
            idx.store.add(idx.vectors, idx.chunks)
        results[kind] = eval_store(idx, qa, args.k)

    payload = {
        "index": os.path.relpath(args.index, ROOT).replace("\\", "/"),
        "backend": idx.embedder.name,
        "dim": int(idx.vectors.shape[1]),
        "chunks": len(idx.chunks),
        "questions": len(qa),
        "k": args.k,
        "backends": results,
    }

    out_path = args.out if os.path.isabs(args.out) else os.path.join(ROOT, args.out)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with io.open(out_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    print("结果已写入 %s" % out_path)


if __name__ == "__main__":
    main()
