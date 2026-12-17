"""Writes a result set's report: report.md and one self-contained report.html in the set's folder.

The page has inline CSS only, no script and no network reference. Every string goes through redact.text and
then html.escape. Frames taken with the HUD hidden are embedded as JPEG data URIs; HUD-on frames, which show
a player name, are only named. Crash dumps never leave the run folder. Writing a report keeps its runs: each
run the set names gets a `keep` file, so retention leaves it and its frames alone.
"""

import base64
import html
import json
import re
from datetime import datetime
from pathlib import Path

from runpilot import baseline, checks, config, jsonio, launcher, picture, redact

SET_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")

MAX_FRAME_BYTES = 2 * 1024 * 1024
MAX_EVENTS = 60
MAX_LOGS = 40
KEY_EVENT_PREFIXES = ("harness.", "run.", "stage.", "character.death", "projectile.", "state.")
ROUND = "RunPilot bot round (isolated profile)"
EVIDENCE_CHARS = 400            # how much of one evidence line a report shows
SETTINGS_CHARS = 1000           # and of the list of settings
SETTING_CHARS = 60              # and of one name or value in it
EVIDENCE = {"minimal": "Isolated: minimal lab profile", "mirror": "Seen: mirror of the full profile"}

CSS = """
:root{color-scheme:light dark;--bg:#f6f7f9;--card:#fff;--ink:#16181d;--dim:#565c68;--line:#d5d9e0;--head:#eceff3;
--pass:#0b6b3a;--pass-bg:#dff5e8;--fail:#a1161f;--fail-bg:#fde3e4;--warn:#7a4b00;--warn-bg:#fdeecb;
--skip:#454b57;--skip-bg:#e6e8ec}
@media (prefers-color-scheme:dark){:root{--bg:#111318;--card:#1a1d24;--ink:#e9ebf0;--dim:#a3a9b6;--line:#343a46;
--head:#232731;--pass:#7fe0a8;--pass-bg:#11351f;--fail:#ff9aa0;--fail-bg:#451a1d;--warn:#ffd27a;--warn-bg:#40300c;
--skip:#c3c8d2;--skip-bg:#2a2f3a}}
*{box-sizing:border-box}
body{margin:0;background-color:var(--bg);color:var(--ink);font:16px/1.5 system-ui,"Segoe UI",sans-serif}
main{max-inline-size:72rem;margin-inline:auto;padding:1.5rem 1rem 3rem}
h1{font-size:1.5rem;line-height:1.25;margin:0 0 .25rem}
h2{font-size:1.15rem;margin:2rem 0 .5rem}
h3{font-size:1rem;margin:1rem 0 .25rem}
p,li{max-inline-size:75ch}
.dim{color:var(--dim)}
.verdict{background-color:var(--card);border:1px solid var(--line);border-radius:.5rem;padding:1rem;margin-block:1rem}
.verdict strong{font-size:1.25rem}
.chip{display:inline-block;padding:0 .5em;border-radius:.3em;font-weight:600;font-size:.85em;white-space:nowrap}
.PASS{color:var(--pass);background-color:var(--pass-bg)}
.FAIL{color:var(--fail);background-color:var(--fail-bg)}
.INCONCLUSIVE,.LOOK,.HELD{color:var(--warn);background-color:var(--warn-bg)}
.SKIP{color:var(--skip);background-color:var(--skip-bg)}
.table-wrapper{overflow:auto;max-inline-size:100%;container-type:inline-size;border:1px solid var(--line);
border-radius:.5rem;background-color:var(--card)}
table{border-collapse:separate;border-spacing:0;inline-size:100%}
caption{text-align:start;padding:.5rem .75rem;font-weight:600}
th,td{text-align:start;vertical-align:top;padding:.5rem .75rem;border-block-start:1px solid var(--line)}
thead{position:sticky;inset-block-start:0;z-index:1}
thead th{background-color:var(--head)}
tbody th{position:sticky;inset-inline-start:0;background-color:var(--card);font-weight:600}
td ul{margin:.25rem 0 0;padding-inline-start:1.1rem}
td li{overflow-wrap:anywhere}
@container (width < 640px){
table,caption,thead,tbody,tr,th,td{display:block}
thead{display:none}
tr{border-block-end:2px solid var(--line)}
tbody th{position:static;background-color:var(--head)}
td[data-label]::before{content:attr(data-label) ": ";font-weight:600;color:var(--dim)}
}
details{background-color:var(--card);border:1px solid var(--line);border-radius:.5rem;padding:.5rem .75rem;margin-block:.5rem}
summary{cursor:pointer;font-weight:600}
pre{overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font:13px/1.45 ui-monospace,Consolas,monospace;margin:.5rem 0}
figure{margin:1rem 0}
figure img{max-inline-size:100%;block-size:auto;border:1px solid var(--line);border-radius:.5rem;display:block}
figcaption{color:var(--dim);font-size:.9rem;margin-block-start:.25rem}
ol.events{padding-inline-start:0;list-style:none}
ol.events li{display:flex;gap:.75rem;border-block-start:1px solid var(--line);padding-block:.2rem}
ol.events time{flex:none;color:var(--dim);font-variant-numeric:tabular-nums}
code{overflow-wrap:anywhere}
"""


def _when(value):
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value).astimezone()
        return datetime.fromisoformat(str(value))
    except (ValueError, OSError, OverflowError):
        return None


def clock(value):
    """A 12-hour time such as 11:42:07 PM, or "" when value isn't a time."""
    dt = _when(value)
    return dt.strftime("%I:%M:%S %p").lstrip("0") if dt else ""


def day(value):
    dt = _when(value)
    return "%s %d, %d at %s" % (dt.strftime("%b"), dt.day, dt.year, dt.strftime("%I:%M %p").lstrip("0")) if dt else ""


def evidence_level(rs):
    return EVIDENCE.get(rs.get("profile_kind") or "minimal", EVIDENCE["minimal"])


def overall(rs):
    """(word, sentence) for the whole set. PASS takes a verdict for every variant and no row that says anything but a
    word known to be fine: a word from a newer check, or a set somebody edited, is INCONCLUSIVE."""
    held = rs.get("held")
    if held:
        changed = held.get("steam_changed")
        what = ", ".join(str(x) for x in changed) if isinstance(changed, (list, tuple)) else str(changed or "unknown")
        return "HELD", ("Held for your decision: run %s (variant %s) found Steam changes (%s). The game is %s. "
                        "Nothing else ran. `rp stop %s --yes` ends that game once you've looked."
                        % (held.get("run_id"), held.get("variant"), what,
                           "paused" if held.get("paused") else "not paused", held.get("run_id")))
    verdicts = rs.get("verdicts") or {}
    parts = ", ".join("%s %s" % (k, v) for k, v in verdicts.items())
    values = list(verdicts.values())
    if rs.get("comparable") is False:
        return "FAIL", "Not comparable: the variants differ in more than the toggle (%s). %s" % (
            "; ".join(str(d) for d in rs.get("diffs") or []), parts)
    for word in ("FAIL", "INCONCLUSIVE"):
        if word in values:
            return word, "%s: %s" % (word, parts)
    if values and all(v == "SKIP" for v in values):
        return "SKIP", "SKIP: %s" % parts
    skipped = [k for k, v in verdicts.items() if v == "SKIP"]
    if skipped:
        return "INCONCLUSIVE", "INCONCLUSIVE: %s didn't run, so the variants aren't compared. %s" % (
            ", ".join(skipped), parts)
    odd = ["%s %s" % (name, v) for name, v in verdicts.items() if v != "PASS"]
    odd += ["%s: %s %s" % (name, row.get("status"), row.get("name")) for name, rows in (rs.get("rows") or {}).items()
            for row in rows if row.get("status") not in checks.FINE]
    if odd or not verdicts:
        return "INCONCLUSIVE", "INCONCLUSIVE: %s" % ("not every result is a pass (%s). %s" % ("; ".join(odd[:3]), parts)
                                                     if odd else "nothing was graded")
    if any((v.get("game") or {}).get("kept") for v in rs.get("variants") or []):
        return "INCONCLUSIVE", "INCONCLUSIVE: ran in a kept game, which never gives the final verdict (--fresh does). %s" % parts
    return "PASS", "PASS: %s%s" % (parts, "; " + checks.NO_BEHAVIOUR if checks.no_behaviour(rs) else "")


def shared(rs):
    """What to know about the games the runs were played in: which runs used a kept game or weren't the first in
    theirs, and which games didn't start the lab's usual way. "" when that is all as usual."""
    variants, said, starts = rs.get("variants") or [], [], {}
    kept = [(v["game"].get("nth", 1), v["variant"]) for v in variants if (v.get("game") or {}).get("kept")]
    if kept:
        said.append("%s. A kept game never gives the final verdict; run with --fresh for the final proof." % "; ".join(
            "%s (run %d in its game): %s" % ("Kept game" if not i else "kept game", nth, name)
            for i, (nth, name) in enumerate(kept)))
    later = [(v["game"]["nth"], v["variant"]) for v in variants
             if (v.get("game") or {}).get("nth", 1) > 1 and not (v.get("game") or {}).get("kept")]
    if later:
        said.append("%s. A run in a game of its own (--fresh) is the final proof." % "; ".join(
            "%s %d in its game: %s" % ("run" if i else "Run", nth, name) for i, (nth, name) in enumerate(later)))
    for v in variants:
        if v.get("start"):
            starts.setdefault(v["start"], []).append(v["variant"])
    return " ".join(said + ["%s: %s." % (start, ", ".join(names)) for start, names in starts.items()])


def settings(rs, clean, room=SETTINGS_CHARS):
    """"2 settings differ from this build's defaults: [Horn] Mode = Free (default Hold), ..." for what was
    side-loaded, or "" when none does. Variants that had different ones are told apart. clean redacts, and what it
    returns is cut, never the other way round."""
    groups = settings_groups(rs)
    said = []
    for found, read, names in groups:
        text = _differing(found, clean, room // len(groups)) if found \
            else "no setting differs" if read else "settings not on record"
        said.append(text if len(groups) == 1 else "%s: %s" % (clean(", ".join(names)), text))
    return "; ".join(said)


def settings_groups(rs):
    """[(the settings that differ from their defaults, whether any could be read, variants)], the variants with the same
    ones together, or [] when nothing differs in any. A variant with nothing side-loaded on isn't in it: it has none
    to compare."""
    groups = {}
    for v in rs.get("variants") or []:
        found, read = v.get("settings") or [], bool(v.get("settings") or _read(v))
        if read or v.get("settings_unread"):
            groups.setdefault(json.dumps([found, read]), []).append(v["variant"])
    groups = [(*json.loads(key), names) for key, names in groups.items()]
    return groups if any(found for found, _, _ in groups) else []


def _differing(found, clean, room):
    def short(value):
        value = clean(value) or "empty"
        return value if len(value) <= SETTING_CHARS else value[:SETTING_CHARS] + "..."
    shown = []
    for s in found:
        item = "%s = %s (default %s)" % (short(s["key"]), short(s["saved"]), short(s["default"]))
        room -= len(item)
        if shown and room < 0:
            shown.append("and %d more" % (len(found) - len(shown)))
            break
        shown.append(item)
    what = "1 setting differs from this build's default" if len(found) == 1 \
        else "%d settings differ from this build's defaults" % len(found)
    return "%s: %s" % (what, ", ".join(shown))


def scenario_file(rs):
    """The file the set was played from, {name, sha256, text}, or None: older sets don't hold it. The sha256 is that of
    the file, the text has personal values masked."""
    f = rs.get("scenario_file")
    if not isinstance(f, dict) or not all(isinstance(f.get(k), str) for k in ("name", "sha256", "text")):
        return None
    return dict(f, text=f["text"].replace("\r\n", "\n"))


def frame_file(paths, run_id, record):
    """The frame's file when it is a JPEG inside this run's frames folder and small enough to embed."""
    frames = (paths.lab_root / "runs" / str(run_id) / "frames").resolve()
    raw = record.get("path")
    if not isinstance(raw, str) or not raw:
        return None
    p = Path(raw)
    p = (p if p.is_absolute() else frames / p).resolve()
    if frames not in p.parents or p.suffix.lower() not in (".jpg", ".jpeg") or not p.is_file():
        return None
    return p if p.stat().st_size <= MAX_FRAME_BYTES else None


def safety(v):
    """Plain lines about one variant's saves: baseline.describe of its stop record."""
    stop = v.get("stop")
    if not isinstance(stop, dict):
        return "No stop record: the save check didn't run for this variant."
    if stop.get("held"):
        return "Held: the stop found Steam changes and left the decision to you."
    if launcher.still_there(stop):
        return launcher.still_there(stop) + "."
    try:
        return baseline.describe(stop["diff"], v.get("run_id"))
    except (KeyError, TypeError):
        return "No save comparison in the stop record: treat the saves as unchecked."


def guard_blocks(v):
    """(what, first plugin, count) for each kind of blocked write other than OutputBadFileResults."""
    seen = {}
    for e in v.get("events") or []:
        if e.get("kind") != "harness.guard_blocked":
            continue
        data = e.get("data") or {}
        what = str(data.get("what"))
        if what == "OutputBadFileResults":
            continue
        key = (what, str(data.get("firstPlugin") or "unknown"))
        seen[key] = seen.get(key, 0) + 1
    return [(what, plugin, n) for (what, plugin), n in seen.items()]


def key_events(v):
    events = [e for e in v.get("events") or [] if str(e.get("kind", "")).startswith(KEY_EVENT_PREFIXES)]
    return events[:MAX_EVENTS], max(0, len(events) - MAX_EVENTS)


def log_groups(v):
    """Warnings and errors grouped by signature: (count, record), most frequent first."""
    groups = {}
    for r in (v.get("startup_logs") or []) + (v.get("logs") or []):
        if str(r.get("level", "")).lower() not in ("error", "warning", "fatal", "exception"):
            continue
        key = r.get("sig") or r.get("text")
        if key in groups:
            groups[key][0] += int(r.get("repeat") or 1)
        else:
            groups[key] = [int(r.get("repeat") or 1), r]
    ordered = sorted(groups.values(), key=lambda g: -g[0])
    return ordered[:MAX_LOGS], max(0, len(ordered) - MAX_LOGS)


def _pc_row(rs, variant):
    for row in (rs.get("rows") or {}).get(variant) or []:
        if row.get("name") == "didn't take your PC":
            return row
    return None


def keep_runs(paths, rs):
    """Writes an empty keep file into each run folder the set names."""
    kept = []
    for v in rs.get("variants") or []:
        run = paths.lab_root / "runs" / str(v.get("run_id"))
        if v.get("run_id") and run.is_dir():
            config.assert_writable(paths, run / "keep")
            (run / "keep").touch()
            kept.append(v["run_id"])
    return kept


def load(paths, set_id):
    if not SET_NAME.match(str(set_id)) or ".." in str(set_id):
        raise ValueError("a result set is named like 20261209-101500-<scenario>")
    path = paths.lab_root / "results" / set_id / "results.json"
    rs = jsonio.read(path)
    if not isinstance(rs, dict):
        raise FileNotFoundError("no result set named %s" % set_id)
    return rs


def write(paths, rs, ctx=None):
    """Writes report.md and report.html into the set's folder and returns their paths."""
    ctx = ctx or redact.Context.load(paths)
    folder = paths.lab_root / "results" / str(rs["set_id"])
    md_path, html_path = folder / "report.md", folder / "report.html"
    for p in (md_path, html_path):
        config.assert_writable(paths, p)
    folder.mkdir(parents=True, exist_ok=True)
    md_path.write_text(_markdown(rs, ctx), encoding="utf-8", newline="\n")
    html_path.write_text(_page(paths, rs, ctx), encoding="utf-8", newline="\n")
    keep_runs(paths, rs)
    return md_path, html_path


# --- markdown ---

def _markdown(rs, ctx):
    r = lambda s: redact.text(s, ctx).replace("|", "\\|").replace("\n", " ")
    cut = lambda s: _cut(redact.text(s, ctx)).replace("|", "\\|").replace("\n", " ")
    variants = [v["variant"] for v in rs.get("variants") or []]
    word, sentence = overall(rs)
    out = ["# RunPilot: %s" % r(rs.get("scenario")), "", r(sentence), "",
           "%s. Evidence level: %s. Ran %s.%s" % (ROUND, evidence_level(rs), day(rs.get("created")),
                                                  " " + r(shared(rs)) if shared(rs) else ""), ""]
    out += _settings_note(rs, r) + _prepared_note(rs, cut)
    played = scenario_file(rs)
    out += ["Scenario file: %s." % ("[`%s`](#scenario-as-played), sha256 `%s`" % (r(played["name"]), r(played["sha256"]))
                                    if played else "not on record"), ""]
    names = _row_names(rs, variants)
    if names:
        out += ["| Check | Expectation | " + " | ".join(r(v) for v in variants) + " |",
                "|---|---|" + "---|" * len(variants)]
        for name in names:
            cells, expect = [], _expectation(rs, variants, name)
            for variant in variants:
                row = _row(rs, variant, name)
                cells.append("%s: %s" % (row["status"], "; ".join(cut(x) for x in row.get("evidence") or []))
                             if row else "")
            out.append("| %s | %s | %s |" % (r(name), r(expect), " | ".join(cells)))
        out.append("")
    out.append("## Save safety")
    for v in rs.get("variants") or []:
        out.append("- %s: %s" % (r(v["variant"]), r(safety(v))))
        for what, plugin, n in guard_blocks(v):
            out.append("  - blocked %s from %s (%d)" % (r(what), r(plugin), n))
    if played:
        text = redact.text(played["text"], ctx).rstrip("\n")
        fence = "`" * max([3] + [len(run) + 1 for run in re.findall("`{3,}", text)])
        out += ["", "## Scenario as played", "", fence + "yaml", text, fence]
    return "\n".join(out) + "\n"


def _settings_note(rs, clean):
    """The line on the settings of what was side-loaded, and the empty one after it. A set that side-loaded no DLL, or
    is from before they were on record, has none. A DLL that was off in every game has none on record either, which
    isn't the same as none that differs."""
    variants = [v for v in rs.get("variants") or [] if "settings" in v]
    said = list(filter(None, [settings(rs, clean)]))
    read = set().union(*map(_read, variants))
    unread = [to for v in variants for to in [*v["settings_unread"], *_dlls(v)]
              if to not in read or to in v["settings_unread"]]
    if unread:
        names = dict.fromkeys(to.rsplit("/", 1)[-1] for to in unread)
        said.append("Settings not on record: %s" % clean(", ".join(names)))
    elif read and not said:
        said.append("No setting of what was side-loaded differs from this build's defaults")
    return [". ".join(said) + ".", ""] if said else []


def _dlls(v):
    """{place: whether it was on} for the side-loaded DLLs of a variant. Sets from before that was on record say on."""
    loads = (v.get("build") or {}).get("sideloads") or []
    return {s["to"]: s.get("on", True) for s in loads if s["to"].casefold().endswith(".dll")}


def _read(v):
    """The side-loaded DLLs whose settings a variant has on record."""
    return {to for to, on in _dlls(v).items() if on} - set(v.get("settings_unread") or [])


def _prepared_note(rs, clean):
    """What was done to the lab before the set's first launch. A rebuild can have taken in other versions of the mods,
    and nothing else in a report shows that."""
    said = ["- " + clean(line) for line in rs.get("prepared") or []]
    return ["Before the first launch:", ""] + said + [""] if said else []


def _cut(s):
    """An evidence line at report length. s is already redacted, so the cut can't split a personal value."""
    return s if len(s) <= EVIDENCE_CHARS else s[:EVIDENCE_CHARS] + " ... (%d more characters)" % (len(s) - EVIDENCE_CHARS)


def _row_names(rs, variants):
    """Every check once, in the variants' order. One that says what broke at the start is first, in whichever variant."""
    names = []
    for variant in variants:
        for row in (rs.get("rows") or {}).get(variant) or []:
            if row["name"] not in names:
                names.append(row["name"])
    broke = {row["name"] for variant, row in checks.causes(rs) if variant in variants}
    return sorted(names, key=lambda name: name not in broke)


def _expectation(rs, variants, name):
    """Keep different requirements on the same row labelled by variant."""
    values = [(v, (_row(rs, v, name) or {}).get("expect")) for v in variants]
    known = [(v, text) for v, text in values if text]
    if not known:
        return ""
    if len({text for _, text in known}) == 1:
        return known[0][1]
    return " / ".join("%s = %s" % pair for pair in known)


def _row(rs, variant, name):
    for row in (rs.get("rows") or {}).get(variant) or []:
        if row["name"] == name:
            return row
    return None


# --- html ---

def _page(paths, rs, ctx):
    e = lambda s: html.escape(redact.text("" if s is None else s, ctx), quote=True)
    variants = rs.get("variants") or []
    names = [v["variant"] for v in variants]
    word, sentence = overall(rs)
    title = "RunPilot: %s" % rs.get("scenario")
    b = ['<!DOCTYPE html>', '<html lang="en">', "<head>", '<meta charset="utf-8">',
         '<meta name="viewport" content="width=device-width, initial-scale=1">',
         '<meta name="color-scheme" content="light dark">',
         "<title>%s</title>" % e(title), "<style>%s</style>" % CSS, "</head>", "<body>", "<main>",
         "<h1>%s</h1>" % e(title),
         '<p class="dim">Ran %s. Issue %s%s.</p>' % (
             e(day(rs.get("created"))), e(rs.get("issue") or "none"),
             e(", regression check %s" % ", ".join(str(x) for x in rs["regression"]) if rs.get("regression") else "")),
         '<section class="verdict" aria-label="Verdict">',
         '<p><strong><span class="chip %s">%s</span></strong> %s</p>' % (
             word, "Held for your decision" if word == "HELD" else word, e(sentence)),
         "<p>%s. Evidence level: %s%s</p>" % (e(ROUND), e(evidence_level(rs)),
                                              ". " + e(shared(rs)) if shared(rs) else "")]
    played = scenario_file(rs)
    b.append("<p>Scenario file: %s.</p>" % ('<a href="#scenario-text">%s</a>, sha256 <code>%s</code>'
                                            % (e(played["name"]), e(played["sha256"])) if played else "not on record"))
    b.append("</section>")

    b.append('<h2 id="checks">Checks</h2>')
    rows = _row_names(rs, names)
    b.append('<div class="table-wrapper" tabindex="0" role="region" aria-labelledby="checks-caption"><table>')
    b.append('<caption id="checks-caption">Each check, what it expects, and what each variant showed</caption>')
    b.append("<thead><tr><th scope=\"col\">Check</th><th scope=\"col\">Expectation</th>%s</tr></thead><tbody>"
             % "".join('<th scope="col">%s</th>' % e(n) for n in names))
    for name in rows:
        expect = _expectation(rs, names, name)
        cells = []
        for n in names:
            row = _row(rs, n, name)
            if row is None:
                cells.append('<td data-label="%s"><span class="dim">not checked</span></td>' % e(n))
                continue
            evidence = "".join("<li>%s</li>" % e(_cut(redact.text(x, ctx))) for x in row.get("evidence") or [])
            cells.append('<td data-label="%s"><span class="chip %s">%s</span>%s</td>' % (
                e(n), e(row["status"]), e(row["status"]), "<ul>%s</ul>" % evidence if evidence else ""))
        b.append('<tr><th scope="row">%s</th><td data-label="Expectation">%s</td>%s</tr>'
                 % (e(name), e(expect), "".join(cells)))
    if not rows:
        b.append('<tr><td colspan="%d">No checks ran.</td></tr>' % (2 + len(names)))
    b.append("</tbody></table></div>")

    b.append('<h2 id="timeline">Phases and key events</h2>')
    for v in variants:
        b.append("<h3>%s <span class=\"dim\">(run %s, attempt %s)</span></h3>" % (
            e(v["variant"]), e(v.get("run_id")), e(v.get("attempt"))))
        if v.get("error"):
            b.append('<p><span class="chip FAIL">FAIL</span> %s</p>' % e(v["error"]))
        phases = v.get("phases") or {}
        if phases:
            b.append("<ul>%s</ul>" % "".join(
                "<li>%s: %s%s</li>" % (e(p), e(s.get("status")), e(" (%s)" % s["why"] if s.get("why") else ""))
                for p, s in phases.items()))
        events, more = key_events(v)
        if events:
            b.append("<details><summary>%d key events</summary><ol class=\"events\">" % (len(events) + more))
            for ev in events:
                data = json.dumps(ev.get("data") or {}, ensure_ascii=False, sort_keys=True)
                b.append("<li><time>%s</time><span>%s %s</span></li>" % (
                    e(clock(ev.get("wall"))), e(ev.get("kind")),
                    e(((data if data != "{}" else "") + (" (while the game started)" if ev.get("boot") else "")).strip())))
            b.append("</ol>%s</details>" % ("<p class=\"dim\">%d more in events.jsonl.</p>" % more if more else ""))

    b.append('<h2 id="logs">Log excerpts</h2>')
    for v in variants:
        groups, more = log_groups(v)
        b.append("<h3>%s</h3>" % e(v["variant"]))
        if not groups:
            b.append('<p class="dim">No warnings or errors.</p>')
        for count, rec in groups:
            stack = "\n".join(str(rec.get("stack") or "").splitlines()[:6])
            b.append("<details><summary>%s &times;%d: %s</summary><pre>%s</pre><p class=\"dim\">%s</p></details>" % (
                e(str(rec.get("level", "")).lower()), count, e(redact.text(rec.get("text") or "", ctx)[:160]),
                e("%s\n%s" % (rec.get("text") or "", stack)),
                e("plugin %s, source %s, signature %s%s" % (
                    rec.get("plugin") or "unknown", rec.get("source") or "unknown", rec.get("sig") or "none",
                    ", first logged while the game started" if rec.get("startup") or rec.get("boot") else ""))))
        if more:
            b.append('<p class="dim">%d more signatures in logs.jsonl.</p>' % more)

    b.append('<h2 id="frames">Frames</h2>')
    any_frame = False
    for v in variants:
        for rec in v.get("frames") or []:
            any_frame = True
            black = picture.black(rec.get("brightness"), rec.get("fade"))
            caption = "%s, %s, phase %s%s" % (v["variant"], rec.get("name"), rec.get("phase"),
                                              "; " + black if black else "")
            f = None if rec.get("hud") else frame_file(paths, v.get("run_id"), rec)
            if f is not None:
                uri = "data:image/jpeg;base64," + base64.b64encode(f.read_bytes()).decode("ascii")
                b.append('<figure><img src="%s" alt="%s"><figcaption>%s</figcaption></figure>' % (
                    uri, e("Game frame: " + caption), e(caption)))
            else:
                why = "HUD on, so it is named only" if rec.get("hud") else "file not found in the run's frames folder"
                b.append("<p>%s: <code>%s</code> <span class=\"dim\">(%s)</span></p>" % (
                    e(caption), e("runs\\%s\\frames\\%s" % (v.get("run_id"), Path(str(rec.get("path") or "")).name)),
                    e(why)))
    if not any_frame:
        b.append('<p class="dim">No frames were captured.</p>')

    b.append('<h2 id="manifest">Manifest</h2>')
    for v in variants:
        m = v.get("manifest") or {}
        profile = m.get("profile") if isinstance(m.get("profile"), dict) else {}
        game = m.get("game") if isinstance(m.get("game"), dict) else {}
        b.append("<h3>%s</h3><p>Seed %s, game %s build %s, mod-list hash %s, determinism %s, evidence level %s.</p>" % (
            e(v["variant"]), e(m.get("seed")), e(game.get("version")), e(game.get("buildId")),
            e(profile.get("pluginsHash")), e(m.get("level")), e(evidence_level(rs))))
        b.append("<details><summary>Full manifest</summary><pre>%s</pre></details>"
                 % e(json.dumps(m, indent=2, ensure_ascii=False, sort_keys=True)))

    b.append('<h2 id="safety">Save safety</h2>')
    for v in variants:
        b.append("<h3>%s</h3><pre>%s</pre>" % (e(v["variant"]), e(safety(v))))
        blocks = guard_blocks(v)
        if blocks:
            b.append("<p>Writes the guard blocked:</p><ul>%s</ul>" % "".join(
                "<li>%s, first plugin %s (%d)</li>" % (e(what), e(plugin), n) for what, plugin, n in blocks))
        pc = _pc_row(rs, v["variant"])
        if pc:
            b.append('<p>%s: <span class="chip %s">%s</span> %s</p>' % (
                e("Didn't take your PC"), e(pc["status"]), e(pc["status"]),
                e("; ".join(str(x) for x in pc.get("evidence") or []))))

    if played:                             # a link to something inside a closed details opens it
        b.append('<h2 id="scenario">Scenario as played</h2>')
        b.append('<details><summary>%s, %d lines</summary><pre id="scenario-text"><code>%s</code></pre></details>' % (
            e(played["name"]), len(played["text"].splitlines()), e(played["text"])))
    b += ["</main>", "</body>", "</html>"]
    return "\n".join(b) + "\n"
