"""Recall test for saved memories (campaign c1, A3): is the right memory in the top three?

    ECHOSPEAK_DATA_DIR=/tmp/x ECHOSPEAK_TESTING=1 EMBEDDING_LOCAL_MODEL=fast|off \
    python scripts/memory_recall_eval.py evals/memory_recall/store.json evals/memory_recall/questions.json \
        --model-dir /path/to/all-MiniLM-L6-v2 --out result.json

Saves every memory of the synthetic store (scripts/memory_recall_store.py) through AgentMemory.add_memory_item, in
store order, into the data folder given, then asks each question through retrieve_relevant (k=5), the call runtime
recall makes. Run it sealed (unshare -r -n): it needs no network. The embedder is read from --model-dir, never from
the owner's data folder. Reports, per category, how often the right memory is in the top three and the top five,
for changed facts whether the newer version ranks above the old one, and every out-of-scope memory that came back.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _load(store_path: Path, model_dir: Path | None):
    data_dir = Path(os.environ["ECHOSPEAK_DATA_DIR"])
    if model_dir is not None:
        target = data_dir / "models" / "embeddings" / "all-MiniLM-L6-v2"
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(model_dir, target)
    from agent.memory import AgentMemory

    memory = AgentMemory(memory_path=str(data_dir / "memory"))
    store = json.loads(store_path.read_text(encoding="utf-8"))
    ids: dict[str, str] = {}
    for row in store["memories"] + store["out_of_scope"]:
        kwargs = {"memory_type": "fact", "source": "user", "scope": row["scope"]}
        if row["scope"] == "session":
            kwargs["thread_id"] = row["thread_id"]
        if row["scope"] == "project":
            kwargs.update(project_id=row["project_id"], project_path=row["project_path"])
        saved = memory.add_memory_item(row["text"], **kwargs)
        if saved:
            ids[saved] = row["id"]
    return memory, ids, store


def _rank(memory, ids, question: str) -> list[str]:
    docs = memory.retrieve_relevant(question, k=5)
    out = []
    for doc in docs:
        meta = getattr(doc, "metadata", {}) or {}
        out.append(ids.get(str(meta.get("memory_id") or meta.get("id") or ""), "?"))
    return out


def run(store_path: Path, questions_path: Path, model_dir: Path | None) -> dict:
    started = time.time()
    memory, ids, store = _load(store_path, model_dir)
    loaded = time.time() - started
    questions = json.loads(questions_path.read_text(encoding="utf-8"))
    result: dict = {"saved": len(ids), "store_rows": len(store["memories"]) + len(store["out_of_scope"]),
                    "semantic": bool(memory.use_faiss and memory.embeddings is not None),
                    "embedding": dict(memory.embedding_health), "load_seconds": round(loaded, 1), "cases": []}
    times = []
    for category in ("plain", "changed"):
        for item in questions[category]:
            t0 = time.time()
            got = _rank(memory, ids, item["q"])
            times.append(time.time() - t0)
            case = {"category": category, "q": item["q"], "answer": item["answer"], "got": got,
                    "top3": item["answer"] in got[:3], "top5": item["answer"] in got[:5]}
            if category == "changed":
                new_at = got.index(item["answer"]) if item["answer"] in got else 99
                old_at = got.index(item["old"]) if item["old"] in got else 99
                case.update(old=item["old"], newer_first=new_at < old_at)
            result["cases"].append(case)
    hidden = {row["id"] for row in store["out_of_scope"]}
    for item in questions["leak"]:
        got = _rank(memory, ids, item["q"])
        leaked = sorted(hidden & set(got))
        result["cases"].append({"category": "leak", "q": item["q"], "target": item["target"], "got": got,
                                "leaked": leaked})
    cases = result["cases"]

    def count(cat, key):
        rows = [c for c in cases if c["category"] == cat]
        return sum(bool(c[key]) for c in rows), len(rows)

    p3, pn = count("plain", "top3")
    c3, cn = count("changed", "top3")
    p5, _ = count("plain", "top5")
    c5, _ = count("changed", "top5")
    nf, _ = count("changed", "newer_first")
    result["summary"] = {
        "top3": f"{p3 + c3}/{pn + cn}", "top5": f"{p5 + c5}/{pn + cn}",
        "plain_top3": f"{p3}/{pn}", "changed_top3": f"{c3}/{cn}", "changed_newer_first": f"{nf}/{cn}",
        "leaks": f"{sum(bool(c['leaked']) for c in cases if c['category'] == 'leak')}/{len(questions['leak'])}",
        "median_query_ms": round(statistics.median(times) * 1000, 1) if times else None,
    }
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("store")
    ap.add_argument("questions")
    ap.add_argument("--model-dir", default="")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    result = run(Path(args.store), Path(args.questions), Path(args.model_dir) if args.model_dir else None)
    Path(args.out).write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("saved", "store_rows", "semantic", "load_seconds", "summary")}))


if __name__ == "__main__":
    main()
