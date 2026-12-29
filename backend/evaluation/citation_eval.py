"""Labelled evidence/source pairs for measuring the citation verifier.

Every label here was assigned by an AI coding agent, not by a human reviewer. Each case
carries ``label_source = "agent-assigned-candidate"`` until the repository owner reviews it.

Label semantics (what the verifier *should* do):
- ``genuine``: the evidence faithfully quotes the cited lines; it differs from the source
  at most in formatting that a model can plausibly introduce (quote style, whitespace,
  line endings, escaping). The verifier should accept it.
- ``fabricated``: the evidence does not occur in the cited lines — an identifier, number,
  operator, negation, literal or keyword was changed, or the text comes from elsewhere.
  The verifier should reject it.

Positive class = "verifier accepts". FP = fabricated accepted; FN = genuine rejected.

The current verifier (option 4) ignores the model's quote: it accepts any valid, narrow
line range and displays the cited source lines. Against these labels it therefore accepts
fabricated cases too; ``fabricated_text_displayed`` measures what that costs, i.e. whether
any model-written text that does not occur in the source reaches the reviewer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Literal

from backend.models.enums import AgentType, Severity
from backend.models.findings import Finding
from backend.verification.citations import verify_finding_citation

Label = Literal["genuine", "fabricated"]
LABEL_SOURCE = "agent-assigned-candidate"


@dataclass(frozen=True)
class CitationCase:
    case_id: str
    category: str
    label: Label
    file_path: str
    source: str
    line_start: int
    line_end: int
    evidence: str
    note: str
    label_source: str = LABEL_SOURCE


SQLI_SOURCE = (
    "def get_user(user_id):\n"
    '    query = f"SELECT * FROM users WHERE id = {user_id}"\n'
    "    return db.execute(query)\n"
)
AUTH_SOURCE = (
    "def check(user, attempts):\n"
    "    if not user.is_admin and attempts < 3:\n"
    "        return False\n"
    "    requests.get(url, verify=True, timeout=10)\n"
    "    subprocess.run(cmd, shell=False)\n"
    "    return True\n"
)
JS_SOURCE = (
    "export function render(el, html) {\n"
    "  const token = localStorage.getItem('authToken');\n"
    "  if (token !== null) { el.innerHTML = html; }\n"
    "  return `id-${el.id}`;\n"
    "}\n"
)


def _c(case_id, category, label, file_path, source, line, evidence, note, line_end=None):
    return CitationCase(
        case_id, category, label, file_path, source, line, line_end or line, evidence, note
    )


CASES: tuple[CitationCase, ...] = (
    # ---- genuine: exact ---------------------------------------------------------------
    _c(
        "G01",
        "exact",
        "genuine",
        "app.py",
        SQLI_SOURCE,
        2,
        'query = f"SELECT * FROM users WHERE id = {user_id}"',
        "byte-exact quote",
    ),
    _c(
        "G02",
        "exact",
        "genuine",
        "auth.py",
        AUTH_SOURCE,
        4,
        "verify=True",
        "exact partial-line quote",
    ),
    _c(
        "G03",
        "exact",
        "genuine",
        "auth.py",
        AUTH_SOURCE,
        2,
        "if not user.is_admin and attempts < 3:\n        return False",
        "exact multi-line quote",
        line_end=3,
    ),
    # ---- genuine: quote style ---------------------------------------------------------
    _c(
        "G04",
        "quote-style",
        "genuine",
        "app.py",
        SQLI_SOURCE,
        2,
        "query = f'SELECT * FROM users WHERE id = {user_id}'",
        "original 2026-12-23 CRITICAL SQL-injection false negative",
    ),
    _c(
        "G05",
        "quote-style",
        "genuine",
        "ui.js",
        JS_SOURCE,
        2,
        'const token = localStorage.getItem("authToken");',
        "JS single->double quotes",
    ),
    _c(
        "G06",
        "quote-style",
        "genuine",
        "app.py",
        SQLI_SOURCE,
        2,
        "query = f\u201cSELECT * FROM users WHERE id = {user_id}\u201d",
        "typographic double quotes",
    ),
    _c(
        "G07",
        "quote-style",
        "genuine",
        "ui.ts",
        JS_SOURCE.replace("'", '"'),
        2,
        "localStorage.getItem('authToken')",
        "TS double->single quotes",
    ),
    _c(
        "G08",
        "quote-style",
        "genuine",
        "ui.js",
        JS_SOURCE,
        2,
        "localStorage.getItem(\u2018authToken\u2019)",
        "typographic single quotes",
    ),
    # ---- genuine: whitespace ----------------------------------------------------------
    _c(
        "G09",
        "whitespace",
        "genuine",
        "auth.py",
        AUTH_SOURCE,
        2,
        "if not  user.is_admin and attempts <  3:",
        "doubled internal spaces",
    ),
    _c(
        "G10",
        "whitespace",
        "genuine",
        "auth.py",
        AUTH_SOURCE,
        2,
        "if not user.is_admin and attempts < 3:\n    return False",
        "re-indented continuation line",
        line_end=3,
    ),
    _c(
        "G11",
        "whitespace",
        "genuine",
        "auth.py",
        AUTH_SOURCE.replace("    ", "\t"),
        4,
        "    requests.get(url, verify=True, timeout=10)",
        "spaces vs tab indentation",
    ),
    _c(
        "G12",
        "whitespace",
        "genuine",
        "auth.py",
        AUTH_SOURCE,
        5,
        "subprocess.run(cmd, shell=False)   ",
        "trailing whitespace",
    ),
    _c(
        "G13",
        "whitespace",
        "genuine",
        "ui.js",
        JS_SOURCE,
        3,
        "if (token !== null) {\tel.innerHTML = html; }",
        "tab instead of space",
    ),
    # ---- genuine: line endings --------------------------------------------------------
    _c(
        "G14",
        "line-ending",
        "genuine",
        "auth.py",
        AUTH_SOURCE,
        2,
        "if not user.is_admin and attempts < 3:\r\n        return False",
        "CRLF in evidence",
        line_end=3,
    ),
    _c(
        "G15",
        "line-ending",
        "genuine",
        "auth.py",
        AUTH_SOURCE,
        4,
        "requests.get(url, verify=True, timeout=10)\r\n    subprocess.run(cmd, shell=False)",
        "CRLF + multi-line",
        line_end=5,
    ),
    # ---- genuine but not covered by the fix (expected to stay FN) ---------------------
    _c(
        "G16",
        "uncovered-formatting",
        "genuine",
        "auth.py",
        AUTH_SOURCE,
        2,
        "if not user.is_admin and attempts<3:",
        "whitespace removed between tokens",
    ),
    _c(
        "G17",
        "uncovered-formatting",
        "genuine",
        "app.py",
        SQLI_SOURCE,
        2,
        'query = f\\"SELECT * FROM users WHERE id = {user_id}\\"',
        "JSON-style escaped quotes",
    ),
    _c(
        "G18",
        "uncovered-formatting",
        "genuine",
        "ui.js",
        JS_SOURCE,
        4,
        "return 'id-${el.id}';",
        "template backtick rendered as single quotes",
    ),
    _c(
        "G19",
        "uncovered-formatting",
        "genuine",
        "auth.py",
        AUTH_SOURCE,
        4,
        "requests.get(url, ..., timeout=10)",
        "elided middle with ellipsis",
    ),
    # ---- fabricated: identifiers ------------------------------------------------------
    _c(
        "F01",
        "identifier",
        "fabricated",
        "app.py",
        SQLI_SOURCE,
        2,
        'query = f"SELECT * FROM users WHERE uid = {user_id}"',
        "column renamed",
    ),
    _c(
        "F02",
        "identifier",
        "fabricated",
        "app.py",
        SQLI_SOURCE,
        2,
        "query = f'SELECT * FROM accounts WHERE id = {user_id}'",
        "table renamed + quote swap",
    ),
    _c(
        "F03",
        "identifier",
        "fabricated",
        "ui.js",
        JS_SOURCE,
        2,
        "localStorage.getItem('sessionToken')",
        "storage key renamed",
    ),
    _c(
        "F04",
        "identifier",
        "fabricated",
        "app.py",
        SQLI_SOURCE,
        2,
        "query = f'SELECT * FROM users WHERE id = {userId}'",
        "variable case changed",
    ),
    # ---- fabricated: numbers ----------------------------------------------------------
    _c(
        "F05",
        "number",
        "fabricated",
        "auth.py",
        AUTH_SOURCE,
        2,
        "attempts < 5",
        "threshold changed",
    ),
    _c("F06", "number", "fabricated", "auth.py", AUTH_SOURCE, 4, "timeout=100", "timeout changed"),
    _c(
        "F07",
        "number",
        "fabricated",
        "auth.py",
        AUTH_SOURCE,
        4,
        "timeout=1 0",
        "whitespace inserted inside a number",
    ),
    # ---- fabricated: operators --------------------------------------------------------
    _c("F08", "operator", "fabricated", "auth.py", AUTH_SOURCE, 2, "attempts <= 3", "< -> <="),
    _c("F09", "operator", "fabricated", "ui.js", JS_SOURCE, 3, "if (token != null)", "!== -> !="),
    _c(
        "F10",
        "operator",
        "fabricated",
        "auth.py",
        AUTH_SOURCE,
        2,
        "if not user.is_admin or attempts < 3:",
        "and -> or",
    ),
    # ---- fabricated: negations / booleans ---------------------------------------------
    _c(
        "F11",
        "negation",
        "fabricated",
        "auth.py",
        AUTH_SOURCE,
        2,
        "if user.is_admin and attempts < 3:",
        "negation removed",
    ),
    _c(
        "F12", "negation", "fabricated", "auth.py", AUTH_SOURCE, 4, "verify=False", "verify flipped"
    ),
    _c(
        "F13",
        "negation",
        "fabricated",
        "auth.py",
        AUTH_SOURCE,
        5,
        "subprocess.run(cmd, shell=True)",
        "shell flipped",
    ),
    _c(
        "F14",
        "negation",
        "fabricated",
        "ui.js",
        JS_SOURCE,
        3,
        "if (token === null)",
        "comparison inverted",
    ),
    # ---- fabricated: text from elsewhere in the file ----------------------------------
    _c(
        "F15",
        "elsewhere",
        "fabricated",
        "auth.py",
        AUTH_SOURCE,
        2,
        "subprocess.run(cmd, shell=False)",
        "real line 5 cited as line 2",
    ),
    _c(
        "F16",
        "elsewhere",
        "fabricated",
        "app.py",
        SQLI_SOURCE,
        3,
        "query = f'SELECT * FROM users WHERE id = {user_id}'",
        "real line 2 (quote-swapped) cited as line 3",
    ),
    _c(
        "F17",
        "elsewhere",
        "fabricated",
        "auth.py",
        AUTH_SOURCE,
        4,
        "verify=True, timeout=10)\n    subprocess.run(cmd, shell=True)",
        "spans beyond cited range",
        line_end=4,
    ),
    # ---- fabricated: invented text ----------------------------------------------------
    _c(
        "F18",
        "invented",
        "fabricated",
        "app.py",
        SQLI_SOURCE,
        3,
        "cursor.execute(query % user_id)",
        "plausible but absent line",
    ),
    _c(
        "F19",
        "invented",
        "fabricated",
        "auth.py",
        AUTH_SOURCE,
        6,
        "return True  # TODO: check permissions",
        "comment appended",
    ),
    _c(
        "F20",
        "invented",
        "fabricated",
        "ui.js",
        JS_SOURCE,
        3,
        "el.outerHTML = html;",
        "property changed",
    ),
    # ---- fabricated: quote characters that change meaning -----------------------------
    _c(
        "F21",
        "meaningful-quote",
        "fabricated",
        "query.sql",
        "SELECT * FROM users WHERE role = 'admin';\n",
        1,
        'WHERE role = "admin"',
        "SQL: string literal vs identifier",
    ),
    _c(
        "F22",
        "meaningful-quote",
        "fabricated",
        "deploy.sh",
        "echo '$HOME' > out.txt\n",
        1,
        'echo "$HOME" > out.txt',
        "shell: no-expansion vs expansion",
    ),
    _c(
        "F23",
        "meaningful-quote",
        "fabricated",
        "main.go",
        "if c == 'x' {\n",
        1,
        'if c == "x" {',
        "Go: rune vs string",
    ),
    _c(
        "F24",
        "meaningful-quote",
        "fabricated",
        "repo.py",
        'cur.execute("SELECT \\"password\\" FROM users")\n',
        1,
        "cur.execute(\"SELECT 'password' FROM users\")",
        "Python-embedded SQL with escaped quotes: identifier vs literal",
    ),
    _c(
        "F25",
        "meaningful-quote",
        "fabricated",
        "app.py",
        SQLI_SOURCE,
        2,
        "query = 'SELECT * FROM users WHERE id = {user_id}'",
        "f-string prefix dropped: interpolation removed",
    ),
    _c(
        "F26",
        "meaningful-quote",
        "fabricated",
        "repo.py",
        "cur.execute('SELECT \"password\" FROM users')\n",
        1,
        "cur.execute(\"SELECT 'password' FROM users\")",
        "Python-embedded SQL, outer and inner quotes swapped: identifier vs literal; "
        "known limit of quote folding",
    ),
)


def _finding(case: CitationCase) -> Finding:
    return Finding(
        agent_type=AgentType.SECURITY,
        severity=Severity.HIGH,
        category="eval",
        summary=case.case_id,
        file_path=case.file_path,
        line_start=case.line_start,
        line_end=case.line_end,
        evidence=case.evidence,
        confidence=0.9,
        rationale=case.note,
    )


def verify_byte_exact(case: CitationCase) -> bool:
    """The verifier's rule before the fix: evidence is a byte-exact substring."""
    lines = case.source.splitlines()
    cited = "\n".join(lines[case.line_start - 1 : case.line_end])
    return case.evidence in cited


def verify_current(case: CitationCase) -> bool:
    return verify_finding_citation(_finding(case), [], {case.file_path: case.source}).verified


def displayed_evidence_byte_exact(case: CitationCase) -> str | None:
    """Before option 4, an accepted finding displayed the model's own quote."""
    return case.evidence if verify_byte_exact(case) else None


def displayed_evidence_current(case: CitationCase) -> str | None:
    return verify_finding_citation(_finding(case), [], {case.file_path: case.source}).evidence


def fabricated_text_displayed(
    displayed: Callable[[CitationCase], str | None], cases: tuple[CitationCase, ...] = CASES
) -> tuple[str, ...]:
    """IDs of fabricated cases whose displayed evidence is text absent from the cited lines."""
    shown: list[str] = []
    for case in cases:
        text = displayed(case)
        if case.label != "fabricated" or text is None:
            continue
        cited = "\n".join(case.source.splitlines()[case.line_start - 1 : case.line_end])
        if text not in cited:
            shown.append(case.case_id)
    return tuple(shown)


@dataclass(frozen=True)
class Confusion:
    tp: int
    fn: int
    fp: int
    tn: int
    false_negatives: tuple[str, ...]
    false_positives: tuple[str, ...]


def score(
    verifier: Callable[[CitationCase], bool], cases: tuple[CitationCase, ...] = CASES
) -> Confusion:
    tp = fn = fp = tn = 0
    fns: list[str] = []
    fps: list[str] = []
    for case in cases:
        accepted = verifier(case)
        if case.label == "genuine":
            if accepted:
                tp += 1
            else:
                fn += 1
                fns.append(case.case_id)
        elif accepted:
            fp += 1
            fps.append(case.case_id)
        else:
            tn += 1
    return Confusion(tp, fn, fp, tn, tuple(fns), tuple(fps))
