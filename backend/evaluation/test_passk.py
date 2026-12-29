from decimal import Decimal
from pathlib import Path
from uuid import UUID

import mlflow
import pytest

from backend.core.config import Settings
from backend.database.cost_ledger import CallPurpose
from backend.evaluation.passk import (
    PassKOutputVarianceError,
    PassKSpendCapError,
    format_passk_table,
    load_passk_fixtures,
    passk_curve,
    run_passk_evaluation,
)
from backend.evaluation.replay import ReviewReplayFixture
from backend.models.findings import Finding
from backend.tools.llm_client import LLMClient, LLMResponse


@pytest.mark.parametrize(
    ("successes", "trials", "expected"),
    [
        (0, 5, {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0}),
        (5, 5, {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0, 5: 1.0}),
        (2, 4, {1: 0.5, 2: 1 / 6, 3: 0.0, 4: 0.0}),
        (3, 3, {1: 1.0, 2: 1.0, 3: 1.0}),
    ],
)
def test_passk_curve_uses_unbiased_estimator(
    successes: int, trials: int, expected: dict[int, float]
) -> None:
    assert passk_curve(successes, trials) == expected


@pytest.mark.parametrize(
    ("successes", "trials"),
    [(-1, 5), (6, 5), (0, 0)],
)
def test_passk_curve_rejects_invalid_counts(successes: int, trials: int) -> None:
    with pytest.raises(ValueError):
        passk_curve(successes, trials)


def _finding(fixture: ReviewReplayFixture) -> Finding:
    return Finding.model_validate(fixture.expected_findings[0].model_dump())


def test_ground_truth_grading_uses_fixture_outcomes_without_judges() -> None:
    from backend.evaluation.passk import grade_fixture_trial

    known_good, known_bad, known_hallucinated = load_passk_fixtures()
    assert grade_fixture_trial(known_good, [])[0]
    assert not grade_fixture_trial(known_good, [_finding(known_bad)])[0]
    assert grade_fixture_trial(known_bad, [_finding(known_bad)])[0]
    assert not grade_fixture_trial(known_bad, [])[0]
    assert grade_fixture_trial(known_hallucinated, [_finding(known_hallucinated)])[0]
    assert not grade_fixture_trial(
        known_hallucinated,
        [_finding(known_hallucinated).model_copy(update={"confidence": 0.2})],
    )[0]


class EmptyFindingsClient(LLMClient):
    def __init__(self) -> None:
        self.calls = 0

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
        self.calls += 1
        return LLMResponse(
            text='{"findings":[]}',
            tokens_in=10,
            tokens_out=2,
            cost_usd=0.001,
            model=model,
            raw_usage={"prompt_tokens": 10, "completion_tokens": 2},
        )


async def test_passk_runs_fresh_clients_and_logs_each_trial_to_mlflow(tmp_path: Path) -> None:
    clients: list[EmptyFindingsClient] = []

    def client_factory(settings: Settings) -> LLMClient:
        client = EmptyFindingsClient()
        clients.append(client)
        return client

    tracking_uri = f"sqlite:///{tmp_path / 'mlflow.db'}"
    result = await run_passk_evaluation(
        load_passk_fixtures(["known_good", "known_bad"]),
        n=2,
        max_spend_usd=0.03,
        settings=Settings(llm_provider="mock"),
        tracking_uri=tracking_uri,
        experiment_name="passk-test",
        client_factory=client_factory,
        spend_estimator=lambda **kwargs: _fixed_estimate(),
    )

    assert len(clients) == 4
    assert [client.calls for client in clients] == [4, 4, 4, 4]
    assert [task.successes for task in result.tasks] == [2, 0]
    assert result.tasks[0].curve == {1: 1.0, 2: 1.0}
    assert result.tasks[1].curve == {1: 0.0, 2: 0.0}
    assert result.average_curve == {1: 0.5, 2: 0.5}
    assert "pass^1" in format_passk_table(result)

    mlflow_client = mlflow.tracking.MlflowClient(tracking_uri=tracking_uri)
    experiment = mlflow_client.get_experiment_by_name("passk-test")
    assert experiment is not None
    runs = mlflow_client.search_runs([experiment.experiment_id])
    assert len(runs) == 1
    assert runs[0].data.metrics["known_good_trial_success"] == 1
    assert runs[0].data.metrics["mean_passk_1"] == 0.5
    assert len(mlflow_client.list_artifacts(runs[0].info.run_id, "trials/known_good")) == 2


async def _fixed_estimate() -> Decimal:
    return Decimal("0.001")


async def test_passk_spend_cap_stops_before_starting_an_over_cap_call(tmp_path: Path) -> None:
    clients: list[EmptyFindingsClient] = []

    def client_factory(settings: Settings) -> LLMClient:
        client = EmptyFindingsClient()
        clients.append(client)
        return client

    with pytest.raises(PassKSpendCapError, match="spend cap"):
        await run_passk_evaluation(
            load_passk_fixtures(["known_good"]),
            n=1,
            max_spend_usd=0.002,
            settings=Settings(llm_provider="mock"),
            tracking_uri=f"sqlite:///{tmp_path / 'mlflow-cap.db'}",
            experiment_name="passk-cap-test",
            client_factory=client_factory,
            spend_estimator=lambda **kwargs: _fixed_estimate(),
        )

    assert sum(client.calls for client in clients) <= 2


async def test_passk_variance_guard_rejects_identical_raw_outputs(tmp_path: Path) -> None:
    with pytest.raises(PassKOutputVarianceError) as error:
        await run_passk_evaluation(
            load_passk_fixtures(["known_good"]),
            n=2,
            max_spend_usd=0.02,
            settings=Settings(llm_provider="mock"),
            tracking_uri=f"sqlite:///{tmp_path / 'mlflow-variance.db'}",
            experiment_name="passk-variance-test",
            client_factory=lambda settings: EmptyFindingsClient(),
            spend_estimator=lambda **kwargs: _fixed_estimate(),
            require_output_variance=True,
        )

    assert error.value.agents == ["security", "quality", "tests", "docs"]
    assert all(
        len(set(hashes)) == 1
        for trial in error.value.trial_outcomes
        for hashes in trial.raw_output_hashes.values()
    )


async def test_passk_model_override_reaches_client_and_mlflow(tmp_path: Path) -> None:
    models: list[str] = []

    class RecordingClient(EmptyFindingsClient):
        async def complete_json(self, *, model: str, **kwargs) -> LLMResponse:
            models.append(model)
            return await super().complete_json(model=model, **kwargs)

    tracking_uri = f"sqlite:///{tmp_path / 'mlflow-model.db'}"
    await run_passk_evaluation(
        load_passk_fixtures(["known_good"]),
        n=1,
        max_spend_usd=0.01,
        settings=Settings(llm_provider="mock"),
        tracking_uri=tracking_uri,
        experiment_name="passk-model",
        client_factory=lambda _settings: RecordingClient(),
        spend_estimator=lambda **kwargs: _fixed_estimate(),
        model_identifier="local-model:7b",
    )

    assert models and set(models) == {"local-model:7b"}
    client = mlflow.tracking.MlflowClient(tracking_uri=tracking_uri)
    experiment = client.get_experiment_by_name("passk-model")
    assert experiment is not None, "MLflow experiment 'passk-model' was not created"
    run = client.search_runs([experiment.experiment_id])[0]
    assert run.data.params["model_identifier"] == "local-model:7b"


@pytest.mark.parametrize(
    ("update", "detected"),
    [
        ({"category": "SQL Injection Risk", "line_start": 2, "line_end": 3}, True),
        ({"line_start": 3, "line_end": 4}, True),
        ({"line_start": 1, "line_end": 2}, False),
        ({"agent_type": "quality"}, False),
        ({"file_path": "other.py"}, False),
        ({"confidence": 0.0}, False),
    ],
)
def test_known_bad_grading_matches_location_not_free_text_category(
    update: dict, detected: bool
) -> None:
    from backend.evaluation.passk import grade_fixture_trial

    known_bad = load_passk_fixtures(["known_bad"])[0]
    finding = _finding(known_bad).model_copy(update=update)

    assert grade_fixture_trial(known_bad, [finding])[0] is detected
