"""A list of scenario steps, played in the live run: rp do and the MCP tool do. The scenario runner plays them, so a step
has the name, the check and the wait it has in a scenario file. Several calls to the game take one program start."""

import json
import types

import yaml

from . import redact, steps

STEP_CHARS = 120               # how much of a step its line shows
ANSWER_CHARS = 300             # and of an answer that isn't a call step's


class Stopped(Exception):
    """A step failed, and the ones after it weren't played. Its cause is what the runner raised."""


class Player(steps.Runner):
    """The scenario runner, which also keeps what the game answered to the step it plays."""
    answer = None

    def call(self, command, args=None, timeout_s=steps.CALL_S):
        self.answer = super().call(command, args, timeout_s)
        return self.answer


def load(text):
    """check for a list written as YAML or JSON."""
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise steps.StepError("the list isn't valid YAML: %s" % " ".join(str(e).split())) from None
    if isinstance(raw, dict) and ("steps" in raw or "phases" in raw):
        raise steps.StepError("that is a scenario; rp scenario run plays it, and rp do takes the list under its steps")
    return check(raw)


def check(raw):
    """The steps of a list, all of them checked before any is played. Raises StepError, which names every wrong one."""
    if not isinstance(raw, list):
        raise steps.StepError("rp do takes a list of steps, like - tap: jump")
    plan, wrong = [], []
    for n, step in enumerate(raw, 1):
        try:
            plan.append(steps.parse(_plain(step, "step %d" % n), "step %d" % n))
        except steps.StepError as e:
            wrong.append(str(e))
    if wrong:
        raise steps.StepError("; ".join(wrong))
    if not plan:
        raise steps.StepError("the list has no steps")
    return plan


def _plain(step, where):
    """step as the game gets it. YAML knows things JSON can't carry, a date for one."""
    try:
        return json.loads(json.dumps(step, allow_nan=False))
    except (TypeError, ValueError) as e:
        raise steps.StepError("%s: the game can't be sent this: %s" % (where, e)) from None


def play(handle, plan, told, who=None):
    """Plays plan in the run of handle, which holds the lease, and calls told(n, step, seconds, answer) after each step.
    Raises Stopped at the first one that fails. The game goes on either way. who names the caller in the log of calls."""
    player = Player(handle, after=_now(handle.client))
    for n, step in enumerate(plan, 1):
        player.answer = None
        if who is not None:
            handle.client.who = "%s/%d" % (who, n)
        try:
            player.run(step, "do", n)
        except (steps.StepFailed, steps.Inconclusive, steps.Died) as e:
            raise Stopped("step %d of %d (%s): %s" % (n, len(plan), step["kind"], e)) from e
        told(n, step, player.steps[-1]["s"], player.answer)


def _now(api):
    """The cursors to read on from: a list waits for what happens while it plays, not for what happened before. With a
    filter that no record passes the game answers with the newest cursor and nothing else. The newest log record is read
    as well: the same line within a second only counts up its repeat, and then it has come again."""
    seq = api.logs(sig="none", limit=1)[1]
    repeat = next((r.get("repeat") or 1 for r in api.logs(after=max(0, seq - 1), limit=1)[0] if r["seq"] == seq), 1)
    return types.SimpleNamespace(event_cursor=api.events(kinds=["none"], limit=1)[1], log_cursor=seq, log_at=(seq, repeat))


def line(n, step, seconds, answer, clean, room=None):
    """One step in one line: what it did, how long that took and what the game answered, up to room characters of it.
    Everything is cleaned before it is cut: half a name would get through."""
    arg = step["arg"]
    if step["kind"] == "call":
        did = arg["command"] + (" " + _json(arg["args"], clean) if arg.get("args") else "")
    else:
        did = clean(arg) if isinstance(arg, str) else _json(arg, clean)
    text = "%d %s %s: %.2f s" % (n, step["kind"], _cut(did, STEP_CHARS), seconds)
    if answer is not None:
        text += ", " + _cut(_json(answer, clean), room)
    return " ".join(text.splitlines())


def _json(value, clean):
    return json.dumps(redact.value(value, clean), ensure_ascii=False)


def _cut(text, room):
    return text if room is None or len(text) <= room else "%s... (%d characters)" % (text[:room], len(text))
