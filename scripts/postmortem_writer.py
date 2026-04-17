"""
Helpers for processing pending post-mortems during skill pre-flight.

The skill itself authors the lesson prose. This module:
  - loads pending stubs from logs/pending_postmortems.jsonl
  - provides classify_category() heuristic for the skill to use as default
  - appends a row to references/failure_log.md
  - clears the pending file when done
"""
import json
import os
from typing import Dict, List

from scripts.log_paths import pending_postmortems_path, failure_log_path


def load_pending() -> List[Dict]:
    path = pending_postmortems_path()
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def clear_pending() -> None:
    path = pending_postmortems_path()
    if os.path.exists(path):
        os.remove(path)


def classify_category(stub: Dict) -> str:
    """
    Heuristic categorization the skill can override:
      - HIGH confidence + far miss   -> bad_prediction
      - prediction near market price -> external_shock (we agreed with the crowd)
      - otherwise                    -> bad_prediction (default)
    """
    confidence = (stub.get("confidence") or "").upper()
    predicted = stub.get("predicted", 0.5)
    p_market = stub.get("p_market_at_pred")
    if p_market is not None and abs(predicted - p_market) <= 0.05 + 1e-9:
        return "external_shock"
    if confidence == "HIGH":
        return "bad_prediction"
    return "bad_prediction"


def append_failure_row(
    date: str, question: str, predicted: float, outcome: int,
    loss: float, category: str, lesson: str,
) -> None:
    path = failure_log_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Failure Log\n\n_Auto-appended by skill pre-flight._\n\n"
                    "| Date | Market | Predicted | Outcome | Loss | Category | Lesson |\n"
                    "|------|--------|-----------|---------|------|----------|--------|\n")
    pred_str = f"{predicted:.2f}"
    safe_question = question.replace("|", "\\|")[:90]
    safe_lesson = lesson.replace("|", "\\|")
    row = f"| {date} | {safe_question} | {pred_str} | {outcome} | {loss} | {category} | {safe_lesson} |\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(row)
