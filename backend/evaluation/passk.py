"""Pass^k evaluation against deterministic review fixtures.

Each trial invokes the live review graph with a fresh LLM client. Replay
responses and LLM-as-judge scores are intentionally not used.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import TypeAlias
from uuid import UUID

import mlflow

from backend.agents.base_agent import resolve_model_for_provider
from backend.core.config import Settings, get_settings
from backend.database.cost_ledger import CallPurpose, CostLedger
from backend.evaluation.experiments import (
    ClientFactory,
    PassKSpendCapError,
    run_fixture_review,
)
from backend.evaluation.replay import (
    REPLAY_AGENTS,
    ReplayFinding,
    ReviewReplayFixture,
    load_replay_fixture,
)
from backend.models.findings import Finding
from backend.tools.llm_client import (
    LLMClient,
    LLMResponse,
    get_llm_client,
    llm_provider_for_settings,
)

REPLAY_FIXTURE_DIR = Path(__file__).parents[1] / "tests" / "fixtures" / "replays"
SUPPORTED_TASKS = ("known_good", "known_bad", "known_hallucinated")
SpendEstimator: TypeAlias = Callable[..., Awaitable[Decimal]]


@dataclass(frozen=True)
class TrialOutcome:
    task: str
    trial: int
    success: bool
    reason: str
    findings: list[dict[str, object]]
    raw_output_hashes: dict[str, list[str]]
    cost_usd: float
    latency_ms: float


@dataclass(frozen=True)
class TaskPassKResult:
    task: str
    successes: int
    trials: int
    curve: dict[int, float]


@dataclass(frozen=True)
class PassKEvaluationResult:
    trials_per_task: int
    k_min: int
    k_max: int
    tasks: list[TaskPassKResult]
    average_curve: dict[int, float]
    spend_usd: float
    trial_outcomes: list[TrialOutcome]


class PassKOutputVarianceError(RuntimeError):
    def __init__(self, agents: list[str], trial_outcomes: list[TrialOutcome]) -> None:
        self.agents = agents
        self.trial_outcomes = trial_outcomes
        super().__init__("raw output variance check failed for: " + ", ".join(agents))


def passk_curve(successes: int, trials: int) -> dict[int, float]:
    """Return the unbiased pass^k estimator for every k from 1 through n."""
    if trials < 1:
        raise ValueError("trials must be at least one")
    if successes < 0 or successes > trials:
        raise ValueError("successes must be between zero and trials")
    from math import comb

    return {
        k: (comb(successes, k) / comb(trials, k) if successes >= k else 0.0)
        for k in range(1, trials + 1)
    }


def locates_target(finding: Finding, target: ReplayFinding) -> bool:
    """True when ``finding`` points at the same issue location as the fixture target.

    The agent and file must match and the line ranges must overlap. ``category`` is free
    text chosen by the model ("SQL Injection" vs "injection"), so it is not compared, and
    an exact line range is not required: a finding citing lines 2-3 locates a target on
    line 3.
    """
    return (
        finding.agent_type == target.agent_type
        and finding.file_path == target.file_path
        and finding.line_start <= target.line_end
        and target.line_start <= finding.line_end
    )


def _surviving_matches(fixture: ReviewReplayFixture, findings: list[Finding]) -> list[Finding]:
    """Findings with confidence > 0 (i.e. not zeroed by verification) that locate a target."""
    return [
        finding
        for finding in findings
        if finding.confidence > 0
        and any(locates_target(finding, target) for target in fixture.expected_findings)
    ]


def grade_fixture_trial(fixture: ReviewReplayFixture, findings: list[Finding]) -> tuple[bool, str]:
    """Grade only the three explicit ground-truth fixture behaviors."""
    if fixture.name == "known_good":
        success = not findings
        return success, (
            "no findings" if success else f"known-good task produced {len(findings)} finding(s)"
        )

    if fixture.name == "known_bad":
        matches = _surviving_matches(fixture, findings)
        if matches:
            return True, f"known-bad finding detected (category {matches[0].category!r})"
        return False, "known-bad finding not detected at the target agent/file/lines"

    if fixture.name == "known_hallucinated":
        surfaced = _surviving_matches(fixture, findings)
        return not surfaced, (
            "hallucinated finding suppressed" if not surfaced else "hallucination surfaced"
        )

    raise ValueError(f"no deterministic pass^k grading rule for fixture {fixture.name!r}")


def load_passk_fixtures(task_names: list[str] | None = None) -> list[ReviewReplayFixture]:
    selected = list(SUPPORTED_TASKS if task_names is None else task_names)
    if not selected:
        raise ValueError("at least one task must be selected")
    unknown = sorted(set(selected) - set(SUPPORTED_TASKS))
    if unknown:
        raise ValueError(f"unsupported pass^k task(s): {', '.join(unknown)}")
    if len(set(selected)) != len(selected):
        raise ValueError("pass^k task names must be unique")
    fixtures = [load_replay_fixture(REPLAY_FIXTURE_DIR / f"{name}.json") for name in selected]
    for fixture in fixtures:
        if fixture.name == "known_good" and fixture.expected_findings:
            raise ValueError("known_good fixture must have no expected findings")
        if fixture.name in ("known_bad", "known_hallucinated") and not fixture.expected_findings:
            raise ValueError(f"{fixture.name} fixture must define a target finding")
        if fixture.name == "known_hallucinated" and any(
            finding.confidence != 0 for finding in fixture.expected_findings
        ):
            raise ValueError("known_hallucinated fixture targets must have zero confidence")
    return fixtures


class _RunSpendCap:
    def __init__(self, limit_usd: Decimal) -> None:
        if not limit_usd.is_finite() or limit_usd < 0:
            raise ValueError("max_spend_usd must be finite and non-negative")
        self.limit_usd = limit_usd
        self.spent_usd = Decimal(0)
        self.reserved_usd = Decimal(0)
        self._lock = asyncio.Lock()

    async def reserve(self, amount: Decimal) -> None:
        if not amount.is_finite() or amount < 0:
            raise PassKSpendCapError("model-call cost estimate is invalid")
        async with self._lock:
            if self.spent_usd + self.reserved_usd + amount > self.limit_usd:
                raise PassKSpendCapError(
                    "pass^k spend cap would be exceeded by the next model call "
                    f"({self.spent_usd + self.reserved_usd + amount} > {self.limit_usd} USD)"
                )
            self.reserved_usd += amount

    async def settle(self, reservation: Decimal, actual_cost: Decimal) -> None:
        if not actual_cost.is_finite() or actual_cost < 0:
            raise PassKSpendCapError("model-call actual cost is invalid")
        async with self._lock:
            self.reserved_usd -= reservation
            self.spent_usd += actual_cost
            if self.spent_usd + self.reserved_usd > self.limit_usd:
                raise PassKSpendCapError(
                    "actual model-call cost exceeded the pass^k spend cap "
                    f"({self.spent_usd + self.reserved_usd} > {self.limit_usd} USD)"
                )


class _SpendCappedClient(LLMClient):
    def __init__(
        self,
        client: LLMClient,
        *,
        provider: str,
        budget: _RunSpendCap,
        estimator: SpendEstimator,
    ) -> None:
        self._client = client
        self._provider = provider
        self._budget = budget
        self._estimator = estimator

    async def complete_json(
        self,
        *,
        system: str,
        user: str,
        model: str,
        max_output_tokens: int = 2048,
        purpose: CallPurpose = "agent",
        review_id: UUID | None = None,
        agent: str | None = None,
    ) -> LLMResponse:
        estimate = await self._estimator(
            provider=self._provider,
            model=model,
            system=system,
            user=user,
            purpose=purpose,
            max_output_tokens=max_output_tokens,
        )
        await self._budget.reserve(estimate)
        response = await self._client.complete_json(
            system=system,
            user=user,
            model=model,
            max_output_tokens=max_output_tokens,
            purpose=purpose,
            review_id=review_id,
            agent=agent,
        )
        if response.cost_usd is None:
            raise PassKSpendCapError(
                "model-call cost is unknown; stopping pass^k evaluation to enforce the spend cap"
            )
        await self._budget.settle(estimate, Decimal(str(response.cost_usd)))
        return response


async def run_passk_evaluation(
    fixtures: list[ReviewReplayFixture],
    *,
    n: int = 5,
    k_min: int = 1,
    k_max: int | None = None,
    max_spend_usd: float,
    settings: Settings | None = None,
    tracking_uri: str | None = None,
    experiment_name: str = "ai-pr-review-passk",
    client_factory: ClientFactory | None = None,
    spend_estimator: SpendEstimator | None = None,
    require_output_variance: bool = False,
    model_identifier: str | None = None,
) -> PassKEvaluationResult:
    if n < 1:
        raise ValueError("n must be at least one")
    resolved_k_max = n if k_max is None else k_max
    if k_min < 1 or resolved_k_max < k_min or resolved_k_max > n:
        raise ValueError("k range must satisfy 1 <= k_min <= k_max <= n")
    if not fixtures:
        raise ValueError("pass^k evaluation requires at least one fixture")
    fixture_names = [fixture.name for fixture in fixtures]
    if len(set(fixture_names)) != len(fixture_names):
        raise ValueError("pass^k fixture names must be unique")
    for fixture in fixtures:
        if fixture.name not in SUPPORTED_TASKS:
            raise ValueError(f"no deterministic pass^k grading rule for fixture {fixture.name!r}")

    active_settings = settings or get_settings()
    model_identifier = model_identifier or resolve_model_for_provider(active_settings.llm_provider)
    provider = llm_provider_for_settings(active_settings)
    factory = client_factory or get_llm_client
    ledger = CostLedger(active_settings)

    async def estimate(
        *,
        provider: str,
        model: str,
        system: str,
        user: str,
        purpose: CallPurpose,
        max_output_tokens: int,
    ) -> Decimal:
        return await ledger.estimate_reservation_cost(
            provider=provider,
            model=model,
            system=system,
            user=user,
            purpose=purpose,
            max_output_tokens=max_output_tokens,
        )

    cost_estimator = spend_estimator or estimate
    budget = _RunSpendCap(Decimal(str(max_spend_usd)))
    task_results: list[TaskPassKResult] = []
    completed_trials: list[TrialOutcome] = []
    average_curve: dict[int, float] = {}

    if tracking_uri is not None:
        mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(experiment_name)
    with mlflow.start_run(run_name="passk"):
        mlflow.log_params(
            {
                "n": n,
                "k_min": k_min,
                "k_max": resolved_k_max,
                "tasks": ",".join(fixture_names),
                "max_spend_usd": max_spend_usd,
                "model_provider": provider,
                "model_identifier": model_identifier,
                "fixture_set_version": fixtures[0].fixture_set_version,
                "response_cache_bypassed": True,
            }
        )
        try:
            for fixture in fixtures:
                outcomes: list[TrialOutcome] = []
                for trial_number in range(1, n + 1):

                    def capped_factory(_settings: Settings) -> LLMClient:
                        return _SpendCappedClient(
                            factory(active_settings),
                            provider=provider,
                            budget=budget,
                            estimator=cost_estimator,
                        )

                    try:
                        review = await run_fixture_review(
                            fixture,
                            settings=active_settings,
                            model_identifier=model_identifier,
                            client_factory=capped_factory,
                        )
                    except PassKSpendCapError as exc:
                        mlflow.log_dict(
                            {
                                "task": fixture.name,
                                "trial": trial_number,
                                "status": "aborted",
                                "reason": str(exc),
                                "spend_usd": float(budget.spent_usd),
                                "reserved_usd": float(budget.reserved_usd),
                            },
                            f"trials/{fixture.name}/trial_{trial_number}_aborted.json",
                        )
                        mlflow.log_param("evaluation_status", "aborted_spend_cap")
                        raise
                    if review.unknown_cost_calls:
                        raise PassKSpendCapError(
                            "model-call cost is unknown; stopping pass^k evaluation"
                        )
                    success, reason = grade_fixture_trial(fixture, review.findings)
                    outcome = TrialOutcome(
                        task=fixture.name,
                        trial=trial_number,
                        success=success,
                        reason=reason,
                        findings=[finding.model_dump(mode="json") for finding in review.findings],
                        raw_output_hashes=review.raw_output_hashes,
                        cost_usd=review.known_cost_usd,
                        latency_ms=review.latency_ms,
                    )
                    outcomes.append(outcome)
                    completed_trials.append(outcome)
                    mlflow.log_metric(
                        f"{fixture.name}_trial_success", int(success), step=trial_number
                    )
                    mlflow.log_metric(
                        f"{fixture.name}_trial_cost_usd",
                        review.known_cost_usd,
                        step=trial_number,
                    )
                    mlflow.log_dict(
                        {
                            **outcome.__dict__,
                            "spend_usd_after_trial": float(budget.spent_usd),
                        },
                        f"trials/{fixture.name}/trial_{trial_number}.json",
                    )
                successes = sum(result.success for result in outcomes)
                if require_output_variance:
                    same_output_agents = _same_output_agents(outcomes, n)
                    if same_output_agents:
                        mlflow.log_param("evaluation_status", "invalid_output_variance")
                        mlflow.log_dict(
                            {
                                "trials": [outcome.__dict__ for outcome in completed_trials],
                                "identical_output_agents": same_output_agents,
                                "status": "invalid_output_variance",
                            },
                            "passk-invalid-output-variance.json",
                        )
                        raise PassKOutputVarianceError(same_output_agents, completed_trials)
                curve = passk_curve(successes, n)
                task_results.append(
                    TaskPassKResult(task=fixture.name, successes=successes, trials=n, curve=curve)
                )
                mlflow.log_metric(f"{fixture.name}_successes", successes, step=n)
                for k, value in curve.items():
                    mlflow.log_metric(f"{fixture.name}_passk_{k}", value)
            average_curve = {
                k: sum(task.curve[k] for task in task_results) / len(task_results)
                for k in range(1, n + 1)
            }
            for k, value in average_curve.items():
                mlflow.log_metric(f"mean_passk_{k}", value)
            mlflow.log_dict(
                {
                    "trials": [outcome.__dict__ for outcome in completed_trials],
                    "tasks": [
                        {
                            "task": task.task,
                            "successes": task.successes,
                            "trials": task.trials,
                            "curve": {str(k): value for k, value in task.curve.items()},
                        }
                        for task in task_results
                    ],
                    "average_curve": {str(k): value for k, value in average_curve.items()},
                    "spend_usd": float(budget.spent_usd),
                },
                "passk-results.json",
            )
            mlflow.log_param("evaluation_status", "completed")
        except PassKSpendCapError:
            mlflow.log_dict(
                {
                    "trials": [outcome.__dict__ for outcome in completed_trials],
                    "spend_usd": float(budget.spent_usd),
                    "reserved_usd": float(budget.reserved_usd),
                    "status": "aborted_spend_cap",
                },
                "passk-partial-results.json",
            )
            raise
        except PassKOutputVarianceError:
            raise

    return PassKEvaluationResult(
        trials_per_task=n,
        k_min=k_min,
        k_max=resolved_k_max,
        tasks=task_results,
        average_curve=average_curve,
        spend_usd=float(budget.spent_usd),
        trial_outcomes=completed_trials,
    )


def format_passk_table(result: PassKEvaluationResult) -> str:
    k_values = list(range(result.k_min, result.k_max + 1))
    headers = ["task", "successes"]
    headers.extend(f"pass^{k}" for k in k_values)
    rows = [headers]
    for task in result.tasks:
        row = [task.task, f"{task.successes}/{task.trials}"]
        row.extend(f"{task.curve[k]:.3f}" for k in k_values)
        rows.append(row)
    average_row = ["mean", "—"]
    average_row.extend(f"{result.average_curve[k]:.3f}" for k in k_values)
    rows.append(average_row)
    widths = [max(len(row[column]) for row in rows) for column in range(len(headers))]
    return "\n".join(
        "  ".join(value.ljust(widths[column]) for column, value in enumerate(row)) for row in rows
    )


def _same_output_agents(outcomes: list[TrialOutcome], n: int) -> list[str]:
    agents = [agent.value for agent in REPLAY_AGENTS]
    identical: list[str] = []
    for agent in agents:
        per_trial = [outcome.raw_output_hashes.get(agent, []) for outcome in outcomes]
        if any(len(hashes) != 1 for hashes in per_trial):
            identical.append(f"{agent} (expected one response per trial)")
            continue
        hashes = [items[0] for items in per_trial]
        if len(hashes) == n and len(set(hashes)) == 1:
            identical.append(agent)
    return identical


def format_output_hash_evidence(outcomes: list[TrialOutcome]) -> str:
    agents = sorted({agent for outcome in outcomes for agent in outcome.raw_output_hashes})
    lines: list[str] = []
    for agent in agents:
        entries: list[tuple[int, int, str]] = []
        for outcome in outcomes:
            entries.extend(
                (outcome.trial, index, digest)
                for index, digest in enumerate(outcome.raw_output_hashes.get(agent, []), start=1)
            )
        evidence = "  ".join(
            f"trial{trial}={digest}" if index == 1 else f"trial{trial}.{index}={digest}"
            for trial, index, digest in entries
        )
        distinct = len({digest for _, _, digest in entries})
        lines.append(f"{agent}: {evidence}  distinct={distinct}/{len(entries)}")
    return "\n".join(lines)


def parse_tasks(value: str) -> list[str]:
    return [task.strip() for task in value.split(",") if task.strip()]
