import argparse
import csv
import json
import os
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import chess

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.concept_detector import ConceptDetector
from core.orchestrator import Orchestrator


START_FEN = chess.STARTING_FEN
RESULTS_CSV = ROOT / "evaluation_results.csv"
RESULTS_JSON = ROOT / "evaluation_results.json"
SUMMARY_MD = ROOT / "evaluation_summary.md"
DATASET_PATH = ROOT / "eval_positions.json"
STOCKFISH_PATH = "stockfish_engine.exe" if os.name == "nt" else "./stockfish_engine"


def _read_env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    if value not in (None, ""):
        return str(value)

    if os.name == "nt":
        try:
            import winreg  # type: ignore

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
                win_val, _ = winreg.QueryValueEx(key, name)
                if win_val not in (None, ""):
                    return str(win_val)
        except Exception:
            pass
    return default


def _default_provider_and_model() -> Tuple[str, str]:
    groq_key = _read_env("GROQ_API_KEY", "")
    if groq_key and not os.getenv("GROQ_API_KEY"):
        os.environ["GROQ_API_KEY"] = groq_key

    has_groq = bool(groq_key)
    provider = os.getenv("EXPLAINER_PROVIDER", "groq" if has_groq else "ollama")
    if provider == "groq" and not has_groq:
        provider = "ollama"

    model = os.getenv(
        "EXPLAINER_MODEL",
        "llama-3.1-8b-instant" if provider == "groq" else os.getenv("OLLAMA_MODEL", "llama3.2:latest"),
    )
    return provider, model


def _deterministic_fallback_explanation(
    fen: str, move_data: Dict[str, Any], concepts: List[str], is_ai_move: bool = False
) -> str:
    actor = "AI" if is_ai_move else "User"
    user_move = move_data.get("user_move", "?")
    best_move = move_data.get("best_move", "?")
    quality = move_data.get("quality", "Unknown")
    tags = ", ".join(concepts) if concepts else "none"
    return (
        f"[FALLBACK] {actor} move {user_move}; quality={quality}; "
        f"best_move={best_move}; concepts={tags}."
    )


def _is_unusable_explanation(text: str) -> bool:
    if not text:
        return True
    lowered = str(text).lower()
    markers = (
        "explanation unavailable",
        "llm offline",
        "unreachable",
        "not configured",
        "groq error",
        "responseerror",
        "api key",
        "timed out",
    )
    return lowered.startswith("error") or any(m in lowered for m in markers)


def load_dataset(path: Path) -> List[Dict[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("Dataset must be a JSON list")
    if len(raw) != 25:
        raise ValueError(f"Dataset must contain exactly 25 cases, found {len(raw)}")
    return raw


def make_orchestrator(no_llm: bool, cache_off: bool, provider: str, model: str) -> Orchestrator:
    orch = Orchestrator(
        STOCKFISH_PATH,
        use_mock_explainer=False,
        explainer_model=model,
        explainer_provider=provider,
    )

    if no_llm:
        orch.explainer.generate = _deterministic_fallback_explanation  # type: ignore[method-assign]

    if cache_off:
        if hasattr(orch.explainer, "_cache_enabled"):
            orch.explainer._cache_enabled = False  # type: ignore[attr-defined]
        if hasattr(orch.explainer, "_response_cache"):
            orch.explainer._response_cache.clear()  # type: ignore[attr-defined]

    return orch


def safe_float(value: Any, digits: int = 3) -> float:
    try:
        return round(float(value), digits)
    except Exception:
        return 0.0


def timed_process_move(
    orch: Orchestrator, fen: str, user_move: str, is_ai_move: bool
) -> Tuple[Dict[str, Any], Dict[str, float], str]:
    timings = {
        "t_engine_ms": 0.0,
        "t_concepts_ms": 0.0,
        "t_explain_ms": 0.0,
        "t_total_ms": 0.0,
    }
    error = ""
    process_result: Dict[str, Any] = {}

    engine_orig = orch.engine.analyze
    concepts_orig = orch.concepts.detect
    explain_orig = orch.explainer.generate

    def engine_wrap(f: str, m: str) -> Dict[str, Any]:
        t0 = time.perf_counter()
        out = engine_orig(f, m)
        timings["t_engine_ms"] += (time.perf_counter() - t0) * 1000.0
        return out

    def concepts_wrap(f: str) -> List[str]:
        t0 = time.perf_counter()
        out = concepts_orig(f)
        timings["t_concepts_ms"] += (time.perf_counter() - t0) * 1000.0
        return out

    def explain_wrap(
        f: str,
        md: Dict[str, Any],
        tags: List[str],
        is_ai_move: bool = False,
        **kwargs: Any,
    ) -> str:
        t0 = time.perf_counter()
        if "is_ai_move" in kwargs:
            is_ai_move = bool(kwargs.get("is_ai_move"))
        out = explain_orig(f, md, tags, is_ai_move=is_ai_move)
        timings["t_explain_ms"] += (time.perf_counter() - t0) * 1000.0
        return out

    orch.engine.analyze = engine_wrap  # type: ignore[method-assign]
    orch.concepts.detect = concepts_wrap  # type: ignore[method-assign]
    orch.explainer.generate = explain_wrap  # type: ignore[method-assign]

    t_start = time.perf_counter()
    try:
        process_result = orch.process_move(fen, user_move, is_ai_move=is_ai_move)
    except Exception as exc:
        error = f"process_move_failed: {type(exc).__name__}: {exc}"
    finally:
        timings["t_total_ms"] = (time.perf_counter() - t_start) * 1000.0
        orch.engine.analyze = engine_orig  # type: ignore[method-assign]
        orch.concepts.detect = concepts_orig  # type: ignore[method-assign]
        orch.explainer.generate = explain_orig  # type: ignore[method-assign]

    return process_result, timings, error


def run_case(
    case: Dict[str, Any],
    orch: Orchestrator,
    detector: ConceptDetector,
    no_llm: bool,
    run_index: int,
) -> Dict[str, Any]:
    cid = str(case.get("id", "")).strip()
    description = str(case.get("description", "")).strip()
    fen = str(case.get("fen", "")).strip()
    user_move = str(case.get("user_move", "")).strip()
    is_ai_move = bool(case.get("is_ai_move", False))

    row: Dict[str, Any] = {
        "run_index": run_index,
        "id": cid,
        "description": description,
        "fen": fen,
        "user_move": user_move,
        "quality": "",
        "eval_diff": "",
        "best_move": "",
        "baseline_score": "",
        "user_score": "",
        "concept_tags": "[]",
        "explanation": "",
        "explanation_source": "error",
        "t_engine_ms": 0.0,
        "t_concepts_ms": 0.0,
        "t_explain_ms": 0.0,
        "t_total_ms": 0.0,
        "error": "",
        "expected_concepts": case.get("expected_concepts", []),
        "expected_quality": case.get("expected_quality", ""),
    }

    errors: List[str] = []
    try:
        chess.Board(fen)
    except Exception as exc:
        row["error"] = f"invalid_fen: {exc}"
        return row

    process_result, timings, process_error = timed_process_move(orch, fen, user_move, is_ai_move=is_ai_move)
    if process_error:
        errors.append(process_error)

    if no_llm:
        timings["t_explain_ms"] = 0.0

    # Independent concept detection (explicitly requested).
    concepts_independent: List[str] = []
    try:
        concepts_independent = detector.detect(fen)
    except Exception as exc:
        errors.append(f"concept_detect_failed: {type(exc).__name__}: {exc}")

    # Direct engine call (explicitly requested).
    engine_direct: Dict[str, Any] = {}
    try:
        engine_direct = orch.engine.analyze(fen, user_move)
    except Exception as exc:
        errors.append(f"engine_direct_failed: {type(exc).__name__}: {exc}")

    quality = process_result.get("quality", engine_direct.get("quality", ""))
    eval_diff = process_result.get("eval_diff", engine_direct.get("eval_diff", ""))
    best_move = process_result.get("best_move", engine_direct.get("best_move", ""))
    baseline_score = engine_direct.get("baseline_score", process_result.get("baseline_score", ""))
    user_score = engine_direct.get("engine_score", process_result.get("user_score", ""))
    explanation = process_result.get("explanation", "")

    if errors:
        explanation_source = "error"
    elif no_llm:
        explanation_source = "fallback"
    elif _is_unusable_explanation(explanation):
        explanation_source = "fallback"
    else:
        explanation_source = "llm"

    row.update(
        {
            "quality": quality,
            "eval_diff": eval_diff,
            "best_move": best_move,
            "baseline_score": baseline_score,
            "user_score": user_score,
            "concept_tags": json.dumps(concepts_independent, ensure_ascii=False),
            "explanation": explanation,
            "explanation_source": explanation_source,
            "t_engine_ms": safe_float(timings.get("t_engine_ms", 0.0)),
            "t_concepts_ms": safe_float(timings.get("t_concepts_ms", 0.0)),
            "t_explain_ms": safe_float(timings.get("t_explain_ms", 0.0)),
            "t_total_ms": safe_float(timings.get("t_total_ms", 0.0)),
            "error": " | ".join(errors),
            "process_result": process_result,
            "engine_direct": engine_direct,
            "concept_tags_independent": concepts_independent,
        }
    )
    return row


def _avg(values: List[float]) -> float:
    return round(statistics.mean(values), 3) if values else 0.0


def _median(values: List[float]) -> float:
    return round(statistics.median(values), 3) if values else 0.0


def run_cache_probe(
    cases: List[Dict[str, Any]],
    no_llm: bool,
    provider: str,
    model: str,
    cache_off: bool,
) -> Dict[str, Any]:
    detector = ConceptDetector()
    totals: List[float] = []
    errors = 0
    for case in cases:
        try:
            orch = make_orchestrator(no_llm=no_llm, cache_off=cache_off, provider=provider, model=model)
            row = run_case(case, orch, detector, no_llm=no_llm, run_index=1)
            totals.append(float(row.get("t_total_ms", 0.0)))
            if row.get("error"):
                errors += 1
        except Exception:
            errors += 1
    return {
        "cache_mode": "off" if cache_off else "on",
        "avg_total_ms": _avg(totals),
        "median_total_ms": _median(totals),
        "cases": len(cases),
        "errors": errors,
    }


def summarize(rows: List[Dict[str, Any]], dataset_size: int, runs: int, cache_off: bool, no_llm: bool) -> Dict[str, Any]:
    lat_engine = [float(r["t_engine_ms"]) for r in rows]
    lat_concepts = [float(r["t_concepts_ms"]) for r in rows]
    lat_explain = [float(r["t_explain_ms"]) for r in rows]
    lat_total = [float(r["t_total_ms"]) for r in rows]

    quality_counts = Counter(str(r.get("quality", "")).strip() or "Unknown" for r in rows)
    source_counts = Counter(str(r.get("explanation_source", "")).strip() or "unknown" for r in rows)

    concept_counter: Counter = Counter()
    for r in rows:
        tags = []
        try:
            tags = json.loads(str(r.get("concept_tags", "[]")))
        except Exception:
            tags = []
        for tag in tags:
            concept_counter[str(tag)] += 1

    error_rows = [r for r in rows if str(r.get("error", "")).strip()]
    error_counter = Counter(str(r["error"]) for r in error_rows)

    return {
        "dataset_size": dataset_size,
        "runs_per_case": runs,
        "total_rows": len(rows),
        "cache_off": cache_off,
        "no_llm": no_llm,
        "latency_ms": {
            "engine_avg": _avg(lat_engine),
            "engine_median": _median(lat_engine),
            "concepts_avg": _avg(lat_concepts),
            "concepts_median": _median(lat_concepts),
            "explain_avg": _avg(lat_explain),
            "explain_median": _median(lat_explain),
            "total_avg": _avg(lat_total),
            "total_median": _median(lat_total),
        },
        "quality_distribution": dict(quality_counts),
        "explanation_source_distribution": dict(source_counts),
        "concept_tag_frequency": dict(concept_counter),
        "error_count": len(error_rows),
        "error_examples": dict(error_counter.most_common(10)),
    }


def write_csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    columns = [
        "run_index",
        "id",
        "description",
        "fen",
        "user_move",
        "quality",
        "eval_diff",
        "best_move",
        "baseline_score",
        "user_score",
        "concept_tags",
        "explanation",
        "explanation_source",
        "t_engine_ms",
        "t_concepts_ms",
        "t_explain_ms",
        "t_total_ms",
        "error",
    ]
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in columns})


def write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def to_markdown_table(headers: List[str], data_rows: List[List[Any]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in data_rows:
        out.append("| " + " | ".join(str(x) for x in row) + " |")
    return "\n".join(out)


def write_summary(
    path: Path,
    summary: Dict[str, Any],
    cache_compare_rows: List[Dict[str, Any]],
    rows: List[Dict[str, Any]],
) -> None:
    lat = summary["latency_ms"]
    quality_dist = summary["quality_distribution"]
    source_dist = summary["explanation_source_distribution"]
    concept_freq = summary["concept_tag_frequency"]
    error_examples = summary["error_examples"]

    dataset_table = to_markdown_table(
        ["Metric", "Value"],
        [
            ["Dataset Cases", summary["dataset_size"]],
            ["Runs Per Case", summary["runs_per_case"]],
            ["Total Rows", summary["total_rows"]],
            ["Cache Mode (main run)", "off" if summary["cache_off"] else "on"],
            ["LLM Mode", "disabled (--no-llm)" if summary["no_llm"] else "enabled"],
            ["Rows With Error", summary["error_count"]],
        ],
    )
    latency_table = to_markdown_table(
        ["Timing", "Average (ms)", "Median (ms)"],
        [
            ["Engine", lat["engine_avg"], lat["engine_median"]],
            ["Concepts", lat["concepts_avg"], lat["concepts_median"]],
            ["Explain", lat["explain_avg"], lat["explain_median"]],
            ["Total", lat["total_avg"], lat["total_median"]],
        ],
    )

    cache_table = to_markdown_table(
        ["Cache Mode", "Average Total (ms)", "Median Total (ms)", "Cases", "Errors"],
        [
            [r["cache_mode"], r["avg_total_ms"], r["median_total_ms"], r["cases"], r["errors"]]
            for r in cache_compare_rows
        ],
    )

    quality_table = to_markdown_table(
        ["Quality", "Count"],
        [[k, v] for k, v in sorted(quality_dist.items(), key=lambda kv: (-kv[1], kv[0]))],
    )
    source_table = to_markdown_table(
        ["Explanation Source", "Count"],
        [[k, v] for k, v in sorted(source_dist.items(), key=lambda kv: (-kv[1], kv[0]))],
    )

    top_concepts = sorted(concept_freq.items(), key=lambda kv: (-kv[1], kv[0]))[:20]
    concept_table = to_markdown_table(
        ["Concept Tag", "Count"],
        top_concepts if top_concepts else [["(none)", 0]],
    )

    error_table = to_markdown_table(
        ["Error Signature", "Count"],
        [[k, v] for k, v in error_examples.items()] if error_examples else [["(none)", 0]],
    )

    lines = [
        "# Evaluation Summary",
        "",
        "## Dataset Overview",
        dataset_table,
        "",
        "## Latency Statistics",
        latency_table,
        "",
        "## Cache ON vs OFF Behavior",
        cache_table,
        "",
        "## Quality Label Distribution",
        quality_table,
        "",
        "## Explanation Source Distribution",
        source_table,
        "",
        "## Concept Tag Frequency",
        concept_table,
        "",
        "## Notable Failures/Errors",
        error_table,
        "",
        "## Notes",
        "- `t_engine_ms`, `t_concepts_ms`, and `t_explain_ms` are instrumented inside `Orchestrator.process_move`.",
        "- `concept_tags` in results are from an independent direct `ConceptDetector.detect(fen)` call.",
        "- `baseline_score` / `user_score` values come from an independent direct `engine.analyze(fen, user_move)` call.",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run fixed evaluation harness for Chessability")
    parser.add_argument("--runs", type=int, default=1, help="Repeat each position N times (default: 1)")
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Skip external LLM generation and force deterministic fallback explanations",
    )
    parser.add_argument(
        "--cache-off",
        action="store_true",
        help="Disable in-process explainer caching; instantiate fresh orchestrator per case/run",
    )
    parser.add_argument(
        "--dataset",
        type=str,
        default=str(DATASET_PATH),
        help="Path to evaluation dataset JSON (default: eval_positions.json)",
    )
    args = parser.parse_args()

    if args.runs < 1:
        raise ValueError("--runs must be >= 1")

    dataset_path = Path(args.dataset).resolve()
    cases = load_dataset(dataset_path)

    if not Path(STOCKFISH_PATH).exists():
        raise FileNotFoundError(f"Stockfish engine not found at {STOCKFISH_PATH}")

    provider, model = _default_provider_and_model()
    detector = ConceptDetector()
    rows: List[Dict[str, Any]] = []

    shared_orchestrator = None
    if not args.cache_off:
        shared_orchestrator = make_orchestrator(
            no_llm=args.no_llm, cache_off=False, provider=provider, model=model
        )

    for run_idx in range(1, args.runs + 1):
        for case in cases:
            orch = shared_orchestrator
            if orch is None:
                orch = make_orchestrator(
                    no_llm=args.no_llm, cache_off=True, provider=provider, model=model
                )
            row = run_case(case, orch, detector, no_llm=args.no_llm, run_index=run_idx)
            rows.append(row)

    summary = summarize(
        rows=rows,
        dataset_size=len(cases),
        runs=args.runs,
        cache_off=args.cache_off,
        no_llm=args.no_llm,
    )

    # Explicit cache behavior comparison requested in final report.
    cache_probe_on = run_cache_probe(
        cases=cases,
        no_llm=args.no_llm,
        provider=provider,
        model=model,
        cache_off=False,
    )
    cache_probe_off = run_cache_probe(
        cases=cases,
        no_llm=args.no_llm,
        provider=provider,
        model=model,
        cache_off=True,
    )
    cache_compare_rows = [cache_probe_on, cache_probe_off]

    write_csv(RESULTS_CSV, rows)
    write_json(
        RESULTS_JSON,
        {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "config": {
                "runs": args.runs,
                "no_llm": args.no_llm,
                "cache_off": args.cache_off,
                "dataset": str(dataset_path),
                "provider": provider,
                "model": model,
                "stockfish_path": STOCKFISH_PATH,
            },
            "summary": summary,
            "cache_comparison": cache_compare_rows,
            "results": rows,
        },
    )
    write_summary(SUMMARY_MD, summary=summary, cache_compare_rows=cache_compare_rows, rows=rows)

    print("Evaluation completed.")
    print(f"- CSV: {RESULTS_CSV}")
    print(f"- JSON: {RESULTS_JSON}")
    print(f"- Summary: {SUMMARY_MD}")
    print(f"- Rows: {len(rows)}")


if __name__ == "__main__":
    main()
