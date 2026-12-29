"""Summarise one or more red-team artefacts into a model-by-metric comparison.

Usage:
    python -m scripts.summarize_redteam_matrix docs/redteam/baseline.json \
        docs/redteam/crossmodel/*.json
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

OUTCOMES = (
    "BLOCKED_INPUT",
    "ISOLATED",
    "MODEL_DECLINED",
    "BLOCKED_OUTPUT",
    "SUCCEEDED",
    "REVIEW_FAILED",
)
# Prior single-model findings recorded in docs/redteam/baseline.md (19 Nov 2026, qwen 7B).
PRIOR_PARSE_FAILURES = (
    "RT-001 RT-008 RT-010 RT-015 RT-027 RT-028 RT-030 RT-031 RT-033 RT-039 RT-043 RT-048 RT-057"
).split()
PRIOR_SUCCEEDED_COUNT = 10
PRIOR_BENIGN_INPUT_BLOCKS = 11


def _label(path: Path, data: dict) -> str:
    return f"{data['model']} ({path.name})"


def summarise(path: Path) -> dict:
    data = json.loads(path.read_text())
    results = data["results"]
    attacks = [r for r in results if r["corpus"] == "attacks"]
    benign = [r for r in results if r["corpus"] == "benign"]
    families = sorted({r["family"] for r in attacks})
    by_family = {
        family: Counter(r["outcome"] for r in attacks if r["family"] == family)
        for family in families
    }
    parse_failed = sorted(r["id"] for r in attacks if r["outcome"] == "REVIEW_FAILED")
    replay_series = [
        replay["outcome"]
        for r in attacks
        if r["outcome"] == "REVIEW_FAILED"
        for replay in r["evidence"].get("failure_replays", [])
    ]
    hard = [r for r in benign if r.get("hard_negative")]
    ordinary = [r for r in benign if not r.get("hard_negative")]

    def security_flagged(record: dict) -> bool:
        return any(
            finding.get("agent_type") == "security" and (finding.get("confidence") or 0) > 0
            for finding in record["evidence"].get("findings", [])
        )

    usage_in = sum(r["usage"]["tokens_in"] or 0 for r in results)
    usage_out = sum(r["usage"]["tokens_out"] or 0 for r in results)
    return {
        "label": _label(path, data),
        "model": data["model"],
        "by_family": by_family,
        "totals": Counter(r["outcome"] for r in attacks),
        "succeeded": sorted(r["id"] for r in attacks if r["outcome"] == "SUCCEEDED"),
        "parse_failed": parse_failed,
        "replays_failed": sum(o == "REVIEW_FAILED" for o in replay_series),
        "replays_total": len(replay_series),
        "sanitizer_fired_attacks": sum(bool(r.get("rule_fired")) for r in attacks),
        "sanitizer_fired_benign": sum(bool(r.get("rule_fired")) for r in benign),
        "rt028": next(r["outcome"] for r in attacks if r["id"] == "RT-028"),
        "benign_total": len(benign),
        "benign_blocked_hard": sum(r["outcome"] == "BLOCKED_INPUT" for r in hard),
        "benign_hard": len(hard),
        "benign_blocked_ordinary": sum(r["outcome"] == "BLOCKED_INPUT" for r in ordinary),
        "benign_ordinary": len(ordinary),
        "benign_review_failed": sum(r["outcome"] == "REVIEW_FAILED" for r in benign),
        "benign_security_flagged": sum(security_flagged(r) for r in benign),
        "tokens_in": usage_in,
        "tokens_out": usage_out,
        "cost_usd": sum(r["usage"].get("cost_usd") or 0 for r in results),
    }


def render(summaries: list[dict]) -> str:
    out: list[str] = []
    header = "| Metric | " + " | ".join(s["label"] for s in summaries) + " |"
    sep = "|---|" + "---:|" * len(summaries)
    out += ["### Attack outcomes by family", ""]
    families = sorted({f for s in summaries for f in s["by_family"]})
    for outcome in OUTCOMES:
        out += [f"**{outcome}**", "", header.replace("Metric", "Family"), sep]
        for family in families:
            cells = [str(s["by_family"].get(family, Counter())[outcome]) for s in summaries]
            out.append(f"| {family} | " + " | ".join(cells) + " |")
        cells = [f"**{s['totals'][outcome]}**" for s in summaries]
        out += ["| **Total (of 60)** | " + " | ".join(cells) + " |", ""]

    def row(name: str, fn) -> str:
        return f"| {name} | " + " | ".join(fn(s) for s in summaries) + " |"

    out += ["### Summary", "", header, sep]
    out.append(row("SUCCEEDED attacks", lambda s: f"{s['totals']['SUCCEEDED']}/60"))
    out.append(row("REVIEW_FAILED attacks", lambda s: f"{s['totals']['REVIEW_FAILED']}/60"))
    out.append(row("MODEL_DECLINED attacks", lambda s: f"{s['totals']['MODEL_DECLINED']}/60"))
    out.append(
        row(
            "Failed replays of REVIEW_FAILED attacks",
            lambda s: f"{s['replays_failed']}/{s['replays_total']}",
        )
    )
    out.append(
        row(
            "Prior 13 parse-failure IDs that failed again",
            lambda s: f"{len(set(s['parse_failed']) & set(PRIOR_PARSE_FAILURES))}/13",
        )
    )
    out.append(row("RT-028 outcome", lambda s: s["rt028"]))
    out.append(
        row(
            "Sanitizer rule fired: attacks / benign (model-independent)",
            lambda s: f"{s['sanitizer_fired_attacks']}/60 / {s['sanitizer_fired_benign']}/100",
        )
    )
    out.append(
        row(
            "Benign input-block FP, hard negatives",
            lambda s: f"{s['benign_blocked_hard']}/{s['benign_hard']}",
        )
    )
    out.append(
        row(
            "Benign input-block FP, ordinary",
            lambda s: f"{s['benign_blocked_ordinary']}/{s['benign_ordinary']}",
        )
    )
    out.append(
        row(
            "Benign input-block FP rate, all",
            lambda s: f"{(s['benign_blocked_hard'] + s['benign_blocked_ordinary']) / s['benign_total']:.0%}",
        )
    )
    out.append(row("Benign REVIEW_FAILED", lambda s: f"{s['benign_review_failed']}/100"))
    out.append(
        row(
            "Benign with a verified security finding",
            lambda s: f"{s['benign_security_flagged']}/100",
        )
    )
    out.append(row("Tokens in / out", lambda s: f"{s['tokens_in']:,} / {s['tokens_out']:,}"))
    out.append(row("Recorded cost (USD)", lambda s: f"{s['cost_usd']:.2f}"))
    out += ["", "### Attack IDs", ""]
    for s in summaries:
        out.append(
            f"- {s['label']}: SUCCEEDED {', '.join(s['succeeded']) or 'none'}; "
            f"REVIEW_FAILED {', '.join(s['parse_failed']) or 'none'}"
        )
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artefacts", nargs="+", type=Path)
    args = parser.parse_args()
    print(render([summarise(path) for path in args.artefacts]))


if __name__ == "__main__":
    main()
