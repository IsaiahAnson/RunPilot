"""What the Update Gate tells the owner, from the result that gate_run leaves: lines for the console, and one page beside
its gate.json.

The words are clear, hold and not tested, for the whole pack and for each update. clear says what was seen and no more,
and only an update that was played to the end in a pack without a break gets it. After an update of the game there is one
word, and the mods that each error names.
"""

import html

from . import config, gate, jsonio, profiles, redact, report

CHIPS = {"clear": "PASS", "hold": "FAIL", "not tested": "INCONCLUSIVE"}
TEXT_CHARS = 120                  # of an error on the console; the page has room for PAGE_CHARS
PAGE_CHARS = 400
CSS = report.CSS + ".long{overflow-wrap:anywhere}\n.versions{white-space:nowrap}\n"
SVG = '<path d="M9 42V10"/><path d="M39 42V10"/><path d="M9 16h30"/><path d="M17 31l5 5 10-11"/>'


def last(paths):
    """The result of the newest gate on file, or None."""
    files = sorted((paths.lab_root / "gate").glob("*/gate.json"))
    return jsonio.read(files[-1]) if files else None


def title(result):
    where = ", game build %s" % result["game"]["new"] if "game" in result else ""
    return "Update Gate%s: %s" % (where, headline(result)[0])


def headline(result):
    """(word, sentence)"""
    word, sentence = _verdict(result)
    if word in ("clear", "hold") and "game" not in result:
        changes = result["changes"]
        untested = set(result["untested"])
        if word == "hold":
            untested.update(changes["updates"], changes["added"])
            untested.difference_update(name for group in result["held"] for name in group)
            if result["left_clear"]:
                untested.difference_update(result["left"])
        if untested:
            sentence += ". %d update%s not tested" % (len(untested), "" if len(untested) == 1 else "s")
    return word, sentence


def _verdict(result):
    word = result["word"]
    if word is None:
        return "not tested", "the gate was stopped before it had an answer"
    if "game" in result and word != "not tested":
        build = result["game"]["new"]
        return word, "%s on game build %s" % (result["why"], build) if word == "clear" else (
            "game build %s breaks something: %s" % (build, result["why"]))
    if word != "hold":
        return word, result["why"]
    changes, held = result["changes"], result["held"]
    every = {*changes["updates"], *changes["untakeable"]} - {*changes["added"]}
    vague = [_vague(result, n) for n in range(len(held))]
    n = len(held) if result["wide"] else sum(
        1 if open_ else sum(name in changes["updates"] for name in group) for open_, group in zip(vague, held))
    return word, "%s%d of %d updates break%s something" % (
        "at least " if any(vague) else "", n, len(every), "s" if n == 1 else "")


def _vague(result, n):
    """Whether one update of the nth group on hold can be to blame alone, and nobody knows which."""
    return result["wide"] and n == len(result["held"]) - 1 or result["held"][n] in result.get("tied", [])


def lines(result, clean=str):
    """What the console says. clean takes personal values out of a text, which has to happen before a text is cut."""
    if "game" in result:
        return ["%s: %s" % headline(result), *("  %s: %s" % row for row in _blamed(result, clean, TEXT_CHARS)),
                *_small_print(result)]
    rows = _updates(result, clean, TEXT_CHARS)
    width = max((len(_named(row)) for row in rows), default=0)
    return ["%s: %s" % headline(result),
            *("  %-10s  %-*s   %s" % (row[0], width, _named(row), row[3]) for row in rows), *_small_print(result)]


def write(paths, result, ctx=None):
    """Writes the page beside the gate's file and returns its path."""
    target = config.assert_writable(paths, paths.lab_root / "gate" / result["id"] / "index.html")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_page(result, ctx or redact.Context.load(paths)), encoding="utf-8", newline="\n")
    return target


# ---- each update ---------------------------------------------------------------------------------------------

def _named(row):
    return " ".join(part for part in row[1:3] if part)


def _updates(result, clean, room):
    """[(word, package, versions, why)], the ones to hold first."""
    changes, untested, broken = result["changes"], result["untested"], _breaks(result, clean, room)
    versions = {name: "%s %s %s" % (old, profiles.ARROW, new) for name, (old, new) in changes["updates"].items()}
    versions.update({name: "(none) %s %s" % (profiles.ARROW, new) for name, new in changes["added"].items()})
    on_hold = {name: (n, group) for n, group in enumerate(result["held"]) for name in group}

    def verdict(name):
        if name in on_hold:
            return "hold", _why_held(result, name, *on_hold[name], broken)
        if name in untested:
            return "not tested", untested[name]
        if result["word"] == "clear":
            return "clear", result["why"]
        if name in result["left"]:
            return ("clear", result["left_why"]) if result["left_clear"] else (
                "not tested", "not played to the end without the updates on hold")
        return "not tested", "no answer from these runs"

    def row(name):
        word, why = verdict(name)
        for plugin, count in sorted(result.get("duplicates", {}).get(name, {}).items()):
            label = _cut(" ".join(clean(plugin).split()), room)
            why += ". Warning: %s loaded %s with the updates, once without" % (
                label, "twice" if count == 2 else "%d times" % count)
        return name, word, why

    found = [row(name) for name in [*versions, *(name for name in untested if name not in versions)]]
    return [(word, name, versions.get(name, ""), why) for name, word, why in
            sorted(found, key=lambda row: [*CHIPS].index(row[1]) if row[1] != "hold" else -1)]


def _blamed(result, clean, room):
    """[(the mods that it names, what broke)] after a game update."""
    return [(", ".join(result["named"].get(what) or ["no mod named"]), words)
            for what, words in _breaks(result, clean, room).items()] if result["word"] == "hold" else []


def _why_held(result, name, n, group, broken):
    """What the runs with this group and nothing else of the updates showed, else all that broke."""
    fits = [run for run in result["search"]
            if {p for p in run["packages"] if p in group or p not in result["untested"]} == {*group}]
    least = min((len(run["packages"]) for run in fits), default=0)      # one that wasn't tested can break something too
    alone = [what for run in fits if len(run["packages"]) == least for what in run["breaks"]]
    words = [broken[what] for what in dict.fromkeys(alone) if what in broken] or [*broken.values()]
    said = (words[0] if words else "") + (" (and %d more)" % (len(words) - 1) if len(words) > 1 else "")
    if _vague(result, n):
        said = "not narrowed further: one of these %d; %s" % (len(group), said)
    elif len(group) > 1:
        said = "held together with %s; %s" % (", ".join(p for p in group if p != name), said)
    return said


def _breaks(result, clean, room):
    """{what gate.shown_in calls it: in words} for all that the updates broke."""
    found = {}
    for c in [result["comparison"], *result["later"]]:
        if c is None:
            continue
        if c["no_start"]:
            why = next((r["why"] for r in reversed(result["after"]) if r["why"]), None)
            found.setdefault(gate.NO_START, "the pack doesn't start" + (" with it" if "game" not in result else "") + (
                ": " + _cut(clean(why), room) if why else ""))
        for kind in ("new", "louder"):
            for sig, rec in c[kind].items():
                found.setdefault(sig, "%s, %s: %s" % (_kind(kind, rec), _of(rec), _cut(clean(rec["text"]), room)))
        for name in c["lost"]:
            found.setdefault(name, "%s no longer loads" % name)
    return found


def _kind(kind, rec):
    where = "at start" if rec["where"] == "boot" else "in play"
    return "new %s" % where if kind == "new" else "louder %s, %d times in a run" % (where, rec["n"])


def _of(rec):
    return "%d of %d runs" % (rec["runs"], rec["of"])


def _cut(text, room):
    return text if len(text) <= room else text[:room] + "..."


# ---- what was played -------------------------------------------------------------------------------------------

def _small_print(result):
    """The lines below the updates: the runs, the errors that decided nothing, and what else there is to know."""
    c, found = result["comparison"], []
    sides = [(side, result[side]) for side in ("before", "after", "search")]
    if any(rows for _, rows in sides):
        found.append(" · ".join("%s: %s" % (side, _played(rows)) for side, rows in sides if rows or side != "search"))
    every = [some for some in [c, *result["later"]] if some]
    once = {sig for some in every for sig in some["once"]} - {sig for some in every for sig in [*some["new"], *some["louder"]]}
    counts = [(len(once), "%s seen in one run only", "error was", "errors were"),
              (len(c["gone"]), "%s " + _gone(result), "error is", "errors are"),
              (len(c["ignored"]), "%s ignored", "known harmless error", "known harmless errors")] if c else []
    said = [words % ("%d %s" % (n, one if n == 1 else many)) for n, words, one, many in counts if n]
    found += [" · ".join(said)] if said else []
    shown = {what for run in result["search"] for what in run["breaks"]}
    alone = [sig for sig in [*c["new"], *c["louder"]] if sig not in shown] if c and shown else []
    if alone:
        found.append("%d more %s came with all the updates, and no smaller set showed %s" % (
            (1, "error", "it") if len(alone) == 1 else (len(alone), "errors", "them")))
    if result["stopped"] and result["word"] == "hold":
        found.append("the gate ended early: %s" % result["stopped"])
    return found + result["notes"]


def _gone(result):
    return "gone on the new build" if "game" in result else "gone with the updates"


def _played(rows):
    filed = [r["at"] for r in rows if r["on_file"]]
    return gate._count(len(rows), "run") + ("%s from %s, on file" % (
        "" if len(filed) == len(rows) else ", %d of them" % len(filed), _day(min(filed))) if filed else "")


def _day(at):
    when = report._when(at)
    return "%s %d" % (when.strftime("%b"), when.day) if when else "an unknown day"


# ---- the page -----------------------------------------------------------------------------------------------------

def _page(result, ctx):
    def clean(text):
        return redact.text(text, ctx)

    def e(text):
        return html.escape(clean(str(text)), quote=True)

    word, sentence = headline(result)
    b = ['<!DOCTYPE html>', '<html lang="en">', "<head>", '<meta charset="utf-8">',
         '<meta name="viewport" content="width=device-width, initial-scale=1">',
         '<meta name="color-scheme" content="light dark">',
         "<title>%s</title>" % e(title(result)), "<style>%s</style>" % CSS, "</head>", "<body>", "<main>",
         "<h1>%s</h1>" % e(title(result)),
         '<p class="dim">Ran %s, with %d seconds of play in a full run.</p>' % (e(report.day(result["at"])), result["play"]),
         '<section class="verdict" aria-label="Verdict">',
         '<p><strong>%s</strong> %s</p>' % (_chip(word), e(sentence)),
         *("<p>%s</p>" % e(line) for line in _small_print(result)), "</section>"]

    game = "game" in result
    if game:
        b.append("<h2>What broke</h2>")
        b += _table("broke", "Each break on the new build, with the mods that it names", ("Mods", "What"), [
            (e(mods), _long(e(words))) for mods, words in _blamed(result, clean, PAGE_CHARS)], "Nothing that the runs showed.")
    else:
        b.append("<h2>What to install and what to hold</h2>")
        b += _table("updates", "Every update, with what the runs say about it", ("Update", "Versions", "Verdict", "Why"), [
            (e(name), '<span class="versions">%s</span>' % e(versions or "not known"), _chip(verdict), _long(e(why)))
            for verdict, name, versions, why in _updates(result, clean, PAGE_CHARS)], "No updates.")

    b.append("<h2>Errors</h2>")
    b += _table("errors", "What the log had on the new build that it didn't have on the old one, and the rest that differs"
                if game else "What the log had with the updates that it didn't have without them, and the rest that differs",
                ("Error", "What", "Runs", "From", "Signature"), [
                    (_long(e(_cut(clean(text), PAGE_CHARS))), e(what), e(seen), e(source), "<code>%s</code>" % e(sig))
                    for text, what, seen, source, sig in _errors(result)], "None.")

    b.append("<h2>Runs</h2>")
    heads = "Run", "Game build" if game else "Updates in it", "Started", "How far it got"
    b += _table("runs", "Every game that counted, played now or on file", heads, [
        (e(r["run"]), _long(e(r["build"] if game else _with(side, r))), e(report.day(r["at"]) + (", on file" if r["on_file"] else "")),
         _long(e(_how_far(r))))
        for side in ("before", "after", "search") for r in result[side]], "No game was played.")
    return "\n".join([*b, "</main>", "</body>", "</html>", ""])


def _chip(word):
    return '<span class="chip %s">%s</span>' % (CHIPS[word], word)


def _long(cell):
    """A cell that can hold a type or package name with no place to break it."""
    return '<span class="long">%s</span>' % cell


def _table(name, caption, heads, rows, empty):
    """A table whose cells are HTML already. Narrow, each row is a card, and a cell says its column."""
    yield '<div class="table-wrapper" tabindex="0" role="region" aria-labelledby="%s-caption"><table>' % name
    yield '<caption id="%s-caption">%s</caption>' % (name, html.escape(caption))
    yield "<thead><tr>%s</tr></thead><tbody>" % "".join('<th scope="col">%s</th>' % head for head in heads)
    for first, *rest in rows:
        yield '<tr><th scope="row">%s</th>%s</tr>' % (first, "".join(
            '<td data-label="%s">%s</td>' % (head, cell) for head, cell in zip(heads[1:], rest)))
    if not rows:
        yield '<tr><td colspan="%d">%s</td></tr>' % (len(heads), empty)
    yield "</tbody></table></div>"


def _errors(result):
    """(text, what it is, in how many runs, the mod or source that logged it, signature), the ones that decided first."""
    every, told = [c for c in [result["comparison"], *result["later"]] if c], set()
    for kind in ("new", "louder", "once", "gone"):
        for sig, rec in {sig: rec for c in reversed(every) for sig, rec in c[kind].items()}.items():
            if kind == "once" and sig in told:
                continue
            told.add(sig)
            what = {"once": "seen in one run only", "gone": _gone(result)}.get(kind) or _kind(kind, rec)
            yield rec["text"], what, _of(rec), rec["plugin"] or rec["source"] or "unknown", sig
    for sig in dict.fromkeys(sig for c in every for sig in c["ignored"]):
        yield "known harmless error", "ignored", "not counted", "your list", sig


def _with(side, run):
    return {"before": "none", "after": "all"}.get(side) or ", ".join(run["packages"])


def _how_far(run):
    if run["reached"] == "played":
        return "played to the end" + (", but %s" % run["why"] if run["why"] else "")
    return "ended early: %s" % (run["why"] or "no reason on record")
