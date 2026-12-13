"""Pictures a check judges: how bright a captured frame is, how much of it changed against another picture, and
what a scenario's screen check may ask for. A picture that is black, missing or unreadable is no evidence.

Pillow is imported only when a picture file has to be opened, so the rest of the bridge works without it."""

import os
from pathlib import Path

BLACK = 3             # a picture's mean of red, green and blue, 0 to 255: 0.1 to 0.2 under the game's fade
CLEAR = 0.02          # how much of the game's fade capture.save takes for none; more of it darkens every pixel
SIZE = (640, 360)     # two pictures are compared at this size
STEP = 24             # a pixel changed when its red, green or blue differs by more than this
# On the pictures on record, one view changed in up to 3.4% of the whole picture by itself, and another view in 30% and
# more. Inside a region it can be far more than that: up to 27% where the monsters stand.
NOISE = 0.034
KEYS = ("frame", "differs_from", "matches", "region", "min_changed", "max_changed")
HOME = "%USERPROFILE%"


class NoPicture(Exception):
    """There is no picture to judge; the text says why, and path is the file it is about, when there is one."""

    def __init__(self, why, path=None):
        super().__init__(why)
        self.path = path


class NotHere(NoPicture):
    """A picture can't be opened from here: its file is gone, or Pillow isn't installed."""


def load(path):
    """The JPEG or PNG at a full path as an RGB image."""
    try:
        from PIL import Image
    except ImportError:
        raise NotHere("Pillow isn't installed") from None
    if not (isinstance(path, str) and os.path.isabs(path) and os.path.isfile(path)):
        raise NotHere("there is no picture at %s" % path)
    try:
        with Image.open(path, formats=("JPEG", "PNG")) as image:
            return image.convert("RGB")
    except Exception as e:                     # a broken file can make the decoder raise nearly anything
        raise NoPicture("can't read the picture %s (%s)" % (path, type(e).__name__)) from None


def mean(image):
    """The mean of an RGB image's red, green and blue, as the plugin counts it."""
    from PIL import ImageStat
    return sum(ImageStat.Stat(image).mean) / 3


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def brightness(frame):
    """A captured frame's brightness, 0 to 255: what the game recorded or, for a frame from an older build, what
    its file shows. None when neither is here to read."""
    if _number(frame.get("brightness")):
        return frame["brightness"]
    try:
        return mean(load(frame.get("path")))
    except NotHere:
        return None


def black(bright, fade=None):
    """Says that a picture this dark shows nothing, or None when there is something to see or nobody knows. fade
    is what was left of the game's fade to black, so a reader can tell a fade from a dark place."""
    if not _number(bright) or bright >= BLACK:
        return None
    return "the picture is black: brightness %s of 255%s" % (
        round(bright, 2), ", fade %s left" % fade if _number(fade) else "")


def changed(one, other, region=None):
    """The share, 0 to 1, of the pixels that differ between two RGB images. region is [x, y, width, height] in
    fractions of the picture, and None is all of it."""
    from PIL import Image, ImageChops
    x, y, width, height = region or (0, 0, 1, 1)
    left, top = min(round(x * SIZE[0]), SIZE[0] - 1), min(round(y * SIZE[1]), SIZE[1] - 1)
    box = (left, top, max(round((x + width) * SIZE[0]), left + 1), max(round((y + height) * SIZE[1]), top + 1))
    red, green, blue = ImageChops.difference(*(
        image.resize(SIZE, Image.Resampling.BOX).crop(box) for image in (one, other))).split()
    counts = ImageChops.lighter(ImageChops.lighter(red, green), blue).histogram()
    return sum(counts[STEP + 1:]) / sum(counts)


# ---- the screen check ------------------------------------------------------------------------------------

def title(args):
    """(name, expect) of a screen check's row. The name holds all that tells two checks of one frame apart,
    because a report shows one row per name."""
    name, what = "screen: %s" % args.get("frame"), "the region" if "region" in args else "the picture"
    if "differs_from" in args:
        name, share = name + " differs from %s" % args["differs_from"], "at least %g%%" % (100 * args["min_changed"])
    elif "matches" in args:      # the whole path: two folders can each hold a view.jpg
        name, share = name + " matches %s" % args["matches"], "at most %g%%" % (100 * args["max_changed"])
    else:
        return name, "a reviewer looks at the frame"
    where = " in %s" % args["region"] if "region" in args else ""
    expect = "%s of %s changed" % (share, what)
    if "matches" in args and not where:      # one small thing is lost in a whole picture, there or not
        expect = "the same view: " + expect
    return "%s%s, %s" % (name, where, share), expect


def judge(args, frames):
    """(status, evidence, data) of a screen check on the frames a variant captured: LOOK for a person, or PASS or
    FAIL when the check names something to compare with. Raises NoPicture when a picture it needs is no use."""
    frame = _captured(frames, args.get("frame"))
    path = frame.get("path")
    if "differs_from" not in args and "matches" not in args:
        evidence = ["frame %s" % path]
        if frame.get("gameTime") is not None:
            evidence.append("game time %s" % frame["gameTime"])
        return "LOOK", evidence, {"frame": path, "gameTime": frame.get("gameTime")}
    if "differs_from" in args:
        other = _captured(frames, args["differs_from"])
        _comparable(frame, other)
    else:
        other = _shows({"path": args["matches"]})
        _comparable(frame)
    against = other.get("path")
    pictures = load(path), load(against)
    if "differs_from" in args and pictures[0].size != pictures[1].size:      # scaling alone changes fine detail
        raise NoPicture("the two pictures have different sizes, %dx%d and %dx%d, and differ for that alone"
                        % (pictures[0].size + pictures[1].size), path)
    share = changed(*pictures, args.get("region"))
    ok = share >= args["min_changed"] if "differs_from" in args else share <= args["max_changed"]
    evidence = ["%.2f%% of %s changed" % (100 * share, "the region" if "region" in args else "the picture"),
                "frame %s against %s" % (path, against)]
    return "PASS" if ok else "FAIL", evidence, {"frame": path, "against": against, "changed": share}


def _captured(frames, name):
    for frame in frames:
        if frame.get("name") == name:
            return _shows(frame)
    raise NoPicture("no captured frame named %s" % name)


def _shows(frame):
    """frame itself, once it isn't known to be black: a black picture differs from every other one."""
    why = black(brightness(frame), frame.get("fade"))
    if why:
        raise NoPicture(why, frame.get("path"))
    return frame


def _comparable(*frames):
    """Raises NoPicture when captured frames would differ all over for a reason outside the game's world, or when
    nobody knows whether they would."""
    for frame in frames:
        fade = frame.get("fade")
        if not _number(fade):
            raise NoPicture("the game didn't say how much of its fade lies over the picture; a plugin from an older build "
                            "never does", frame.get("path"))
        if fade > CLEAR:
            raise NoPicture("the game's fade still lies over the picture: %s left" % fade, frame.get("path"))
    if len({bool(frame.get("hud")) for frame in frames}) > 1:
        raise NoPicture("only one of the two pictures shows the HUD", frames[0].get("path"))


def _need(cond, what):
    if not cond:
        raise ValueError(what)


def parse(args, phases, folder):
    """A screen check's args as a scenario writes them, with matches as a full path. phases are the scenario's
    parsed steps, whose captures give the frames their names; folder is its file's. Raises ValueError with what is
    wrong."""
    args = dict(args)
    unknown = [str(k) for k in args if k not in KEYS]        # a misspelt key would leave a row nobody grades
    _need(not unknown, "screen doesn't know %s; it takes %s" % (", ".join(unknown), ", ".join(KEYS)))
    _need(isinstance(args.get("frame"), str), "screen needs frame: the name of a captured frame")
    others = [k for k in ("differs_from", "matches") if k in args]
    _need(len(others) < 2, "screen takes only one of differs_from and matches")
    for key, partners in (("min_changed", ("differs_from",)), ("max_changed", ("matches",)),
                          ("region", ("differs_from", "matches"))):
        _need(key not in args or set(partners) & set(others), "%s goes with %s" % (key, " or ".join(partners)))
    captured = [step["arg"]["name"] for steps in phases.values() for step in steps if step["kind"] == "capture"]
    for key in ("frame", "differs_from"):
        _need(captured.count(args.get(key)) < 2, "%s: more than one step captures a frame named %s, and a row shows "
              "only one of them; give each capture its own name" % (key, args.get(key)))
    if not others:
        return args
    for key in ("frame", "differs_from"):
        _need(key not in args or (isinstance(args[key], str) and args[key] in captured),
              "%s: no step captures a frame named %s" % (key, args.get(key)))
    _need(args["frame"] != args.get("differs_from"), "a frame can't differ from itself")
    if "region" in args:
        _need(_inside(args["region"]), "region is [x, y, width, height] in fractions of the picture, 0 to 1, and "
              "lies inside it, not %r" % (args["region"],))
        if args["region"] == [0, 0, 1, 1]:
            del args["region"]               # the whole picture by another name
    share = "min_changed" if "differs_from" in args else "max_changed"
    _need(share in args, "%s needs %s, a share of the pixels. How much changes by itself depends on the view and the "
          "region, so there is no default" % (others[0], share))
    # At least 0%, or at most 100%, would pass whatever the picture shows.
    if share == "min_changed":
        least = args[share]
        _need(_number(least) and 0 < least <= 1, "min_changed is a share above 0 and up to 1, not %r" % (least,))
        _need("region" in args or least > NOISE, "min_changed %g is no change: up to %g%% of the whole picture changes "
              "by itself. Ask for more, or name a region around the thing that should change" % (least, 100 * NOISE))
    else:
        most = args[share]
        _need(_number(most) and 0 <= most < 1, "max_changed is a share from 0 and below 1, not %r" % (most,))
    if "matches" in args:
        args["matches"] = _reference(args["matches"], folder)
    return args


def _inside(region):
    if not (isinstance(region, list) and len(region) == 4 and all(_number(v) and 0 <= v <= 1 for v in region)):
        return False
    x, y, width, height = region
    return width > 0 and height > 0 and x + width <= 1 and y + height <= 1


def _reference(text, folder):
    """The full path of a reference picture. It is written relative to the scenario file or from %USERPROFILE%, so
    no scenario holds a personal path. One inside a git tree is refused: a repo gets pushed, and a picture of the
    game isn't ours to publish and can show a player's name."""
    _need(isinstance(text, str) and text, "matches is the path of a reference picture, not %r" % (text,))
    if text.startswith(HOME):
        path = Path(text.replace(HOME, os.environ.get("USERPROFILE", ""), 1))
    else:
        path = Path(text)
        _need(not path.drive and not path.root,
              "matches is a path relative to the scenario file, or one that starts with %s: %s" % (HOME, text))
        path = Path(folder) / path
    path = path.resolve()
    tree = next((p for p in path.parents if (p / ".git").exists()), None)
    _need(tree is None, "%s lies in the git tree of %s, and a picture of the game stays out of git: keep it in the "
          "lab, for example under %s/RoR2TestLab/references" % (text, tree and tree.name, HOME))
    return str(path)
