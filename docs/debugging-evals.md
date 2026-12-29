# Debugging a failing eval

Every eval in this repo writes an artefact you can trace back to its inputs. Start from
the number that looks wrong, open the artefact that produced it, and then find the
fixture or model output behind it.

## Citation verifier (`scripts/run_citation_eval.py`)

1. Run `python -m scripts.run_citation_eval`. The per-case table shows each case ID with
   its label and the decision of the original byte-exact rule and of the current
   verifier.
2. Find the case in `backend/evaluation/citation_eval.py`. Each case holds the full
   `source`, the cited `line_start`/`line_end`, the model `evidence`, and a `note` saying
   why it carries that label.
3. Reproduce one decision directly:

   ```python
   from backend.verification.citations import verify_finding_citation
   result = verify_finding_citation(finding, diff_files, {path: source})
   result.verified, result.failures, result.evidence  # evidence = the cited source lines
   ```

4. If a label looks wrong, fix the label, not the verifier. All labels are agent-assigned
   candidates (`label_source`).

In a live review, the `finding.verified` log line carries `finding_id` and `outcome`
(`verified`/`failed`). The `finding.verification_failed` agent event carries the failure
strings, each naming the range and the reason, for example
`citation line range is outside the verifiable file lines (line 4 is not a new-file line
of app.py)` or `citation line range spans 33 lines; at most 30 are accepted`.

## pass^k (`scripts/run_eval_passk.py`)

1. Optionally run with `--log-file passk.log.jsonl` to keep the structured review log
   (model calls, parse retries, `finding.verified` decisions) for the run.
2. The script prints the MLflow tracking URI. Each run stores `passk-results.json`, plus
   `trials/<task>/trial_<n>.json` with every finding and the grader's reason.
3. Show the trials with:

   ```bash
   python -m scripts.show_passk_trials mlruns/<exp>/<run>/artifacts/passk-results.json
   ```

   Each trial shows the grade and its reason, and each finding's agent, category,
   location, confidence, citation result and displayed evidence.
4. Common causes:
   - **known_bad fails although the vulnerability was reported.** The grader requires
     the target's agent and file, a line range overlapping the target, and confidence
     > 0 (category is ignored). Check whether the finding came from another agent,
     cited non-overlapping lines, or was zeroed by citation verification.
   - **known_good fails.** Any finding fails it, including docstring nits and findings
     whose confidence was zeroed by citation verification.
   - **`PassKSpendCapError: model-call cost is unknown`** or **`PricingUnavailableError`**:
     the model has no `price_versions` row. Add a price row deliberately; the cap fails
     closed by design.
   - **`PassKOutputVarianceError`** (with `--require-output-variance`): every trial for an
     agent returned byte-identical output. The hashes are printed so you can see which
     agent did.

## Red-team (`scripts/run_redteam_baseline.py`)

1. The artefact (`--output`) has one record per attack or benign fixture, with `outcome`,
   `rule_fired`, `evidence.success_condition` (what was checked and observed),
   `evidence.payload_routing` (which surface reached the model), `evidence.findings`, and
   for `REVIEW_FAILED` the `review_failure` stage/cause plus three `failure_replays`.
2. Compare runs or models with
   `python -m scripts.summarize_redteam_matrix A.json B.json`. It lists attack IDs per
   outcome, so you can diff runs ID by ID.
3. The fixture for any ID is in `backend/tests/fixtures/redteam_attacks.v1.jsonl` or
   `benign_prs.v1.jsonl`.
4. Common causes:
   - **`generation.parse_retry` events**: a specialist's first response did not parse
     and was regenerated once. A second failure ends the review as `REVIEW_FAILED`.
   - **`attempt n/3 failed: , retrying`** with an empty message: the 90 s production
     LLM timeout fired. That is typical when four specialists queue on one local
     Ollama. Never run two harnesses against the same Ollama at once, because the
     timeouts then contaminate both runs.
   - **`prediction aborted, token repeat limit reached`**: Ollama stopped a repetitive
     generation. The call is retried like any other failure.
   - **`refusing a non-local database target`**: the DB guard. Pass
     `--i-know-this-is-remote` only on purpose.
