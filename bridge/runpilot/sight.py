"""What the bridge does with the numbers the game keeps about a fight: who hit whom with what (the damage windows)."""

from . import client, steps

END_MARK = "variant-end"       # closes a variant's last window; it isn't one of the scenario's own marks


def finish(runner, failed=False):
    """Reads what is new at the end of a variant. The game sends a window's numbers once an edge closes it, so a mark
    closes the last one first. A game that can't take the mark costs only that window: a check that needs it says so.
    After a failed step a stalled game isn't waited for again."""
    try:
        if not (failed and runner.api.health().get("stalled")):
            runner.call("harness.mark", {"name": END_MARK})
    except (steps.StepFailed, client.RunPilotError):
        pass
    runner.pull()
