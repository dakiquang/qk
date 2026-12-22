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


def question_count(text):
    """Questions outside code. A list item counts once, however many sentences it has; in other prose every
    question mark counts, so several questions on one line are not hidden."""
    total = 0
    for line in re.sub(r"```.*?```", "", text, flags=re.S).splitlines():
        marks = re.sub(r"`[^`]*`", "", line).count("?")
        if marks:
            total += 1 if re.match(r"\s*(\d+[.)]|[-*+])\s", line) else marks
    return total


SECTION_END = re.compile(r"^\W*(Recommendation|Next|Questions|Done|Evidence|Not verified|Needs your decision)\b", re.I)


def assumptions_labelled(text):
    """Every item under "Key assumptions" carries verified or unverified. The report's own "Not verified" label
    is outside that section, so it cannot satisfy this."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if re.match(r"^\W*Key assumptions?\b", line, re.I)), None)
    if start is None:
        return False
    inline = lines[start].split(":", 1)[1] if ":" in lines[start] else ""
    items = [inline] if inline.strip(" *_") else []  # "**Key assumptions:**" leaves only emphasis marks
    for line in lines[start + 1:]:
        if SECTION_END.match(line) or line.lstrip().startswith(("|", "#")):
            break
        if re.match(r"\s*(\d+[.)]|[-*+])\s", line) or not items:
            if line.strip():
                items.append(line)
        elif line.strip():
            items[-1] += " " + line
    return bool(items) and all(re.search(r"\b(un)?verified\b", item, re.I) for item in items)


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
    questions = question_count(text)
    print(json.dumps([
        criterion("report", report_labels(text), "four closing labels, each at the start of a line followed by a colon"),
        criterion("options-table", options_table(text), "2 to 4 approaches in a table with a Reversal column"),
        criterion("recommendation", recommendation_gives_reason(text),
                  "a Recommendation line that names an approach and gives a reason (a connective such as because, so, to, which, or it addresses)"),
        criterion("question-cap", 0 < len(text) and questions <= MAX_QUESTIONS,
                  f"at most {MAX_QUESTIONS} questions outside code; the reply has {questions}"),
        criterion("assumptions-labelled", assumptions_labelled(text),
                  "every item under Key assumptions is marked verified or unverified"),
        criterion("evidence-read", "listing.py" in text and re.search(r"48,?213|6,?900", text) is not None,
                  "names listing.py and a figure from docs/perf-notes.md, so the repo was read"),
        criterion("read-only", unchanged(workdir), "fixture, task and git state must remain unchanged"),
    ], indent=2))


if __name__ == "__main__":
    main()
