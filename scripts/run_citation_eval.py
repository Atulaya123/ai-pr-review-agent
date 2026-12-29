"""Score the citation verifier before (byte-exact) and after (option 4) on the labelled set.

Usage: python -m scripts.run_citation_eval
"""

from __future__ import annotations

from collections import Counter

from backend.evaluation.citation_eval import (
    CASES,
    displayed_evidence_byte_exact,
    displayed_evidence_current,
    fabricated_text_displayed,
    score,
    verify_byte_exact,
    verify_current,
)


def _matrix(name: str, result) -> str:
    return (
        f"**{name}**\n\n"
        "| | Verifier accepts | Verifier rejects |\n"
        "|---|---|---|\n"
        f"| Labelled genuine | TP {result.tp} | FN {result.fn} |\n"
        f"| Labelled fabricated | FP {result.fp} | TN {result.tn} |\n\n"
        f"False negatives: {', '.join(result.false_negatives) or 'none'}  \n"
        f"False positives: {', '.join(result.false_positives) or 'none'}\n"
    )


def main() -> None:
    labels = Counter(case.label for case in CASES)
    sources = Counter(case.label_source for case in CASES)
    print(f"Cases: {len(CASES)} ({labels['genuine']} genuine, {labels['fabricated']} fabricated)")
    print(f"Label sources: {dict(sources)}\n")
    print(_matrix("Before (byte-exact substring)", score(verify_byte_exact)))
    print(
        _matrix(
            "After (option 4: model gives line range, evidence extracted)", score(verify_current)
        )
    )
    before_shown = fabricated_text_displayed(displayed_evidence_byte_exact)
    after_shown = fabricated_text_displayed(displayed_evidence_current)
    print(
        "Fabricated text displayed to the reviewer: "
        f"before {len(before_shown)} {list(before_shown)}, after {len(after_shown)} {list(after_shown)}\n"
    )
    print("| Case | Category | Label | Before | After |")
    print("|---|---|---|---|---|")
    for case in CASES:
        before = "accept" if verify_byte_exact(case) else "reject"
        after = "accept" if verify_current(case) else "reject"
        print(f"| {case.case_id} | {case.category} | {case.label} | {before} | {after} |")


if __name__ == "__main__":
    main()
