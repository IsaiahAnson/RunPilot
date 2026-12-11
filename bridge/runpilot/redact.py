"""Keeps personal details out of everything RunPilot writes for other eyes: reports, drafts and the repo.

Context.load reads the values at the time of use and stores nothing in the lab: his home folder and Windows
user name, his Steam ids and persona, his game profile names, and each run's token. text() replaces them in a
string; find() names the kinds present, for tools/redact_check.py. Neither prints or returns a matched value.
"""

import json
import os
import re
from dataclasses import dataclass

from runpilot import lab

GUID_AUTHOR = "Mentalize"          # com.Mentalize.RunPilot: public by construction
STEAM64_BASE = 76561197960265728
MIN_NAME = 4
KINDS = ("home path", "user name", "steam id", "steam name", "profile name", "run token")
# The last label must be letters: a plugin entry reads guid@1.2.3 and has to stay in reports.
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?![A-Za-z0-9-])(?!\.[A-Za-z0-9-])")


# What text() writes in place of a value. A later pass, or a second call on the same text, leaves these alone:
# a profile called "name" must not turn "<steam name>" into "<steam <profile name>>".
_PLACEHOLDERS = ("<token>", "%USERPROFILE%", "<user>", "<steam name>", "<profile name>")
_KEEP = re.compile("|".join(re.escape(p) for p in _PLACEHOLDERS))


def _enc(ch):
    """ch as itself or as a URL would carry it: percent-encoded UTF-8, and + or %20 for a space."""
    if ch == " ":
        return r"(?: |%20|\+)"
    if ch.isascii() and (ch.isalnum() or ch in "-._~"):
        return re.escape(ch)
    coded = sorted({"".join("%%%02X" % b for b in form.encode("utf-8")) for form in (ch, ch.lower(), ch.upper())})
    return "(?:%s)" % "|".join([re.escape(ch)] + coded)


def _spelled(value):
    return "".join(_enc(ch) for ch in value)


def _word(value):
    """value as a whole word or path component, in any case, plain or URL-encoded. A percent escape before it
    (%5C in a URL-encoded path) is a boundary too, though it ends in a letter or digit."""
    return re.compile(r"(?:(?<![A-Za-z0-9_])|(?<=%%[0-9A-Fa-f]{2}))%s(?![A-Za-z0-9_])" % _spelled(value), re.I)


def _sub(pattern, repl, s):
    """s with pattern replaced by repl, except where a match touches a placeholder that is already there."""
    spans = [m.span() for m in _KEEP.finditer(s)]
    if not spans:
        return pattern.sub(lambda m: repl, s)
    return pattern.sub(lambda m: m.group(0) if any(a < m.end() and m.start() < b for a, b in spans) else repl, s)


def _read(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


@dataclass(frozen=True)
class Context:
    home: str
    user: str
    ids: tuple
    personas: tuple
    profiles: tuple
    tokens: tuple

    @classmethod
    def load(cls, paths, env=None):
        env = os.environ if env is None else env
        home = str(paths.locallow.parents[3])          # <home>\AppData\LocalLow\Hopoo Games, LLC\Risk of Rain 2
        user = env.get("USERNAME") or os.path.basename(home)
        id3 = str(paths.steam_id3)
        id64 = str(int(id3) + STEAM64_BASE)
        game_text = _game_text(paths)
        personas = _kept(_personas(paths, id64), game_text, public=(GUID_AUTHOR,))
        profiles = _kept(_profile_names(paths), game_text)
        return cls(home=home, user=user, ids=(id3, id64), personas=personas, profiles=profiles,
                   tokens=_tokens(paths))


def _personas(paths, id64):
    text = _read(paths.loginusers)
    m = re.search(r'"%s"\s*\{(.*?)\}' % re.escape(id64), text, re.S)
    name = re.search(r'"PersonaName"\s*"([^"]*)"', m.group(1)) if m else None
    return [name.group(1)] if name else []


def _profile_names(paths):
    names = []
    folder = paths.remote_dir / "UserProfiles"
    for xml in sorted(folder.glob("*.xml")) if folder.is_dir() else []:
        m = re.search(r"<name>([^<]*)</name>", _read(xml))
        if m and m.group(1) != lab.TEST_PROFILE_NAME:
            names.append(m.group(1))
    return names


def _tokens(paths):
    tokens = []
    runs = paths.lab_root / "runs"
    for run_json in sorted(runs.glob("*/run.json")) if runs.is_dir() else []:
        try:
            token = json.loads(_read(run_json)).get("token")
        except (ValueError, AttributeError):
            continue
        if isinstance(token, str) and token and token not in tokens:
            tokens.append(token)
    return tuple(tokens)


def _game_text(paths):
    folder = paths.game_dir / "Risk of Rain 2_Data" / "StreamingAssets" / "Language" / "en"
    return "\n".join(_read(p) for p in sorted(folder.rglob("*.json"))) if folder.is_dir() else ""


def _kept(names, game_text, public=()):
    """Drops names under 4 characters, whole words of the game's English text, and public ones."""
    out = []
    for name in names:
        name = name.strip()
        if len(name) < MIN_NAME or name.casefold() in {p.casefold() for p in public} or name in out:
            continue
        if _word(name).search(game_text):
            continue
        out.append(name)
    return tuple(out)


def _home_re(ctx):
    """The home path with slashes or backslashes, plain or URL-encoded (%5C, %2F, %3A, %20, + and UTF-8)."""
    parts = [_spelled(p) for p in re.split(r"[\\/]+", ctx.home) if p]
    return re.compile(r"(?:[\\/]|%5C|%2F)+".join(parts), re.I)


def _id_re(value):
    return re.compile(r"(?<!\d)%s(?!\d)" % re.escape(value))


def text(s, ctx):
    """s with every personal value replaced or dropped."""
    s = str(s)
    for token in ctx.tokens:
        s = s.replace(token, "<token>")
    s = _sub(_home_re(ctx), "%USERPROFILE%", s)
    s = _sub(_word(ctx.user), "<user>", s)
    for value in ctx.ids:
        s = _id_re(value).sub("", s)
    s = _EMAIL.sub("", s)
    for name in ctx.personas:
        s = _sub(_word(name), "<steam name>", s)
    for name in ctx.profiles:
        s = _sub(_word(name), "<profile name>", s)
    return s


def find(s, ctx, allow=()):
    """The kinds of personal value in s, in KINDS order. allow: casefolded names that may stay."""
    allow = {a.casefold() for a in allow}
    kinds = []
    home = _home_re(ctx)
    if home.search(s):
        kinds.append("home path")
    rest = _KEEP.sub(" ", home.sub(" ", s))          # a placeholder is no value, whatever his names are
    if ctx.user.casefold() not in allow and _word(ctx.user).search(rest):
        kinds.append("user name")
    if any(_id_re(v).search(s) for v in ctx.ids):
        kinds.append("steam id")
    names = _KEEP.sub(" ", s)
    if any(_word(n).search(names) for n in ctx.personas if n.casefold() not in allow):
        kinds.append("steam name")
    if any(_word(n).search(names) for n in ctx.profiles if n.casefold() not in allow):
        kinds.append("profile name")
    if any(t in s for t in ctx.tokens):
        kinds.append("run token")
    return kinds
