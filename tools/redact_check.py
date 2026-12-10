"""The redact check: fails when a change, a commit or a file holds one of his personal details.

    python -B -I tools/redact_check.py [--staged] [--diff <range>] [--log <range>] [--file <path>]...

--staged checks the added lines of the index, --diff those of `git diff <range>`, --log those of every commit
in the range and each commit message, --file a whole file such as a PR body. It looks for the home path, the
Windows user name, Steam ids, the Steam persona, game profile names and run tokens (runpilot.redact), and
skips the names listed in <lab>\\redact-allow.txt. Each hit prints `<file>:<line>: <kind>`, never the text.
Exit 0 clean, 1 on a hit, 2 when it can't run.
"""

import argparse
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bridge"))

from runpilot import config, redact  # noqa: E402

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _git(*args):
    r = subprocess.run(["git", "-c", "core.quotepath=false", *args], capture_output=True, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise RuntimeError("git %s failed (exit %d)" % (args[0], r.returncode))
    return r.stdout.decode("utf-8", "replace")


def added_lines(patch):
    """(commit, file, line number, text) for each added line of a patch; commit from \\x01<hash> lines."""
    commit, name, n = "", None, 0
    for line in patch.split("\n"):
        if line.startswith("\x01"):
            commit, name = line[1:].strip(), None
        elif line.startswith("+++ "):
            target = line[4:].strip().strip('"')
            name = None if target == "/dev/null" else (target[2:] if target[:2] == "b/" else target)
        elif line.startswith("diff --git "):
            name = None
        else:
            m = _HUNK.match(line)
            if m:
                n = int(m.group(1))
            elif name is not None and line.startswith("+"):
                yield commit, name, n, line[1:]
                n += 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="redact_check", add_help=True)
    ap.add_argument("--staged", action="store_true")
    ap.add_argument("--diff", action="append", default=[])
    ap.add_argument("--log", action="append", default=[])
    ap.add_argument("--file", action="append", default=[])
    args = ap.parse_args(argv)
    if not (args.staged or args.diff or args.log or args.file):
        print("redact check: name --staged, --diff <range>, --log <range> or --file <path>")
        return 2
    try:
        paths = config.load(os.environ)
        ctx = redact.Context.load(paths)
        allow = set()
        allow_file = paths.lab_root / "redact-allow.txt"
        if allow_file.is_file():
            allow = {x.strip().casefold() for x in allow_file.read_text(encoding="utf-8").splitlines() if x.strip()}
        items = []                                         # (where, text)
        if args.staged:
            items += [("%s:%d" % (f, n), t) for _, f, n, t in added_lines(_git("diff", "--cached", "-U0", "--no-color"))]
        for rng in args.diff:
            items += [("%s:%d" % (f, n), t) for _, f, n, t in added_lines(_git("diff", "-U0", "--no-color", rng))]
        for rng in args.log:
            patch = _git("log", "-p", "-U0", "--no-color", "--format=%x01%h", rng)
            items += [("%s %s:%d" % (c, f, n), t) for c, f, n, t in added_lines(patch)]
            for entry in _git("log", "--format=%h%x02%B%x01", rng).split("\x01"):
                commit, _, body = entry.strip("\n").partition("\x02")
                items += [("%s message:%d" % (commit, i), t) for i, t in enumerate(body.split("\n"), 1)]
        for path in args.file:
            with open(path, encoding="utf-8", errors="replace") as f:
                items += [("%s:%d" % (os.path.basename(path), i), t) for i, t in enumerate(f.read().split("\n"), 1)]
    except Exception as e:                                 # the message could hold a path: name the type only
        print("redact check: can't run (%s)" % type(e).__name__)
        return 2
    hits = 0
    for where, line in items:
        for kind in redact.find(line, ctx, allow):
            hits += 1
            print("%s: %s" % (redact.text(where, ctx), kind))
    print("redact check: %d lines checked, %d hits" % (len(items), hits))
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
