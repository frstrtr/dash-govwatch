#!/usr/bin/env python3
"""Commits and pull requests carry no attribution lines and no personal e-mail address.

  python3 .github/check_attribution.py RANGE      check the commits of a git range (HEAD = the whole history)

PR_TITLE and PR_BODY in the environment are checked too. The log of a public repository is public: a finding names
the place and the reason, never the text or the address.
"""
import os
import re
import subprocess
import sys

NOREPLY = re.compile(r"(?:[^@\s]+@users\.noreply\.github\.com|noreply@github\.com)", re.I)
RULES = (
    (re.compile(r"^\W*(?:co-?authored|co-?developed|assisted|generated)-by\s*:", re.I), "an attribution trailer"),
    (re.compile(r"^\W*\w+-session(?:-id)?\s*:", re.I), "a session trailer"),
    (re.compile(r"\bgenerated with\b|^\W*generated (?:by|using)\b", re.I), "a \"generated\" line"),
    (re.compile("\U0001F916"), "a robot emoji"),
)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}", re.I)


def findings(text):
    """(line number, reason) for every line of a message that breaks a rule."""
    for n, line in enumerate(text.splitlines(), 1):
        for rule, reason in RULES:
            if rule.search(line):
                yield n, reason
        if any(not NOREPLY.fullmatch(m) for m in EMAIL.findall(line)):
            yield n, "an e-mail address"


def main():
    if len(sys.argv) != 2 or sys.argv[1].startswith("-"):
        sys.exit("usage: check_attribution.py RANGE")
    log = subprocess.run(["git", "log", "-z", "--format=%h%n%ae%n%ce%n%B", sys.argv[1], "--"],
                         check=True, capture_output=True, encoding="utf-8", errors="replace").stdout
    bad, commits = [], [c for c in log.split("\0") if c]
    for commit in commits:
        sha, author, committer, message = commit.split("\n", 3)
        for who, address in (("author", author), ("committer", committer)):
            if not NOREPLY.fullmatch(address):
                bad.append("commit %s: the %s e-mail is not a noreply address" % (sha, who))
        bad += ["commit %s, message line %d: %s" % (sha, n, reason) for n, reason in findings(message)]
    for name, var in (("title", "PR_TITLE"), ("description", "PR_BODY")):
        bad += ["pull request %s, line %d: %s" % (name, n, reason) for n, reason in findings(os.environ.get(var, ""))]
    for line in bad:
        print("::error::" + line if os.environ.get("GITHUB_ACTIONS") else line)
    print("%d commits checked, %d problems" % (len(commits), len(bad)))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
