# Citation verifier: fix and measurement (2026-12-29)

Follow-up to the [citation-verification false negative](findings.md): a correct CRITICAL
SQL-injection finding was zeroed because the model quoted `f'...'` where the source had
`f"..."`.

## Labelling disclosure

**All 45 labels in this evaluation are agent-assigned candidates, not human labels.** They
were written by an AI coding agent and every case carries
`label_source = "agent-assigned-candidate"` in
[`backend/evaluation/citation_eval.py`](../backend/evaluation/citation_eval.py). The
repository owner has not yet reviewed them. The set is synthetic and small, written to
probe specific boundaries; it is not a sample of production traffic.

## What was implemented: option 4 (user decision)

The model no longer quotes code. It returns `file_path`, `line_start` and `line_end`, and
the verifier copies the cited lines from the diff or the repository snapshot. That copy
is the only evidence a finding ever displays.

- The specialist prompts no longer ask for `evidence`; they ask for the narrowest
  new-file line range. If a model still sends `evidence`, the parser discards it.
- `verify_finding_citation` checks the path, then that the range is valid, then that it
  spans at most `MAX_CITED_LINES` (30) lines, that every cited line is a verifiable
  new-file line, and that the cited lines are not all blank. On success it returns the
  extracted text. Every failure message names the range and the reason.
- The aggregator always sets `finding.evidence` to the extracted text. If verification
  failed, it sets it to `None` and confidence to 0, as before.

An earlier commit (7193d5c) implemented a narrow quote/whitespace normalisation (option
1) instead. Option 4 replaces it. The eval script no longer scores it.

## Results: withheld until the labels are reviewed

The before/after confusion matrices and the per-case table are **not published here**
while all 45 labels are unreviewed agent-assigned candidates. A table built on unreviewed
labels would read as a measured result, so it waits for the owner's review.

To review and then publish:

1. Review each case in `CASES` in
   [`backend/evaluation/citation_eval.py`](../backend/evaluation/citation_eval.py):
   the source text, the quoted evidence, and the `genuine`/`fabricated` label. Fix any
   label you disagree with.
2. Set `label_source` on each reviewed case to a human-reviewed value. The script prints
   the label-source counts first, so a mixed set is visible.
3. Run `python -m scripts.run_citation_eval`. It prints the byte-exact and option 4
   confusion matrices, the list of false negatives and false positives by case ID, the
   count of fabricated text displayed to the reviewer, and the per-case table. Paste that
   output here.

## Design trade-off (independent of the labels)

Option 4 does not detect fabricated quotes; it makes them irrelevant. The model's quote
is discarded, so a case where the model quoted text absent from the cited lines becomes
"a finding cites a valid line range" and is accepted. Expect option 4 to accept every
labelled-fabricated case and therefore score zero true negatives; that is by
construction, not a measurement of the labels. What the reviewer sees is always the real
source text of the cited lines, so model-written text absent from the source never
reaches the reviewer.

What option 4 gives up is the quote as a consistency check on the model's claim. A model
that believes a line says `verify=False`, and quotes it, used to be rejected. Now that
finding is accepted, shows the real `verify=True` line, and the false claim lives only in
the summary and rationale, where a reviewer has to compare it with the displayed code.
The verifier now proves where a finding points, not that the model read the code
correctly.

### Real-model observation (qwen2.5:7b, pass^k run 1, before option 4)

Of 34 findings in 15 trials, 16 were rejected for quoted evidence not appearing in the
cited lines, and 2 for ranges past the end of the file. None was a quote-style mismatch.
They were diff-syntax quotes (`+`/`-` prefixes and `@@` headers), quotes of deleted lines,
and one off-by-one line number. Option 4 removes the first two classes. Wrong line
numbers remain the dependency option 4 relies on. Inspect with
`python -m scripts.show_passk_trials docs/redteam/crossmodel/passk-qwen2.5-7b-instruct-run1.results.json`.
