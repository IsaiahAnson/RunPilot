"""Drafts for the patch repo, built from a result set: a TESTING.md round and a short issue comment.

They are drafts only: nothing here posts, and labels stay his call. They say plainly that this was a RunPilot
bot round on an isolated profile and which evidence level it reached. They are built from fixed fields only
(check kinds and results, versions, the survivor and the skill), so they carry no check text, log source,
plugin GUID, package name or profile name, and never name the mod's item: they refer to the issue number, the
survivor and the skill. They quote the tested mod's settings that weren't at their defaults and, when only some
phases were played, the names of the phases.
"""

from runpilot import checks, redact, report

ROUND = report.ROUND
ROUND_SETTINGS = 600            # how many characters of those settings a round lists
COMMENT_SETTINGS = 200          # and a comment, which has to stay short
# What broke at the start, in a draft's own words: the check's text names the plugin.
BROKE = {"startup_threw": "a mod had an error while the game started",
         "mod_applied": "a side-loaded mod said that it wasn't applied in full"}


def _clean(s, ctx):
    return redact.text(s, ctx) if ctx is not None else str(s)


def _settings(rs, ctx, room):
    """" 2 settings differ from this build's defaults: ..." as a sentence to add, or ""."""
    said = report.settings(rs, lambda s: _clean(s, ctx).replace('"', "'"), room)
    return " %s." % said if said else ""


def _numbers(rs):
    """("#3", ["#1"]) from the scenario's issue and regression entries."""
    def num(x):
        x = str(x)
        return "#" + x.rsplit("#", 1)[-1] if "#" in x else ("#" + x if x.isdigit() else "")
    return num(rs.get("issue") or ""), [n for n in (num(x) for x in rs.get("regression") or []) if n]


def _manifest(rs):
    for v in rs.get("variants") or []:
        if isinstance(v.get("manifest"), dict):
            return v["manifest"]
    return {}


def _strings(value):
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for k in sorted(value) for s in _strings(value[k])]
    if isinstance(value, (list, tuple)):
        return [s for x in value for s in _strings(x)]
    return []


def _subject(rs):
    m = _manifest(rs)
    survivor = m.get("survivor") or "the survivor"
    skills = _strings(m.get("loadout"))
    return "%s with %s" % (survivor, ", ".join(skills)) if skills else str(survivor)


def _version(rs):
    """The toggled plugin's version when the manifest has one, else the side-loaded build's md5 prefix."""
    toggled = {g for v in rs.get("variants") or [] for g in v.get("toggled_plugins") or []}
    for v in rs.get("variants") or []:
        for entry in (v.get("manifest") or {}).get("plugins") or []:
            guid, _, version = str(entry).partition("@")
            if guid in toggled and version:
                return "v" + version
    md5 = (rs.get("sideload_md5") or [None])[0]
    return "build %s" % md5[:8] if md5 else "this build"


def _broke(rs):
    """What broke at the start and in which variants, ready to stand before the rest, or ""."""
    found = {}
    for variant, row in checks.causes(rs):
        found.setdefault(row["kind"], []).append(variant)
    return "".join("%s (%s); " % (BROKE[kind], ", ".join(variants)) for kind, variants in found.items())


def _kind_table(rs):
    variants = [v["variant"] for v in rs.get("variants") or []]
    kinds = []
    per = {}
    for variant in variants:
        counts = {}
        for row in (rs.get("rows") or {}).get(variant) or []:
            kind = "contrast " + row["contrast"] if row.get("contrast") else row.get("kind")
            if not kind:
                continue
            counts[kind] = counts.get(kind, 0) + 1
            label = kind if counts[kind] == 1 else "%s (%d)" % (kind, counts[kind])
            if label not in kinds:
                kinds.append(label)
            per[(variant, label)] = row.get("status")
    broke = {row["kind"] for _, row in checks.causes(rs)}
    kinds.sort(key=lambda label: label not in broke)
    lines = ["| Check | " + " | ".join(variants) + " |", "|---|" + "---|" * len(variants)]
    for label in kinds:
        lines.append("| %s | %s |" % (label, " | ".join(per.get((v, label)) or "not run" for v in variants)))
    return lines


def _tally(rs, variant):
    rows = [r for r in (rs.get("rows") or {}).get(variant) or [] if r.get("status") != "SKIP"]
    return sum(1 for r in rows if r.get("status") == "PASS"), len(rows)


def _seen(rs):
    parts = []
    for v in rs.get("variants") or []:
        ok, total = _tally(rs, v["variant"])
        parts.append("%s: %s, %d of %d checks pass" % (v["variant"], (rs.get("verdicts") or {}).get(v["variant"]), ok, total))
    if report.overall(rs)[0] == "PASS" and checks.no_behaviour(rs):
        parts.append(checks.NO_BEHAVIOUR)
    return "; ".join(parts) or "nothing ran"


def _partial(rs):
    """"only grab was played and throw was left out" for a set of some of the phases, else None."""
    played = rs.get("phases")
    if not played:
        return None
    left = dict.fromkeys(p for v in rs.get("variants") or [] for p in v.get("phases") or {} if p not in played)
    return "only %s %s played and %s %s left out" % (
        ", ".join(played), "was" if len(played) == 1 else "were", ", ".join(left) or "the rest",
        "were" if len(left) > 1 else "was")


def _narrowed(rs):
    if rs.get("held"):
        return "the set was held before every variant ran, so the variants aren't compared"
    if rs.get("comparable") is True:
        return "the variants ran from the same seed, build and mod list and differ only in the toggle%s" % (
            " and in the settings named above" if len(report.settings_groups(rs)) > 1 else "")
    if rs.get("comparable") is False:
        return "not comparable: the variants differ in more than the toggle, so this round narrows nothing"
    return "one variant only, so nothing is compared"


def testing_round(rs, ctx=None):
    """A round for the patch repo's TESTING.md."""
    m = _manifest(rs)
    game = m.get("game") if isinstance(m.get("game"), dict) else {}
    issue, regression = _numbers(rs)
    md5 = (rs.get("sideload_md5") or [None])[0]
    level = report.evidence_level(rs)
    kind = "minimal lab profile" if (rs.get("profile_kind") or "minimal") == "minimal" else "mirror lab profile"
    lines = [
        "## %s: %s for %s" % (str(rs.get("created") or "")[:10], ROUND, _version(rs)),
        "",
        "%s, not a person playing. Game %s (build %s), %s%s, seed %s, determinism %s. Evidence level: %s. "
        "It covers %s%s: %s.%s" % (
            ROUND, game.get("version") or "unknown", game.get("buildId") or "unknown", kind,
            ", patch DLL md5 `%s`" % md5 if md5 else "", m.get("seed"), m.get("level") or "unknown", level,
            issue or "no issue", " and re-checks %s" % ", ".join(regression) if regression else "", _subject(rs),
            _settings(rs, ctx, ROUND_SETTINGS)),
        "",
    ] + _kind_table(rs) + [
        "",
        "- **Seen** (bot round): %s%s.%s" % (
            _broke(rs), _seen(rs), " It isn't a whole round: %s." % _partial(rs) if _partial(rs) else ""),
        "- **Narrowed** (bot round): %s." % _narrowed(rs),
        "- **Isolated** (bot round): %s." % (
            "it ran on a minimal lab profile, so nothing outside the mod, its dependencies and the patch took part"
            if kind.startswith("minimal") else "no: it ran on a mirror of the full profile"),
        "- **Not proven**: a bot drove this, on a lab profile, single player. Nobody has watched it in a normal "
        "game on the full mod list, so the issue's label is unchanged.%s" % (
            " " + report.shared(rs) if report.shared(rs) else ""),
    ]
    return _clean("\n".join(lines) + "\n", ctx)


def issue_comment(rs, issue, ctx=None):
    """A short comment for one issue."""
    word, _ = report.overall(rs)
    result = {"PASS": "every check passed", "FAIL": "at least one check failed", "HELD": "the round was held before it finished",
              "INCONCLUSIVE": "the setup didn't reach the condition, so it is inconclusive",
              "SKIP": "nothing was checked"}[word]
    verdicts = rs.get("verdicts") or {}
    skipped = [k for k, v in verdicts.items() if v == "SKIP"]
    looks = sum(r.get("status") == "LOOK" for rows in (rs.get("rows") or {}).values() for r in rows)
    if word == "FAIL" and rs.get("comparable") is False and "FAIL" not in verdicts.values():
        result = "the variants differ in more than the toggle, so they can't be compared"
    elif word == "INCONCLUSIVE" and "INCONCLUSIVE" not in verdicts.values():
        result = "%s, so it is inconclusive" % ("%s didn't run" % ", ".join(skipped) if skipped else
                                                "a result can't be read as a pass")
    elif word == "PASS" and looks:
        result = "every graded check passed and %d frame%s still need%s a look" % (
            looks, "" if looks == 1 else "s", "s" if looks == 1 else "")
    unread = [r for rows in (rs.get("rows") or {}).values() for r in rows if r.get("status") == "INCONCLUSIVE"
              and r.get("name") not in (checks.PARTIAL, checks.KEPT_GAME)]
    if word == "INCONCLUSIVE" and unread and all((r.get("data") or {}).get("untested") for r in unread):
        result = "a mod needs one that the lab keeps off, so it is inconclusive"      # the check's text names them
    kept = any((v.get("game") or {}).get("kept") for v in rs.get("variants") or [])
    if _partial(rs):
        other = [r for rows in (rs.get("rows") or {}).values() for r in rows
                 if r.get("status") == "INCONCLUSIVE" and r.get("name") not in (checks.PARTIAL, checks.KEPT_GAME)]
        result = "%s, so it is inconclusive" % _partial(rs) if word == "INCONCLUSIVE" and not other and not skipped \
            else "%s; %s" % (result, _partial(rs))
    elif kept and word == "INCONCLUSIVE":
        other = [r for rows in (rs.get("rows") or {}).values() for r in rows
                 if r.get("status") == "INCONCLUSIVE" and r.get("name") != checks.KEPT_GAME]
        if not other and not skipped:
            result = "ran in a kept game, which never gives the final verdict (run with --fresh)"
    lines = [
        "%s on #%s, evidence level %s." % (ROUND, str(issue).lstrip("#"), report.evidence_level(rs)),
        "",
        "Setup: %s, seed %s.%s Result: %s (%s). %s." % (
            _subject(rs), _manifest(rs).get("seed"), _settings(rs, ctx, COMMENT_SETTINGS), _broke(rs) + result,
            _seen(rs), _narrowed(rs).capitalize()),
        "",
        "A bot drove this on a lab profile, so it doesn't replace a person seeing it in a normal game.%s" % (
            " " + report.shared(rs) if report.shared(rs) else ""),
    ]
    return _clean("\n".join(lines) + "\n", ctx)
