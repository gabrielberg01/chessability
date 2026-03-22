# Evaluation Summary

## Dataset Overview
| Metric | Value |
| --- | --- |
| Dataset Cases | 25 |
| Runs Per Case | 1 |
| Total Rows | 25 |
| Cache Mode (main run) | off |
| LLM Mode | enabled |
| Rows With Error | 0 |

## Latency Statistics
| Timing | Average (ms) | Median (ms) |
| --- | --- | --- |
| Engine | 1789.084 | 1603.163 |
| Concepts | 0.214 | 0.197 |
| Explain | 711.33 | 693.781 |
| Total | 2500.639 | 2293.355 |

## Cache ON vs OFF Behavior
| Cache Mode | Average Total (ms) | Median Total (ms) | Cases | Errors |
| --- | --- | --- | --- | --- |
| on | 2434.706 | 2256.538 | 25 | 0 |
| off | 2526.926 | 2317.945 | 25 | 0 |

## Quality Label Distribution
| Quality | Count |
| --- | --- |
| Good | 12 |
| Inaccuracy | 6 |
| Blunder | 2 |
| Illegal | 2 |
| Unknown | 2 |
| Mistake | 1 |

## Explanation Source Distribution
| Explanation Source | Count |
| --- | --- |
| llm | 25 |

## Concept Tag Frequency
| Concept Tag | Count |
| --- | --- |
| Endgame Phase | 5 |
| Center Tension | 1 |
| Fork Opportunity (Knight on d6) | 1 |
| Hanging Piece (Bishop on e4) | 1 |
| Hanging Piece (King on e1) | 1 |
| Hanging Piece (Pawn on c4) | 1 |
| Hanging Piece (Pawn on e4) | 1 |
| Hanging Piece (Queen on d4) | 1 |
| King in Check | 1 |
| Pinned Piece on e4 | 1 |
| Pinned Piece on f2 | 1 |

## Notable Failures/Errors
| Error Signature | Count |
| --- | --- |
| (none) | 0 |

## Notes
- `t_engine_ms`, `t_concepts_ms`, and `t_explain_ms` are instrumented inside `Orchestrator.process_move`.
- `concept_tags` in results are from an independent direct `ConceptDetector.detect(fen)` call.
- `baseline_score` / `user_score` values come from an independent direct `engine.analyze(fen, user_move)` call.
