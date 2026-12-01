# AI PR Review Agent

**Live and publicly triggerable: https://aipr-review-agent.onrender.com** — fork this repo,
open a PR against it, and watch four AI specialists review it for real. No laptop required;
see [example #5](https://github.com/Atulaya123/ai-pr-review-agent/pull/5) for a real run,
[example #9](https://github.com/Atulaya123/ai-pr-review-agent/pull/9) specifically for RAG
grounding — the finding quotes `ARCHITECTURE.md`'s reliability invariant near verbatim, not
generic advice — or [example #10](https://github.com/Atulaya123/ai-pr-review-agent/pull/10)
for the same grounding re-confirmed live after adding Redis-backed checkpointing and hybrid
retrieval, against Render's actual managed Redis, not just a local one.
[Example #14](https://github.com/Atulaya123/ai-pr-review-agent/pull/14) added an MCP server
(merged, live in this repo) but its own review is the one that found Groq's free-tier 8000
tokens/minute ceiling — a real production limit, not a code bug, documented in
`docs/INTERVIEW_PREP.md`'s bug list. [Example #15](https://github.com/Atulaya123/ai-pr-review-agent/pull/15),
a deliberately small follow-up PR, reproduced the confidence-gate hallucination behavior on
demand: a finding citing a file that doesn't contain the symbol it describes, escalated to a
human at 0.78 confidence instead of posted — the gate calibrated in #13 catching a second,
independent instance of the same failure shape.

A production-grade AI pull-request review agent: four specialist reasoners (security,
quality, tests, docs) fan out over a diff in parallel via LangGraph, each grounded in
retrieved codebase context, merged by a confidence-weighted HITL aggregator, with every
action written to an events spine. Full design rationale in [`pr-review-agent.html`](pr-review-agent.html).

Built with the [genesis-kit](https://github.com/ayush488-glitch/genesis-kit) ritual — see
[`.genesis/`](.genesis/) for the cognitive design, invariants, and milestone plan this was
built against.

**Docs:** [`docs/LEARN_THE_STACK.md`](docs/LEARN_THE_STACK.md) (start here if any tool in this
repo is unfamiliar — a from-zero primer on every technology used, in plain English) ·
[`docs/SETUP.md`](docs/SETUP.md) (step-by-step credential setup, local + free deployment) ·
[`docs/ARCHITECTURE_DECISIONS.md`](docs/ARCHITECTURE_DECISIONS.md) (tech stack & design
trade-offs, with what was given up) · [`docs/INTERVIEW_PREP.md`](docs/INTERVIEW_PREP.md)
(Q&A defense of this project, including real bugs found while building it)

## Status

**Live and deployed.** The full pipeline (webhook → queue → 4-agent LangGraph fan-out →
confidence-weighted HITL gate → posted review) runs on Render's free tier using Groq's free
API (`openai/gpt-oss-120b`) for reasoning — genuinely triggerable by anyone, not just a
local demo. RAG grounding runs on the deployed instance too: Groq has no embeddings API, so
`EMBEDDING_PROVIDER=gemini` (`gemini-embedding-001`, truncated to 768 dims to match
`code_chunks.embedding`) covers just that one call, on Gemini's no-card free tier — Groq
still does all the LLM reasoning. `LLM_PROVIDER` and `EMBEDDING_PROVIDER` stay independently
configurable: clone the repo and run `ollama` locally for a zero-external-dependency path
instead, or set `EMBEDDING_PROVIDER=openai` if you'd rather pay for OpenAI's embeddings.
See `.genesis/PLAN.md` for remaining scope (M3 dashboard/economics, M4 fault-injection tests).

## Architecture at a glance

```
GitHub PR → FastAPI ingress (HMAC + idempotency) → Redis/ARQ queue → ARQ worker
  → LangGraph orchestrator (checkpoints every superstep to Redis — see redis_checkpointer.py)
      ─┬─ security agent  ─┐
       ├─ quality agent   ─┤→ aggregator (dedup, confidence, HITL gate) ─┬→ GitHub review (posted)
       ├─ tests agent     ─┤                                            └→ GitHub comment + label
       └─ docs agent      ─┘                                               (needs-human-review, if escalated)
  → agent_events (business-level audit/cost ledger) + pr_review_records/finding_records (truth)
    in Postgres/Tiger Cloud, plus optional LangSmith tracing (execution-level: per-node
    latency/tokens/errors on the LangGraph run itself — AIPR_LANGSMITH_TRACING=true)
```

## Run the M1 demo (no credentials needed)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt

docker compose up -d          # Postgres on :5544, Redis on :6480 (non-standard ports —
                               # see docker-compose.yml if 5432/6379 are already in use on your machine)
PYTHONPATH=. python -m scripts.init_db

PYTHONPATH=. python -m pytest backend/tests/ -v -c backend/pytest.ini
```

All 39 tests should pass, including `test_pipeline_flags_sql_injection_and_blocks` — the
real end-to-end path: a fixture diff with an unparameterized SQL query goes through the
actual LangGraph graph (mock LLM client, zero network calls) and comes back with a
`CRITICAL` finding and a `CRITICAL_BLOCK` outcome.

### Run it as a live server + worker

```bash
cp .env.example .env   # defaults already point at the docker-compose services

PYTHONPATH=. uvicorn backend.api.main:app --reload --port 8000   # terminal 1
PYTHONPATH=. arq backend.job_queue.arq_worker.WorkerSettings     # terminal 2
```

```bash
curl localhost:8000/health
# webhook requires a valid HMAC signature — see backend/tests/test_webhook_verify.py
# for how to construct one, or wait for M2's real GitHub App delivery.
curl localhost:8000/api/reviews/<review_id>   # after a job has run
```

## Getting to a live demo

Full step-by-step in `docs/SETUP.md`. Summary:

1. **GitHub App** (webhook + posting reviews) → `GITHUB_APP_ID`, `GITHUB_WEBHOOK_SECRET`,
   `GITHUB_PRIVATE_KEY_PATH` (local) or `GITHUB_PRIVATE_KEY` (deployed — raw PEM content,
   since free hosts have an ephemeral filesystem)
2. **Tiger Cloud** (the database — free trial, no card) → `TIGER_DATABASE_URL`, then run
   `scripts/migrations/2026-06-tiger-init.sql` against it. Its IP allowlist needs to permit
   whatever's connecting — your own IP for local dev, opened up entirely for a host with no
   static IP (most free tiers, including Render's)
3. **LLM**: `ollama` (free, local) or `groq` (free, hosted — what the deployed instance uses
   for reasoning) or `openai`/`anthropic`
4. **Embeddings** (separate from LLM choice — RAG grounding needs this too): `ollama` (free,
   local, `nomic-embed-text`) or `gemini` (`gemini-embedding-001`, free tier, no card — what
   the deployed instance uses, since Groq has no embeddings API of its own) or `openai`
   (`text-embedding-3-small`, paid)

Put local credentials in `.env` (gitignored) — never in source, never committed. Deployed
credentials go in the hosting platform's own environment variable UI (see `render.yaml`).

## Project layout

See `.genesis/DONE.html` section 4 and `pr-review-agent.html` section 4.2 for the full
module map. `backend/memory/` implements real hybrid retrieval (pgvector cosine
similarity fused with Postgres full-text search over `code_chunks.content_tsv`, via
Reciprocal Rank Fusion) against this project's own architecture rules, ingested via
`scripts/ingest_docs.py`. Embeddings are provider-swappable independent of the LLM: local
runs use Ollama (`nomic-embed-text`), the deployed instance uses Gemini
(`gemini-embedding-001`, free tier) since Groq — its LLM provider — has no embeddings API.

Deployed evidence from PR #16 on 2026-11-05: the review query returned 6 vector candidates,
0 full-text candidates, 0 overlap, and 5 fused results. That query was vector-only; the
hybrid implementation does not establish that both lanes contribute on every query.
Sparse ranking uses PostgreSQL `ts_rank`, not BM25.

The sparse query now uses at most 24 OR-connected lexical terms, prioritizing identifiers
and path components, then frequent changed-text terms. Dense retrieval still embeds the
whole diff. `SPARSE_QUERY_MODE=whole_document` restores the old boolean query for comparison;
the default is `bounded_or`. Query rules and mode are recorded in behavior manifests.

Run `python -m scripts.compare_sparse_retrieval` with local Compose PostgreSQL running and
development dependencies installed. It persists MLflow runs in `.mlflow/sparse-comparison.db`
and a report in `.mlflow/sparse-comparison.json`. Against the six checked-in architecture
chunks, the three existing replay fixtures yielded zero sparse candidates with the old query;
the bounded query retrieved `reliability_layer_required` for `known_bad` and left the other
two unchanged. Vector ordering is synthetic and fixed, and model outputs are recorded/fixed:
this measures local retrieval behavior, not improved live-model finding quality or production
corpus equivalence. Confidence, finding quality, escalation, and replay cost were unchanged.

## Nightly knowledge-base refresh (Airflow)

`scripts/ingest_docs.py` was a manual, one-shot script. `airflow/dags/knowledge_base_refresh.py`
turns the same ingestion into a scheduled, retryable, observable pipeline over that same
underlying code (it orchestrates the existing scripts/functions, it doesn't reimplement them):

```
fetch_repo_docs → parse_and_chunk → embed_batch → upsert_index → run_eval → gate
```

Runs `@daily` with `catchup=False` — the source is "current state of this repo's architecture
docs," not a time-partitioned dataset, so there's no historical interval to backfill; re-running
for a past date would just re-embed the same six invariants again.

**Idempotency** is keyed on a content hash, not just on `(repo, path, chunk_index)`. The existing
unique index already prevents duplicate *rows*; `scripts/migrations/2026-09-content-hash.sql`
adds a generated `content_hash` column so `embed_batch` can skip calling the embeddings API
entirely for chunks whose content hasn't changed since the last run — re-running the DAG twice
in a row with no source changes costs zero embedding calls, not just zero duplicate writes.

**The eval gate** runs the same `backend/evaluation/runner.py` functions `scripts/run_eval.py`
uses, but only fails the DAG on retrieval regressions (`recall@3`, `MRR`) — those are pure
vector-math over what this run just ingested, so a drop is a real signal. The generation metrics
(LLM-as-judge faithfulness/relevance) are computed and logged every run too, but they run against
a fixed adversarial fixture unrelated to today's ingested content, so gating the DAG on them would
be gating on judge noise rather than anything this run actually touched.

## Prompt configuration comparison

Evaluation development dependencies include RAGAS 0.4.3. The joint generation-fixture
scorecard emits Recall@3, MRR, the two existing judge rubrics, and RAGAS faithfulness,
answer relevancy, context precision and context recall with per-metric applicability
and denominators. Missing reference labels are `not_applicable`, not zero.
`scripts.compare_replays --judge-metrics` enables these judges for both MLflow
configurations; without that option, eligible judge metrics are explicitly unavailable.
Judge generations and evaluation embeddings reserve against the separate judge ledger.
Embedding adapters currently expose vectors but no usage, so their cost is recorded as
unknown. Local tests exercise the actual RAGAS algorithms with scripted judges and
synthetic embeddings; no live RAGAS quality scores have been verified.

GitHub Actions runs `mypy backend`, `black --check backend scripts`, and the full test
suite (`pytest -q --junitxml=...`) on pushes and pull requests. A separate notification
job creates a GitHub issue assigned to the repository owner after a failing run on a push
or same-repository pull request; it runs on a fresh runner and does not check out or execute
the PR code. Fork pull requests are excluded because their GitHub token cannot create
issues.

The required `AIPR Review Verdict` check name is historical: **success means the review
completed with a valid parsed response, not that the review found no issues or had a
non-blocking outcome**. It is green for outcomes such as `critical_block`; a model-parse
failure makes it fail. Read the posted review for findings and severity—the check is a
completion gate, not a findings/verdict signal.

To compare a candidate specialist prompt with the current prompt on the same recorded fixture
inputs, install `backend/requirements-dev.txt`, configure the active provider and its required
credentials, then run:

```bash
PYTHONPATH=. python -m scripts.compare_replays \
  --agent security \
  --candidate-prompt /path/to/candidate-security.txt
mlflow ui --backend-store-uri sqlite:///mlflow.db
```

Each MLflow run stores an immutable behavior manifest, prompt hashes, per-fixture findings, and
separate finding-quality, escalation, latency, cost, and coverage metrics. This comparison makes
live model calls; only the replay suite is provider-free.

Groq reviews estimate the complete prompt plus output allowance before dispatch and chunk
oversized diffs at file boundaries. All chunks are reviewed and findings deduplicated. Redis
coordinates estimated token reservations across specialists and workers; rate-limit waiting
is recorded separately from model-call time. A file that cannot fit by itself fails explicitly
rather than being split or omitted. `GROQ_TOKENS_PER_MINUTE` defaults to 8000 and
`REVIEW_JOB_TIMEOUT_S` to 1800 so paced reviews are not killed by ARQ's shorter default.
The PR #14 regression uses its original 12 file patches with synthetic responses: two chunks
per specialist, eight calls total, without live providers.

No Docker needed to run this locally — see [`airflow/README.md`](airflow/README.md) for the
exact setup (a plain venv + `airflow standalone`), which was used to verify the DAG parses and
executes under real Airflow 3.1 before this was written up here.

## Human-in-the-loop escalation

Below-threshold confidence (`ReviewOutcome.ESCALATED`, see decision #8 in
`ARCHITECTURE_DECISIONS.md`) doesn't post a review — the specialists weren't
confident enough for that. Instead `GitHubClient.request_human_review()` posts
a PR comment (explicitly framed as leads for a human, not this bot's verdict)
and applies a `needs-human-review` label, so the PR itself is the queue:
`is:pr label:needs-human-review` finds everything awaiting a human. A matching
`HITLReview` row is also written for a durable audit trail independent of
GitHub's own history.

Live-tested this deliberately rather than assuming it works. Two attempts at
triggering `ESCALATED`
([#11](https://github.com/Atulaya123/ai-pr-review-agent/pull/11),
[#12](https://github.com/Atulaya123/ai-pr-review-agent/pull/12)) with
progressively more ambiguous/subjective code both came back `REQUEST_CHANGES`
at 90%+ confidence — the old default threshold, 0.75, was so far below what
the deployed model (Groq `openai/gpt-oss-120b`) actually self-reports (every
finding across those 4 PRs landed in 0.90-0.99) that `ESCALATED` was
structurally unreachable. `HITL_CONFIDENCE_THRESHOLD` is now **0.93**,
calibrated against that measured range — see decision #8 in
`ARCHITECTURE_DECISIONS.md` for the full data. Re-running #11's exact
scenario after deploying the new threshold
([#13](https://github.com/Atulaya123/ai-pr-review-agent/pull/13)) confirmed
it actually works, not just on paper: `needs-human-review` label applied, and
a "Needs human review — overall confidence 0.70" comment posted instead of a
formal review.

## MCP server (Phase 1)

`backend/mcp_server/` exposes this project's own retrieval and findings-lookup as MCP
tools over Streamable HTTP, mounted at `/mcp` on the same FastAPI app — not a separate
process, since Render's free tier has no background-worker service type. Two read-only
tools ship: `retrieve_context(repo, query, top_k)` (the same hybrid RRF retrieval used
at review time) and `get_findings(repo, pr_number)` (a plain DB read). Gated by
`MCP_SHARED_SECRET`; unset means `/mcp` isn't mounted at all, not left open —
`retrieve_context` already costs a real embedding call and `daily_budget_usd` still
isn't enforced. `review_diff` (the expensive tool, full 4-specialist fan-out) is
deliberately not exposed yet — Phase 2 gates it behind OAuth 2.1 + PKCE + audience-bound
tokens validated against GitHub's own authorization server.

## Tests

```bash
PYTHONPATH=. python -m pytest backend/tests/ -v -c backend/pytest.ini   # 39 tests
PYTHONPATH=. mypy backend --ignore-missing-imports                      # clean
```

Tests run against a separate `aipr_review_test` database (auto-created), never the dev
database used for manual demos — the test fixtures drop all tables on teardown.

## Runtime review controls

Controls are a validated JSON document at `aipr:runtime_controls` in the existing Redis.
They are not cached: each specialist checks before dispatch, the aggregator checks at
the gate, and the worker checks immediately before GitHub side effects.

```bash
python -m scripts.runtime_controls                     # read current flags and version hash
python -m scripts.runtime_controls --posting disabled  # no GitHub reviews, comments or labels
python -m scripts.runtime_controls --force-hitl on      # every finding enters the human queue
python -m scripts.runtime_controls --disable-specialist docs
python -m scripts.runtime_controls --posting enabled --force-hitl off --disable-specialist none
```

Run with the deployed service's Redis configuration through your authorized operational
environment; do not paste credentials into commands or logs. Updates preserve other flags
and use Redis WATCH to prevent lost concurrent edits. No redeploy is needed. Already
dispatched model calls or GitHub requests are not cancelled. Posting suppression leaves
review execution, database records and the human queue intact. Force-HITL preserves the
calibrated threshold and minimum-confidence calculation; a review with no findings has
nothing to enqueue. A disabled specialist is recorded explicitly, not counted as reviewed.

An absent control document uses the normal defaults (posting on, force-HITL off, all
specialists enabled). Do not delete the document to reset it: use the command above.
Unreadable or invalid control data disables posting and forces HITL while recording the
unavailable state. Redis authorization/durability and production flag toggles are not
verified by the local tests. Control values and their hash accompany dispatch/gate events
and structured logs; the behavior manifest hashes the control rules, not an assumed
production flag snapshot.

### Configuration audit (Item 11)

**Unread settings:** none among the 28 declared `Settings` fields, including the new
control-read timeout. This is a static attribute-read audit excluding tests and manifest
serialization, not a claim that every configured production path has been exercised.
Conditional credentials are read only for their selected provider; LangSmith requires
both its enable flag and key. `get_settings()` caches environment settings, so changing an
environment variable does not update a running process; only the Redis controls above
are hot-readable.

**Hard-coded behavior candidates, still outstanding:**

- Model identifiers: the provider-to-model mapping in `backend/agents/base_agent.py`.
- Retrieval sizing/scoring: context `top_k=5`, lane size `20`, and RRF damping `60`
  in `backend/memory/context_retriever.py` and `backend/memory/tiger_client.py`.
- Sparse term cap `24` and selection rules in `backend/memory/sparse_query.py`.
- External-call deadlines: `20` seconds generally, `90` seconds for generation, and
  `30` seconds for local embeddings in `backend/reliability/timeout.py` and
  `backend/memory/embedder.py`.
- Retry policy: three attempts, half-second initial backoff and jitter in
  `backend/reliability/retry.py` and `backend/agents/base_agent.py`.
- Circuit breaking: five failures, thirty-second reset, and process-wide scope in
  `backend/reliability/circuit_breaker.py` and `backend/agents/base_agent.py`.
- Deployment/integration defaults: local Ollama endpoints, GitHub API URL/JWT lifetime,
  and handled PR actions in `backend/tools/llm_client.py`,
  `backend/memory/embedder.py`, `backend/integrations/github_client.py`, and
  `backend/webhook_receiver/router.py`.

These are audit findings, not newly advertised settings. The calibrated HITL policy,
guardrail patterns and citation rules remain deliberate, versioned policy rather than
being casually exposed as incident-response knobs.
