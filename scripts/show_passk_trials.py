"""Show each recorded pass^k trial with its grade and the findings behind it.

Usage:
    python -m scripts.show_passk_trials mlruns/<exp>/<run_id>/artifacts/passk-results.json

Use it to trace a pass^k number back to the exact findings that produced it. For each
finding it prints the location, the confidence after the review, and the citation
verifier's decision when re-run on the fixture diff.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from backend.evaluation.passk import REPLAY_FIXTURE_DIR
from backend.evaluation.replay import load_replay_fixture
from backend.models.findings import Finding
from backend.verification.citations import verify_finding_citation


def _load_trials(path: Path) -> list[dict]:
    try:
        return json.loads(path.read_text())["trials"]
    except (OSError, json.JSONDecodeError, KeyError) as exc:
        raise ValueError(f"{path}: not a readable pass^k results artefact ({exc!r})") from exc


def _citation_status(finding: dict, task: str) -> str:
    files = load_replay_fixture(REPLAY_FIXTURE_DIR / f"{task}.json").request.files
    result = verify_finding_citation(Finding.model_validate(finding), files)
    return (
        "citation=verified" if result.verified else "citation=failed: " + "; ".join(result.failures)
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="passk-results.json from an MLflow run")
    args = parser.parse_args()
    try:
        trials = _load_trials(args.results)
    except ValueError as exc:
        parser.error(str(exc))

    print(f"source: {args.results}")
    for trial in trials:
        grade = "PASS" if trial["success"] else "FAIL"
        print(f"{trial['task']} trial {trial['trial']}: {grade} ({trial['reason']})")
        for finding in trial["findings"]:
            print(
                f"    {finding['agent_type']:<8} {finding['category']!r} "
                f"{finding['file_path']}:{finding['line_start']}-{finding['line_end']} "
                f"confidence={finding['confidence']} {_citation_status(finding, trial['task'])}"
            )
            if finding.get("evidence"):
                print(f"        evidence={finding['evidence']!r}")


if __name__ == "__main__":
    main()
