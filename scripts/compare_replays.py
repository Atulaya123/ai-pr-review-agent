import argparse
import asyncio
import json
from pathlib import Path

from backend.core.config import Settings
from backend.evaluation.experiments import run_configuration_comparison
from backend.evaluation.replay import load_replay_fixture
from backend.models.enums import AgentType
from backend.tools.llm_client import get_llm_client
from backend.evaluation.ragas_metrics import budgeted_evaluation_embed
from scripts.database_safety import (
    RemoteDatabaseRefusedError,
    add_database_target_arguments,
    configure_database_target,
)

_FIXTURE_DIR = Path(__file__).parents[1] / "backend" / "tests" / "fixtures" / "replays"


def _arguments() -> tuple[argparse.Namespace, Settings]:
    parser = argparse.ArgumentParser(
        description="Compare current prompts with one candidate prompt using MLflow."
    )
    parser.add_argument(
        "--agent",
        choices=[agent.value for agent in AgentType if agent != AgentType.AGGREGATOR],
        required=True,
    )
    parser.add_argument("--candidate-prompt", type=Path, required=True)
    parser.add_argument("--tracking-uri", default="sqlite:///mlflow.db")
    parser.add_argument("--experiment-name", default="ai-pr-review-config-comparison")
    parser.add_argument("--fixture", action="append", type=Path)
    parser.add_argument(
        "--judge-metrics",
        action="store_true",
        help="Run budgeted judges and RAGAS; incurs separate judge spend",
    )
    add_database_target_arguments(parser)
    args = parser.parse_args()
    try:
        settings = configure_database_target(
            args.database_url, allow_remote=args.i_know_this_is_remote
        )
    except RemoteDatabaseRefusedError as exc:
        parser.error(str(exc))
    return args, settings


async def _run() -> None:
    args, settings = _arguments()
    fixture_paths = args.fixture or sorted(_FIXTURE_DIR.glob("*.json"))
    fixtures = [load_replay_fixture(path) for path in fixture_paths]
    comparison = await run_configuration_comparison(
        fixtures,
        candidate_agent=AgentType(args.agent),
        candidate_prompt=args.candidate_prompt.read_text(),
        settings=settings,
        judge_factory=get_llm_client if args.judge_metrics else None,
        evaluation_embed=budgeted_evaluation_embed(settings) if args.judge_metrics else None,
        tracking_uri=args.tracking_uri,
        experiment_name=args.experiment_name,
    )
    print(json.dumps(comparison.model_dump(mode="json"), indent=2))


if __name__ == "__main__":
    asyncio.run(_run())
