"""Boss fights taken from recorded rounds, so that a trial can start right there.

Most of a stage's time goes by before its teleporter starts, and most losses come after. A fight keeps what the round
had when the charge began: level, items, equipment, clock and the way to that stage. The seed brings the same map and
boss. What the pilot left on the map then, enemies above all, isn't kept, so whole rounds stay the final test.
"""
from collections import Counter
from dataclasses import dataclass
import math
import re

from .scenario import ScenarioError

PRESS_S = 3.0           # from the button to the charge; 2.9 to 3.0 s in 411 recorded rounds
CLOCK_S = 15            # a charge further from the recorded clock than this wasn't set up as planned
GAME_GIVES = {"DrizzlePlayerHelper", "CaptainDefenseMatrix"}        # on Easy and to every Captain: they aren't loot
RENEWED = re.compile(r"\w*(Consumed|Cooldown|RageMode)|CloverVoid")        # the game may change these between stages
NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,95}")
SOURCE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}")


def need(ok, why):
    if not ok:
        raise ScenarioError(why)


def in_game(value):
    return isinstance(value, str) and NAME.fullmatch(value) is not None


def clock(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 86400


@dataclass(frozen=True)
class Fight:
    """The start of one boss fight. Which stage's it is stands in the case."""
    at: float                       # the run's clock when the charge began
    level: int
    items: tuple                    # (name, count), in the order they were found
    source: str                     # the result the fight was read from
    equipment: str | None = None
    scenes: tuple = ()              # the stages after the first, up to this one
    arrived: float = 0              # the run's clock when this stage began

    def __post_init__(self):
        need(all(isinstance(x, (list, tuple)) for x in (self.items, self.scenes)), "a fight lists its items and scenes")
        need(all(isinstance(x, (list, tuple)) and len(x) == 2 for x in self.items), "an item is a name and a count")
        # A plan file holds lists. The case has to be hashable to be paired.
        object.__setattr__(self, "items", tuple(tuple(x) for x in self.items))
        object.__setattr__(self, "scenes", tuple(self.scenes))
        need(all(in_game(item) and type(n) is int and 1 <= n <= 10000 for item, n in self.items)
             and len({item for item, _ in self.items}) == len(self.items), "each item needs a name and a count, once")
        need(all(in_game(s) for s in self.scenes) and (self.equipment is None or in_game(self.equipment)),
             "use in-game scene and equipment names")
        need(type(self.level) is int and 1 <= self.level <= 10000, "a fight's level must be 1 or more")
        need(clock(self.at) and clock(self.arrived) and self.at - PRESS_S >= self.arrived,
             "a fight's clock must lie after the start of its stage")
        need(isinstance(self.source, str) and SOURCE.fullmatch(self.source), "a fight names the result it came from")

    def setup(self):
        """The steps from the start of the run to the teleporter. Each has an id, under which its answer is kept."""
        way = [call("stage-%d" % n, "stage.set", scene=s) for n, s in enumerate(self.scenes, 2)]
        if way:         # the difficulty follows the clock, and a stage's first enemies follow the difficulty
            way.insert(-1, call("arrival", "stopwatch.set", seconds=self.arrived))
        kit = [call("level", "level.set", level=self.level)]
        kit += [call("item-%d" % n, "items.give", item=item, count=count) for n, (item, count) in enumerate(self.items, 1)]
        if self.equipment:
            kit.append(call("equipment", "equipment.give", equipment=self.equipment))
        return way + kit + [call("place", "player.teleport", target="teleporter"),
                            call("clock", "stopwatch.set", seconds=round(self.at - PRESS_S, 2))]

    def given(self, answers):
        """Whether the game answered that the player has this fight's level, items and equipment."""
        def said(ident):
            return answers[ident] if isinstance(answers.get(ident), dict) else {}

        return (said("level").get("level") == self.level
                and all(said("item-%d" % n).get("item") == item and said("item-%d" % n).get("permanent") == count
                        for n, (item, count) in enumerate(self.items, 1))
                and (self.equipment is None or said("equipment").get("equipment") == self.equipment))


def call(ident, command, **args):
    return {"id": ident, "call": {"command": command, "args": args}}


def charging(event):
    return event["kind"] == "teleporter.state" and event["data"].get("state") == "charging"


def read(events, source):
    """(stage, fight) for every teleporter that a recorded whole round started, as long as it says what the player had."""
    found, scenes = {}, []
    arrived, level, equipment, items, unsure = 0, 1, None, Counter(), False
    for e in events:
        kind, data = e["kind"], e.get("data") or {}
        if kind == "stage.start":
            scenes.append(data["scene"])
            arrived = e["gt"]
            # A change that the game makes while the player has no body is only told with the next one.
            unsure = any(n > 0 and RENEWED.fullmatch(item) for item, n in items.items())
        elif kind == "player.levelup":
            level = data["level"]
        elif kind == "inventory.changed":
            unsure = False
            for change in data["changes"]:
                items[change["item"]] += change["delta"]
        elif kind == "item.pickup" and data.get("player") is True:
            if data["item"] is None:        # an older plugin left names out. It could have been equipment
                break
            if data["item"].startswith("EquipmentIndex."):
                equipment = data["item"].partition(".")[2]
        elif charging(e) and len(scenes) not in found:
            kept = tuple((item, n) for item, n in items.items() if n > 0 and item not in GAME_GIVES)
            found[len(scenes)] = not unsure and Fight(
                round(e["gt"], 2), level, kept, source, equipment, tuple(scenes[1:]), round(arrived, 2))
    return [(stage, fight) for stage, fight in found.items() if fight]


def confirmed(case, variant, events, starts):
    """Whether a trial began as its recorded fight did. One that can't show it is neither a win nor a loss."""
    fight, stage = Fight(**case["fight"]), case["stages"]
    if [events[i]["data"].get("scene") for i in starts[:stage]] != [case["scene"], *fight.scenes]:
        return False
    answers = variant.get("results")
    if not isinstance(answers, dict) or not fight.given(answers):
        return False
    begun = False
    for e in events[starts[stage-1]:[*starts, None][stage]]:
        begun = begun or e["kind"] == "autopilot.begin"
        if e["kind"] == "character.death" and e["data"].get("player") is True:
            return False
        if e["kind"] == "inventory.changed" and any(change["delta"] < 0 for change in e["data"]["changes"]):
            return False            # used up since the set-up's answers
        if charging(e):
            return begun and clock(e.get("gt")) and abs(e["gt"] - fight.at) <= CLOCK_S
    return False
