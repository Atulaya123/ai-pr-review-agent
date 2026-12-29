import json

import pytest

from backend.hitl.gate import apply_hitl_gate
from backend.models.enums import AgentType, ReviewOutcome, Severity
from backend.models.findings import Finding
from backend.models.review import DiffFile, ReviewRequest
from backend.orchestrator import nodes
from backend.orchestrator.state import ReviewState
from backend.verification.citations import verify_finding_citation

PATCH = """diff --git a/app.py b/app.py
@@ -8,2 +8,3 @@
 existing = True
-old_call()
+db.execute(query)
"""


def _finding(
    *,
    file_path: str = "app.py",
    line_start: int = 9,
    line_end: int = 9,
    evidence: str | None = None,
) -> Finding:
    return Finding(
        agent_type=AgentType.SECURITY,
        severity=Severity.HIGH,
        category="injection",
        summary="Unsafe query",
        file_path=file_path,
        line_start=line_start,
        line_end=line_end,
        evidence=evidence,
        confidence=0.99,
        rationale="The query is unsafe.",
    )


def test_verifies_path_and_range_and_extracts_evidence_from_diff():
    result = verify_finding_citation(_finding(), [DiffFile(path="app.py", patch=PATCH)])

    assert result.verified is True
    assert result.failures == ()
    assert result.evidence == "db.execute(query)"


@pytest.mark.parametrize(
    ("finding", "repository_files", "expected_failure"),
    [
        (_finding(file_path="missing.py"), None, "could not be verified"),
        (_finding(line_start=20, line_end=20), None, "outside"),
        (_finding(line_start=8, line_end=40), None, "spans 33 lines"),
        (_finding(line_start=9, line_end=8), None, "invalid"),
        (
            _finding(file_path="src/helper.py", line_start=2, line_end=2, evidence="return None"),
            {"src/helper.py": "def helper():\n    return None"},
            None,
        ),
    ],
)
def test_verifier_handles_invalid_and_repository_citations(
    finding: Finding,
    repository_files: dict[str, str] | None,
    expected_failure: str | None,
):
    result = verify_finding_citation(
        finding, [DiffFile(path="app.py", patch=PATCH)], repository_files
    )

    if expected_failure is None:
        assert result.verified is True
    else:
        assert result.verified is False
        assert any(expected_failure in failure for failure in result.failures)


def test_rejects_non_repository_relative_citation_path():
    result = verify_finding_citation(
        _finding(file_path="../secret.py"), [DiffFile(path="app.py", patch=PATCH)]
    )

    assert result.verified is False
    assert "repository-relative" in result.failures[0]


def test_pr15_mcp_init_citation_is_rejected_independent_of_confidence() -> None:
    repository_files = {
        "backend/mcp_server/__init__.py": "",
        "backend/mcp_server/server.py": (
            "async def retrieve_context():\n"
            "    return None\n"
            "\n"
            "async def get_findings():\n"
            "    return None\n"
        ),
    }
    finding = _finding(
        file_path="backend/mcp_server/__init__.py",
        line_start=1,
        line_end=1,
    ).model_copy(update={"confidence": 0.78})
    result = verify_finding_citation(
        finding,
        [DiffFile(path="backend/mcp_server/server.py", patch=PATCH)],
        repository_files,
    )

    assert finding.confidence == 0.78
    assert "async def retrieve_context" in repository_files["backend/mcp_server/server.py"]
    assert "async def get_findings" in repository_files["backend/mcp_server/server.py"]
    assert result.verified is False
    assert any("outside" in failure for failure in result.failures)


async def test_verification_failure_lowers_confidence_before_existing_hitl_gate(
    monkeypatch: pytest.MonkeyPatch,
):
    request = ReviewRequest(
        repo="acme/demo",
        pr_number=1,
        head_sha="abc123",
        files=[DiffFile(path="app.py", patch=PATCH)],
    )
    finding = _finding(file_path="missing.py")
    emitted_events: list[str] = []

    async def record_event(*args, **kwargs) -> None:
        emitted_events.append(args[2])

    monkeypatch.setattr(nodes, "emit_agent_event", record_event)
    state: ReviewState = {
        "request": request,
        "retrieved_context": "",
        "security_findings": [finding],
        "quality_findings": [],
        "tests_findings": [],
        "docs_findings": [],
        "findings": [],
        "overall_confidence": 1.0,
        "outcome": ReviewOutcome.APPROVED,
    }

    result = await nodes.aggregate_node(state)

    assert result["findings"][0].confidence == 0.0
    assert result["overall_confidence"] == 0.0
    assert result["outcome"] == ReviewOutcome.ESCALATED
    assert result["outcome"] == apply_hitl_gate([finding.model_copy(update={"confidence": 0.0})])[1]
    assert emitted_events[0] == "finding.verification_failed"


SQLI_PATCH = """diff --git a/app.py b/app.py
@@ -1,1 +1,4 @@
 def get_user(user_id):
+    query = f"SELECT * FROM users WHERE id = {user_id}"
+
+    return db.execute(query)
"""


@pytest.mark.parametrize(
    "model_evidence",
    [
        "query = f'SELECT * FROM users WHERE id = {user_id}'",
        "query = f'SELECT * FROM accounts WHERE id = {user_id}'",
        None,
    ],
)
def test_original_sql_injection_case_verifies_and_model_quote_is_never_used(model_evidence):
    result = verify_finding_citation(
        _finding(line_start=2, line_end=2, evidence=model_evidence),
        [DiffFile(path="app.py", patch=SQLI_PATCH)],
    )

    assert result.verified is True
    assert result.evidence == '    query = f"SELECT * FROM users WHERE id = {user_id}"'


def test_citation_of_only_blank_lines_fails():
    result = verify_finding_citation(
        _finding(line_start=3, line_end=3), [DiffFile(path="app.py", patch=SQLI_PATCH)]
    )

    assert result.verified is False
    assert result.evidence is None
    assert any("whitespace" in failure for failure in result.failures)


async def test_aggregator_replaces_model_quote_with_cited_source_text(
    monkeypatch: pytest.MonkeyPatch,
):
    request = ReviewRequest(
        repo="acme/demo",
        pr_number=1,
        head_sha="abc123",
        files=[DiffFile(path="app.py", patch=SQLI_PATCH)],
    )
    fabricated = "query = f'SELECT * FROM users WHERE uid = {user_id}'"
    verified = _finding(line_start=2, line_end=2, evidence=fabricated)
    unverifiable = _finding(line_start=9, line_end=9, evidence=fabricated)

    async def record_event(*args, **kwargs) -> None:
        return None

    monkeypatch.setattr(nodes, "emit_agent_event", record_event)
    state: ReviewState = {
        "request": request,
        "retrieved_context": "",
        "security_findings": [verified, unverifiable],
        "quality_findings": [],
        "tests_findings": [],
        "docs_findings": [],
        "findings": [],
        "overall_confidence": 1.0,
        "outcome": ReviewOutcome.APPROVED,
    }

    result = await nodes.aggregate_node(state)
    by_line = {finding.line_start: finding for finding in result["findings"]}

    assert by_line[2].confidence == verified.confidence
    assert by_line[2].evidence == '    query = f"SELECT * FROM users WHERE id = {user_id}"'
    assert by_line[9].confidence == 0.0
    assert by_line[9].evidence is None


def test_parser_drops_model_quoted_evidence():
    from backend.agents.base_agent import SpecialistAgent
    from backend.models.enums import AgentType as Agent
    from backend.tools.llm_client import MockLLMClient

    agent = SpecialistAgent(Agent.SECURITY, MockLLMClient(), model="mock")
    request = ReviewRequest(
        repo="acme/demo", pr_number=1, head_sha="abc", files=[DiffFile(path="app.py", patch=PATCH)]
    )
    raw = json.dumps(
        {
            "findings": [
                {
                    "severity": "HIGH",
                    "category": "injection",
                    "summary": "s",
                    "file_path": "app.py",
                    "line_start": 9,
                    "line_end": 9,
                    "evidence": "fabricated quote",
                    "confidence": 0.9,
                    "rationale": "r",
                }
            ]
        }
    )

    assert agent._parse_findings(raw, request)[0].evidence is None


def test_citation_eval_set_accepts_all_genuine_and_never_displays_fabricated_text():
    from backend.evaluation.citation_eval import (
        displayed_evidence_current,
        fabricated_text_displayed,
        score,
        verify_current,
    )

    assert score(verify_current).fn == 0
    assert fabricated_text_displayed(displayed_evidence_current) == ()
