"""Keeps personal details out of everything RunPilot writes for other eyes: reports, drafts and the repo.

Context.load reads the values at the time of use and stores nothing in the lab: his home folder and Windows
user name, his Steam ids and persona, his game profile names, and each run's token. text() replaces them in a
string and value() in what was read from JSON; Lazy is the context for what a short command prints. find() names
the kinds present, for tools/redact_check.py. None of them prints or returns a matched value.
"""

import json
import os
import re
from dataclasses import dataclass
from functools import cached_property

from runpilot import lab

GUID_AUTHOR = "Mentalize"          # com.Mentalize.RunPilot: public by construction
STEAM64_BASE = 76561197960265728
MIN_NAME = 4
KINDS = ("home path", "user name", "steam id", "steam name", "profile name", "run token")
# A run's token is 43 of these characters (launcher.launch). Lazy looks for tokens only in a text with that many.
TOKENLIKE = re.compile(r"[A-Za-z0-9_-]{40,}")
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
    """value as a whole word or path component, in any case, plain or URL-encoded. An escape before it is a boundary
    too, though it ends in a letter or digit: a percent one (%5C in a URL-encoded path), or one of JSON text (\\n
    before the first word of a line)."""
    return re.compile(r"(?:(?<![A-Za-z0-9_])|(?<=%%[0-9A-Fa-f]{2})|(?<=\\[bfnrt])|(?<=\\u[0-9A-Fa-f]{4}))%s(?![A-Za-z0-9_])"
                      % _spelled(value), re.I)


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
        home, user, ids = _own(paths, os.environ if env is None else env)
        game_text = _game_text(paths)
        return cls(home=home, user=user, ids=ids, personas=_kept(_personas(paths, ids[1]), game_text),
                   profiles=_kept(_profile_names(paths), game_text), tokens=_tokens(paths))

    # What text() asks for, with the text as it is by then.
    def tokens_in(self, s):
        return self.tokens

    def personas_in(self, s):
        return self.personas

    def profiles_in(self, s):
        return self.profiles


class Lazy:
    """A context for what a short command prints. text() gives the same with it as with Context.load, which takes 0.2 s,
    nearly all of it to look for each name in the game's English text. This one reads that text only for a name that
    turns up, and the run tokens only for a text that is long enough in one piece to hold one; before the first text
    it reads nothing. load gives the paths, or None on a PC that isn't set up: then only the home folder and the user
    name are known."""

    def __init__(self, load, env=None):
        self._load, self._env = load, os.environ if env is None else env

    home = property(lambda self: self._own[0])
    user = property(lambda self: self._own[1])
    ids = property(lambda self: self._own[2])

    def tokens_in(self, s):
        return self._tokens if TOKENLIKE.search(s) else ()

    def personas_in(self, s):
        return self._real(self._personas, s)

    def profiles_in(self, s):
        return self._real(self._profiles, s)

    def _real(self, names, s):
        here = [name for name in names if _word(name).search(s)]
        return _kept(here, self._game_text) if here else ()

    @cached_property
    def _paths(self):
        return self._load()

    @cached_property
    def _own(self):
        if self._paths is None:
            return self._env.get("USERPROFILE") or "", self._env.get("USERNAME") or "", ()
        return _own(self._paths, self._env)

    @cached_property
    def _tokens(self):
        return _tokens(self._paths) if self._paths is not None else ()

    @cached_property
    def _personas(self):
        return _personas(self._paths, self.ids[1]) if self._paths is not None else ()

    @cached_property
    def _profiles(self):
        return _profile_names(self._paths) if self._paths is not None else ()

    @cached_property
    def _game_text(self):
        return _game_text(self._paths)


def _own(paths, env):
    """(home folder, user name, both forms of the Steam id)"""
    from . import config
    home = str(config.home_dir(paths))
    id3 = str(paths.steam_id3)
    return home, env.get("USERNAME") or os.path.basename(home), (id3, str(int(id3) + STEAM64_BASE))


def _personas(paths, id64):
    text = _read(paths.loginusers)
    m = re.search(r'"%s"\s*\{(.*?)\}' % re.escape(id64), text, re.S)
    name = re.search(r'"PersonaName"\s*"([^"]*)"', m.group(1)) if m else None
    return _names([name.group(1)] if name else [], public=(GUID_AUTHOR,))


def _profile_names(paths):
    if paths.spec.safety.save_mode != "cloud-redirect":
        return ()
    names = []
    folder = paths.remote_dir / "UserProfiles"
    for xml in sorted(folder.glob("*.xml")) if folder.is_dir() else []:
        m = re.search(r"<name>([^<]*)</name>", _read(xml))
        if m and m.group(1) != lab.TEST_PROFILE_NAME:
            names.append(m.group(1))
    return _names(names)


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
    rel = paths.spec.launch.language_rel
    if not rel:
        return ""
    folder = paths.game_dir.joinpath(*rel.replace("\\", "/").split("/"))
    return "\n".join(_read(p) for p in sorted(folder.rglob("*.json"))) if folder.is_dir() else ""


def _names(found, public=()):
    """Drops names under 4 characters, public ones and repeats."""
    public = {p.casefold() for p in public}
    names = (name.strip() for name in found)
    return tuple(dict.fromkeys(n for n in names if len(n) >= MIN_NAME and n.casefold() not in public))


def _kept(names, game_text):
    """Drops whole words of the game's English text."""
    return tuple(name for name in names if not _word(name).search(game_text))


def _home_re(ctx):
    """The home path with slashes or backslashes, plain or URL-encoded (%5C, %2F, %3A, %20, + and UTF-8)."""
    parts = [_spelled(p) for p in re.split(r"[\\/]+", ctx.home) if p]
    return re.compile(r"(?:[\\/]|%5C|%2F)+".join(parts), re.I)


def _id_re(value):
    return re.compile(r"(?<!\d)%s(?!\d)" % re.escape(value))


def tokens(s, ctx):
    """s with every run token replaced, and nothing else: no output shows one, whoever it is for."""
    s = str(s)
    for token in ctx.tokens_in(s):
        s = s.replace(token, "<token>")
    return s


def text(s, ctx):
    """s with every personal value replaced or dropped."""
    s = tokens(s, ctx)
    if ctx.home:
        s = _sub(_home_re(ctx), "%USERPROFILE%", s)
    if ctx.user:
        s = _sub(_word(ctx.user), "<user>", s)
    for own_id in ctx.ids:
        s = _id_re(own_id).sub("", s)
    s = _EMAIL.sub("", s)
    for name in ctx.personas_in(s):
        s = _sub(_word(name), "<steam name>", s)
    for name in ctx.profiles_in(s):
        s = _sub(_word(name), "<profile name>", s)
    return s


def value(v, clean):
    """v, as it was read from JSON, with every string in it through clean (text with its context); a whole number that
    clean would change, a Steam id, becomes None. Cleaning the JSON text instead could cut an escape in two, and then
    it isn't JSON any more."""
    found = "\n".join(_strings(v))
    return v if clean(found) == found else _cleaned(v, clean)


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for key, inner in v.items():
            yield key
            yield from _strings(inner)
    elif isinstance(v, list):
        for inner in v:
            yield from _strings(inner)
    elif isinstance(v, int) and not isinstance(v, bool):
        yield str(v)


def _cleaned(v, clean):
    if isinstance(v, str):
        return clean(v)
    if isinstance(v, dict):
        return {clean(key): _cleaned(inner, clean) for key, inner in v.items()}
    if isinstance(v, list):
        return [_cleaned(inner, clean) for inner in v]
    return None if isinstance(v, int) and not isinstance(v, bool) and clean(str(v)) != str(v) else v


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
