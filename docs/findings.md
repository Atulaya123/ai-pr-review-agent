## AI PR review: citation-verification false negative (2026-12-23)

### Finding

Citation verification requires evidence to be an exact, character-for-character substring of the cited source line. The security model returned `query = f'SELECT * FROM users WHERE id = {user_id}'`, while the diff contains `query = f"SELECT * FROM users WHERE id = {user_id}"`. The quote-style difference caused verification to fail and zeroed confidence on a correct CRITICAL SQL-injection finding. The docs agent's near-duplicate finding used the same evidence and failed the same check.

### Likely root cause — hypothesis, not confirmed

`response_format=json_object` may encourage the model to substitute single quotes inside the evidence string rather than escape the source's inner double quotes in JSON. This is only a hypothesis. Confirmation would require retaining the raw model response and request options, then comparing repeated, otherwise equivalent calls with and without JSON response formatting to see whether quote substitutions track that setting.

### Consequence

This creates silent false negatives, biased toward suppressing correct findings when evidence is semantically accurate but textually different. In the output, a correct finding rejected for a quote mismatch is indistinguishable from a hallucinated finding correctly rejected by citation verification.

### Fix options considered (none implemented)

1. **Normalize before comparison** — Normalizing whitespace and quote style could accept harmless formatting changes, but normalization must not rewrite meaningful source syntax or literals. Broad normalization risks accepting evidence that does not actually occur in the source; a safe boundary would require narrow, language-aware rules and tests against adversarial examples.
2. **Use fuzzy matching with a similarity threshold** — This tolerates formatting and paraphrase variation, but an appropriate false-positive rate is unknown without a representative labeled corpus. Short or common snippets may match accidentally, and changing the threshold trades false negatives for false positives.
3. **Return a verification reason instead of collapsing failures to confidence `0.0`** — Distinguishing “line not found,” “evidence differs textually,” and “source unavailable” improves diagnosis and downstream handling. It does not by itself make a correct citation pass, but it prevents distinct failure modes from looking identical.
4. **Have the model provide a line range, then extract evidence from source** — This removes model-authored quotations as a failure point: the displayed evidence is copied from the cited source. It still depends on accurate, sufficiently narrow line attribution; an overly broad or incorrect range must not be treated as proof that the finding itself is valid.

**Recommendation:** Option 4. It makes the cited text source-derived rather than relying on a model to reproduce punctuation, avoiding the false-negative mechanism without accepting fuzzy or normalized matches. Keep line-range validation strict and ensure the extracted range is narrow enough to remain useful.

**Status (2026-12-29):** Option 4 is implemented, by user decision. The model cites
only a line range, and the evidence shown is copied from the source. An interim
normalisation fix (option 1, commit 7193d5c) was superseded. The JSON-response-format
hypothesis above is still unconfirmed. The evaluation method and the design trade-off are
in [citation-verifier-eval.md](citation-verifier-eval.md); its results are withheld until
the 45 agent-assigned candidate labels are reviewed.
