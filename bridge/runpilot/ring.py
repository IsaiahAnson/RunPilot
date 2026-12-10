"""Puts a report page on the Agentic OS ring: a copy in the artifacts folder plus its JSON sidecar."""

import re
from datetime import datetime

from runpilot import config, jsonio

DEFAULT_SVG = ('<rect x="8" y="6" width="32" height="36" rx="4"/><path d="M15 17h18"/><path d="M15 25h18"/>'
               '<path d="M15 33l4 4 8-9"/>')
_SHAPE = re.compile(r"<(rect|path|circle|ellipse|line|polyline|polygon)\b")
_SLUG = re.compile(r"[^a-z0-9-]+")


def check_svg(svg):
    """1 to 4 plain shapes with no fill or stroke attributes, as the ring draws them."""
    if not 1 <= len(_SHAPE.findall(svg)) <= 4 or re.search(r"\b(fill|stroke|style|class)\s*=", svg) \
            or re.search(r"<(?!/?(rect|path|circle|ellipse|line|polyline|polygon)\b)", svg):
        raise ValueError("the ring icon is 1 to 4 plain shapes with no fill, stroke, style or class attributes")
    return svg


def export(paths, html_path, title, note, svg, scenario, keep=False, now=None):
    """Copies html_path to the ring as runpilot-<scenario>-YYYYMMDD-HHMM.html, or runpilot-<scenario>.html with
    keep. A different file already under that name is never overwritten: the copy gets -2, -3 and so on."""
    check_svg(svg)
    now = now or datetime.now().astimezone()
    slug = "runpilot-" + _SLUG.sub("-", str(scenario).lower()).strip("-")
    if not keep:
        slug += "-" + now.strftime("%Y%m%d-%H%M")
    data = html_path.read_bytes()
    n, name = 1, slug
    while True:
        target = paths.artifacts_dir / (name + ".html")
        if not target.exists() or target.read_bytes() == data:
            break
        n += 1
        name = "%s-%d" % (slug, n)
    sidecar = target.with_suffix(".json")
    for p in (target, sidecar):
        config.assert_writable(paths, p)
    paths.artifacts_dir.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        target.write_bytes(data)
    jsonio.write_atomic(sidecar, {"title": title, "icon": "report", "kind": "report",
                                  "created": now.isoformat(timespec="seconds"), "note": note, "svg": svg})
    return target
