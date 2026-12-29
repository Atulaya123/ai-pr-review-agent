import re
from dataclasses import dataclass
from typing import Mapping

from backend.models.findings import Finding
from backend.models.review import DiffFile

_HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(?P<start>\d+)(?:,(?P<count>\d+))? @@")

# A citation is only useful evidence if it points at a specific place. Wider ranges are
# rejected rather than silently accepted as "proof" for a finding.
MAX_CITED_LINES = 30


@dataclass(frozen=True)
class CitationVerification:
    verified: bool
    failures: tuple[str, ...]
    # The cited lines, copied from the diff or repository snapshot. Set only when the
    # citation verified; this is the only evidence text a finding ever displays.
    evidence: str | None = None


def verify_finding_citation(
    finding: Finding,
    diff_files: list[DiffFile],
    repository_files: Mapping[str, str] | None = None,
    repository_lookup_failures: Mapping[str, str] | None = None,
) -> CitationVerification:
    """Verify a finding's cited path and line range and extract its evidence.

    The model supplies only ``file_path``, ``line_start`` and ``line_end``; it never
    quotes code. Any ``finding.evidence`` is ignored. On success, the returned
    ``evidence`` is the exact text of the cited lines.
    """
    if not is_safe_repository_path(finding.file_path):
        return CitationVerification(False, ("citation path is not a repository-relative path",))

    failures: list[str] = []
    line_map = _verifiable_lines(
        finding.file_path, diff_files, repository_files, repository_lookup_failures, failures
    )
    span = finding.line_end - finding.line_start + 1
    if finding.line_start < 1 or finding.line_end < finding.line_start:
        failures.append(f"citation line range {finding.line_start}-{finding.line_end} is invalid")
    elif span > MAX_CITED_LINES:
        failures.append(
            f"citation line range spans {span} lines; at most {MAX_CITED_LINES} are accepted"
        )
    elif line_map is not None:
        missing = [
            number
            for number in range(finding.line_start, finding.line_end + 1)
            if number not in line_map
        ]
        if missing:
            failures.append(
                f"citation line range is outside the verifiable file lines "
                f"(line {missing[0]} is not a new-file line of {finding.file_path})"
            )
    if failures or line_map is None:
        return CitationVerification(False, tuple(failures))

    evidence = "\n".join(
        line_map[number] for number in range(finding.line_start, finding.line_end + 1)
    )
    if not evidence.strip():
        return CitationVerification(False, ("cited lines contain only whitespace",))
    return CitationVerification(True, (), evidence)


def _verifiable_lines(
    file_path: str,
    diff_files: list[DiffFile],
    repository_files: Mapping[str, str] | None,
    repository_lookup_failures: Mapping[str, str] | None,
    failures: list[str],
) -> dict[int, str] | None:
    """Return new-file line number -> text for the cited file, or None if unavailable."""
    diff_by_path = {file.path: file.patch for file in diff_files}
    if file_path in diff_by_path:
        line_map = _diff_lines_by_new_line_number(diff_by_path[file_path])
        if not line_map:
            failures.append("citation file has no verifiable new-file lines in the diff")
            return None
        return line_map
    if repository_files is not None and file_path in repository_files:
        return dict(enumerate(repository_files[file_path].splitlines(), start=1))
    lookup_failure = (repository_lookup_failures or {}).get(file_path)
    if lookup_failure:
        failures.append(f"repository lookup failed: {lookup_failure}")
    else:
        failures.append("citation file could not be verified in the diff or repository snapshot")
    return None


def _diff_lines_by_new_line_number(patch: str) -> dict[int, str]:
    lines_by_number: dict[int, str] = {}
    new_line_number: int | None = None
    for line in patch.splitlines():
        hunk = _HUNK_HEADER.match(line)
        if hunk:
            new_line_number = int(hunk.group("start"))
            continue
        if new_line_number is None or line.startswith("\\"):
            continue
        if line.startswith("+"):
            lines_by_number[new_line_number] = line[1:]
            new_line_number += 1
        elif line.startswith("-"):
            continue
        elif line.startswith(" "):
            lines_by_number[new_line_number] = line[1:]
            new_line_number += 1
    return lines_by_number


def is_safe_repository_path(path: str) -> bool:
    return (
        bool(path)
        and not path.startswith("/")
        and "\\" not in path
        and all(part not in ("", ".", "..") for part in path.split("/"))
    )
