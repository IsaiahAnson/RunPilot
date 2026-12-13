"""Pictures a check judges: how bright a captured frame is. A black one shows nothing, so it is no evidence.

Pillow is imported only when a picture file has to be opened, so the rest of the bridge works without it."""

import os

BLACK = 3             # a picture's mean of red, green and blue, 0 to 255: 0.1 to 0.2 under the game's fade


class NoPicture(Exception):
    """There is no picture to judge; the text says why."""


class NoPillow(NoPicture):
    """No picture can be opened on this PC."""


def load(path):
    """The JPEG or PNG at path as an RGB image."""
    try:
        from PIL import Image
    except ImportError:
        raise NoPillow("Pillow isn't installed") from None
    try:
        with Image.open(path, formats=("JPEG", "PNG")) as image:
            return image.convert("RGB")
    except FileNotFoundError:
        raise NoPicture("there is no picture at %s" % path) from None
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
    path = frame.get("path")
    if not (isinstance(path, str) and os.path.isabs(path) and os.path.isfile(path)):
        return None
    try:
        return mean(load(path))
    except NoPillow:
        return None


def black(bright, fade=None):
    """Says that a picture this dark shows nothing, or None when there is something to see or nobody knows. fade
    is what was left of the game's fade to black, so a reader can tell a fade from a dark place."""
    if not _number(bright) or bright >= BLACK:
        return None
    return "the picture is black: brightness %s of 255%s" % (
        round(bright, 2), ", fade %s left" % fade if _number(fade) else "")
