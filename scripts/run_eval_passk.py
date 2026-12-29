"""Run pass^k trials against the known review replay fixtures.

Example:
    PYTHONPATH=. python -m scripts.run_eval_passk --max-spend-usd 1.00
"""

import argparse
import asyncio
import logging
from pathlib import Path

from backend.core.config import Settings
from backend.observability.logging import ReviewJSONFormatter
from backend.evaluation.passk import (
    PassKOutputVarianceError,
    SUPPORTED_TASKS,
    format_output_hash_evidence,
    format_passk_table,
    load_passk_fixtures,
    parse_tasks,
    run_passk_evaluation,
)
from scripts.database_safety import (
    RemoteDatabaseRefusedError,
    add_database_target_arguments,
    configure_database_target,
)


def _parse_k_range(value: str, n: int) -> tuple[int, int]:
    try:
        lower_text, upper_text = value.split(":", maxsplit=1)
        lower, upper = int(lower_text), int(upper_text)
    except (ValueError, TypeError) as exc:
        raise argparse.ArgumentTypeError("k range must use MIN:MAX syntax") from exc
    if lower < 1 or upper < lower or upper > n:
        raise argparse.ArgumentTypeError(f"k range must satisfy 1 <= MIN <= MAX <= {n}")
    return lower, upper


def _write_review_logs_to(path: Path) -> None:
    """Append structured review-stage logs (one JSON object per line) to ``path``."""
    handler = logging.FileHandler(path)
    handler.setFormatter(ReviewJSONFormatter())
    logger = logging.getLogger("backend.review_trace")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


async def _run(args: argparse.Namespace, settings: Settings) -> None:
    k_min, k_max = (1, args.n) if args.k_range is None else _parse_k_range(args.k_range, args.n)
    fixtures = load_passk_fixtures(parse_tasks(args.tasks))
    Path(".mlflow").mkdir(exist_ok=True)
    tracking_uri = args.tracking_uri or (
        "sqlite:///" + str((Path(".mlflow") / "passk.db").resolve())
    )
    try:
        result = await run_passk_evaluation(
            fixtures,
            n=args.n,
            k_min=k_min,
            k_max=k_max,
            max_spend_usd=args.max_spend_usd,
            settings=settings,
            tracking_uri=tracking_uri,
            experiment_name=args.experiment_name,
            require_output_variance=args.require_output_variance,
            model_identifier=args.model,
        )
    except PassKOutputVarianceError as exc:
        print("Raw output SHA-256 evidence:")
        print(format_output_hash_evidence(exc.trial_outcomes))
        print(f"INVALID SMOKE: {exc}")
        raise SystemExit(2) from exc
    print(format_passk_table(result))
    if args.show_output_hashes or args.require_output_variance:
        print("\nRaw output SHA-256 evidence:")
        print(format_output_hash_evidence(result.trial_outcomes))
    print(f"\nRecorded spend: ${result.spend_usd:.4f}")
    print(f"MLflow tracking URI: {tracking_uri}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run pass^k evaluation against review fixtures")
    parser.add_argument("--n", type=int, default=5, help="independent trials per task (default: 5)")
    parser.add_argument(
        "--k-range",
        help="pass^k values to show as MIN:MAX (default: 1:n)",
    )
    parser.add_argument(
        "--tasks",
        default=",".join(SUPPORTED_TASKS),
        help="comma-separated subset of known_good,known_bad,known_hallucinated",
    )
    parser.add_argument(
        "--max-spend-usd",
        type=float,
        required=True,
        help="required total USD spend cap; model calls are preflight-reserved against it",
    )
    parser.add_argument(
        "--model",
        help="model identifier for the active LLM_PROVIDER (default: the provider's review "
        "model); it must have an effective price row or the spend cap fails closed",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        help="append structured review logs (JSON lines, incl. citation verification) here",
    )
    parser.add_argument("--tracking-uri", help="MLflow tracking URI (defaults to .mlflow/passk.db)")
    parser.add_argument(
        "--experiment-name", default="ai-pr-review-passk", help="MLflow experiment name"
    )
    parser.add_argument(
        "--show-output-hashes",
        action="store_true",
        help="print hashes of raw model outputs for each agent and trial",
    )
    parser.add_argument(
        "--require-output-variance",
        action="store_true",
        help="fail without reporting pass^k if all trials for any agent are byte-identical",
    )
    add_database_target_arguments(parser)
    args = parser.parse_args()
    try:
        if args.log_file:
            _write_review_logs_to(args.log_file)
        settings = configure_database_target(
            args.database_url, allow_remote=args.i_know_this_is_remote
        )
        asyncio.run(_run(args, settings))
    except argparse.ArgumentTypeError as exc:
        parser.error(str(exc))
    except RemoteDatabaseRefusedError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
