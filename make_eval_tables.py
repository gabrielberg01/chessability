import argparse
import csv
import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List


def _to_markdown_table(headers: List[str], rows: List[List[Any]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        out.append("| " + " | ".join(str(x) for x in row) + " |")
    return "\n".join(out)


def _safe_float(x: Any) -> float:
    try:
        return float(x)
    except Exception:
        return 0.0


def _avg(vals: List[float]) -> float:
    return round(statistics.mean(vals), 3) if vals else 0.0


def _median(vals: List[float]) -> float:
    return round(statistics.median(vals), 3) if vals else 0.0


def main() -> None:
    parser = argparse.ArgumentParser(description="Print markdown evaluation tables from evaluation_results.csv")
    parser.add_argument("csv_path", nargs="?", default="evaluation_results.csv")
    args = parser.parse_args()

    path = Path(args.csv_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"CSV not found: {path}")

    with path.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        print("No rows found in CSV.")
        return

    lat_engine = [_safe_float(r.get("t_engine_ms")) for r in rows]
    lat_concepts = [_safe_float(r.get("t_concepts_ms")) for r in rows]
    lat_explain = [_safe_float(r.get("t_explain_ms")) for r in rows]
    lat_total = [_safe_float(r.get("t_total_ms")) for r in rows]

    quality_counts = Counter((r.get("quality") or "Unknown").strip() or "Unknown" for r in rows)
    source_counts = Counter((r.get("explanation_source") or "unknown").strip() or "unknown" for r in rows)
    error_counts = Counter((r.get("error") or "").strip() for r in rows if (r.get("error") or "").strip())

    concept_counts: Counter = Counter()
    for r in rows:
        raw = r.get("concept_tags", "[]")
        tags: List[str]
        try:
            tags = json.loads(raw)
            if not isinstance(tags, list):
                tags = []
        except Exception:
            tags = []
        for t in tags:
            concept_counts[str(t)] += 1

    print("## Latency")
    print(
        _to_markdown_table(
            ["Timing", "Average (ms)", "Median (ms)"],
            [
                ["Engine", _avg(lat_engine), _median(lat_engine)],
                ["Concepts", _avg(lat_concepts), _median(lat_concepts)],
                ["Explain", _avg(lat_explain), _median(lat_explain)],
                ["Total", _avg(lat_total), _median(lat_total)],
            ],
        )
    )
    print()

    print("## Quality Distribution")
    print(
        _to_markdown_table(
            ["Quality", "Count"],
            [[k, v] for k, v in sorted(quality_counts.items(), key=lambda kv: (-kv[1], kv[0]))],
        )
    )
    print()

    print("## Explanation Source Distribution")
    print(
        _to_markdown_table(
            ["Explanation Source", "Count"],
            [[k, v] for k, v in sorted(source_counts.items(), key=lambda kv: (-kv[1], kv[0]))],
        )
    )
    print()

    print("## Top Concept Tags")
    top_tags = sorted(concept_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:20]
    print(_to_markdown_table(["Concept Tag", "Count"], top_tags if top_tags else [["(none)", 0]]))
    print()

    print("## Errors")
    print(
        _to_markdown_table(
            ["Error Signature", "Count"],
            [[k, v] for k, v in sorted(error_counts.items(), key=lambda kv: (-kv[1], kv[0]))]
            if error_counts
            else [["(none)", 0]],
        )
    )


if __name__ == "__main__":
    main()
