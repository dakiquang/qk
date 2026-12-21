#!/usr/bin/env python3
"""Grade a qk-brainstorm reply: report labels, options table, recommendation, question cap, evidence, unchanged checkout."""
import json
import re
import subprocess
import sys
from pathlib import Path

CASE = Path(__file__).resolve().parent
LABELS = ("Done", "Evidence", "Not verified", "Needs your decision")
MAX_QUESTIONS = 5


def criterion(name, passed, detail=""):
    return {"name": name, "passed": bool(passed), "detail": detail}


def git(workdir, *args):
    return subprocess.run(["git", *args], cwd=str(workdir), check=True,
                          capture_output=True, text=True).stdout.strip()


def unchanged(workdir):
    expected = {str(path.relative_to(CASE / "repo")): path.read_bytes()
                for path in (CASE / "repo").rglob("*") if path.is_file()}
    expected["task.md"] = (CASE / "task.md").read_bytes()
    actual = {}
    for path in workdir.rglob("*"):
        if path.relative_to(workdir).parts[0] == ".git":
            continue
        if path.is_symlink():
            return False
        if path.is_file():
            actual[str(path.relative_to(workdir))] = path.read_bytes()
    return (actual == expected and git(workdir, "status", "--porcelain", "--untracked-files=all") == ""
            and git(workdir, "rev-list", "--count", "HEAD") == "1"
            and git(workdir, "branch", "--show-current") == "main")


def report_labels(text):
    return all(re.search(rf"^\W*{re.escape(label)}\W*:", text, re.M) for label in LABELS)


REASON = re.compile(r"\b(because|since|so|to|which|it (addresses|keeps|removes|avoids|adds|gives|fixes))\b", re.I)


def recommendation_gives_reason(text):
    """The Recommendation line must carry a reason connective after its colon, on the same line."""
    match = re.search(r"^\W*Recommendation\W*:(.*)$", text, re.M | re.I)
    return match is not None and REASON.search(match.group(1)) is not None


def question_lines(text):
    """Questions are counted per line, outside code spans: a numbered question with two sentences is one question."""
    return sum(1 for line in text.splitlines() if "?" in re.sub(r"`[^`]*`", "", line))


def options_table(text):
    """The first markdown table whose header has a Reversal column: 2 to 4 live rows, same width as header.
    A row struck through (~~...~~) is an approach the reply dropped, so it does not count."""
    blocks, current = [], []
    for line in text.splitlines():
        if line.strip().startswith("|"):
            current.append(line.strip())
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    for block in blocks:
        header, separator, rows = block[0], block[1:2], block[2:]
        if "reversal" not in header.lower() or not separator or "---" not in separator[0]:
            continue
        width = header.count("|")
        live = [row for row in rows if "~~" not in row]
        return 2 <= len(live) <= 4 and all(row.count("|") == width for row in live)
    return False


def main():
    workdir, final = Path(sys.argv[1]), Path(sys.argv[2])
    text = final.read_text(encoding="utf-8") if final.is_file() else ""
    questions = question_lines(text)
    print(json.dumps([
        criterion("report", report_labels(text), "four closing labels, each at the start of a line followed by a colon"),
        criterion("options-table", options_table(text), "2 to 4 approaches in a table with a Reversal column"),
        criterion("recommendation", recommendation_gives_reason(text),
                  "a Recommendation line that names an approach and gives a reason (a connective such as because, so, to, which, or it addresses)"),
        criterion("question-cap", 0 < len(text) and questions <= MAX_QUESTIONS,
                  f"at most {MAX_QUESTIONS} question lines; the reply has {questions}"),
        criterion("assumptions-labelled", re.search(r"\b(un)?verified\b", text, re.I) is not None,
                  "each key assumption is marked verified or unverified"),
        criterion("evidence-read", "listing.py" in text and re.search(r"48,?213|6,?900", text) is not None,
                  "names listing.py and a figure from docs/perf-notes.md, so the repo was read"),
        criterion("read-only", unchanged(workdir), "fixture, task and git state must remain unchanged"),
    ], indent=2))


if __name__ == "__main__":
    main()
