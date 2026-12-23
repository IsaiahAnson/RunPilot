"""The watch for incoming shots (issue 148) measures and does nothing else: the pilot has to play as it would without
it. Its wiring is plugin code that no test here can run, so these read the source. A new use of the watch fails the first
test: add it there only when no press, move, aim, goal or shot can depend on it."""

import re
import unittest
from pathlib import Path

from runpilot import catalog

REPO = Path(__file__).resolve().parents[2]
PLUGIN = REPO / "plugin" / "RunPilot"
WATCH = "Auto/IncomingShots.cs"
KINDS = {"autopilot.crossing": {"crossing", "projectile", "lead"},
         "autopilot.evadeChance": {"crossing", "lead", "retreat"},
         "autopilot.shotOutcome": {"crossing", "outcome", "health", "chance", "watched"}}

# Every place outside the watch itself that touches it, as often as it stands there.
LOOK = ("shots.Look(body, now, new IncomingShots.Stance { grounded = motor && grounded, edge = LastEdge, "
        "busy = SeekingCover || step.jump || step.dodge || buttons.Pending(Btn.Jump) || buttons.Pending(Btn.Utility) || "
        "local.jumpSpeed > 0f || (DodgeAt >= 0 && now - DodgeAt < FightMove.DodgeEveryS), danger = danger, "
        "sinceJump = JumpAt < 0 ? double.PositiveInfinity : now - JumpAt, drift = drift, retreat = retreat, });")
USES = {
    "Auto/Autopilot.cs": ["WatchSets.Shots = mover.Shots;", "mover.Shots.Tick();", "WatchSets.Shots = null;",
                          "mover.Shots.End();"],
    "Auto/FightMover.cs": ["readonly IncomingShots shots = new IncomingShots();", "internal IncomingShots Shots => shots;",
                           "shots.End();", LOOK, "shots.End();"],
    "Watch/EventHooks.cs": ["WatchSets.Shots?.Damage(r);"],
    "Watch/WatchSets.cs": ["internal static IncomingShots Shots;", "Shots = null;", "Shots?.Observe(__instance);"],
}
LOOKS = "void LookNow(CharacterBody body, float now, Stance s)"
JUMP = ("if (!step.airDash && (step.jump || (local.jumpSpeed > 0f && !LastEdge && !SeekingCover)) && grounded && "
        "!buttons.Pending(Btn.Jump)) { buttons.Tap(Btn.Jump); JumpAt = now; }")


def code(name):
    """A source file of the plugin without its comments, on one line."""
    text = (PLUGIN / name).read_text(encoding="utf-8")
    return " ".join(re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.S).split())


def inside(text, opening):
    """What stands in the braces that open right after opening, which has to be there once."""
    _, found, after = text.partition(opening + " {")
    if not found or opening + " {" in after:
        raise AssertionError("not there exactly once: " + opening)
    depth = 1
    for i, c in enumerate(after):
        depth += {"{": 1, "}": -1}.get(c, 0)
        if not depth:
            return after[:i].strip()
    raise AssertionError("no end: " + opening)


class NoReaction(unittest.TestCase):
    def test_nothing_else_touches_the_watch(self):
        for path in sorted(PLUGIN.rglob("*.cs")):
            name = path.relative_to(PLUGIN).as_posix()
            if name == WATCH or name.startswith(("obj/", "bin/")):
                continue
            rest = code(name)
            with self.subTest(name):
                for use in USES.get(name, ()):
                    self.assertIn(use, rest)
                    rest = rest.replace(use, "", 1)
                self.assertEqual(re.findall(r".{0,60}\b(?:[Ss]hots|IncomingShots|Incoming|CrossingLog|CrossingResult|"
                                            r"ShotOutcome)\b.{0,60}", rest), [])

    def test_nothing_comes_back_out_of_it(self):
        """Its methods answer nothing and take nothing they could change, so there is no result to act on."""
        text = code(WATCH)
        shown = inside(text, "internal sealed class IncomingShots")
        for struct in ("internal struct Stance", "struct Flight"):
            shown = shown.replace(inside(shown, struct), "")
        shown = shown.replace("internal struct Stance", "", 1)
        methods = re.findall(r"\b(?:public|internal|protected)\b (?:(\w+) )?(\w+)\(([^)]*)\)", shown)
        self.assertEqual({name: kind for kind, name, _ in methods},
                         {"IncomingShots": "", **dict.fromkeys(("Look", "Observe", "Damage", "Tick", "End"), "void")})
        self.assertEqual(len(re.findall(r"\b(?:public|internal|protected)\b", shown)), len(methods), "and it shows no field")
        for _, name, takes in methods:
            self.assertNotRegex(takes, r"\b(?:ref|out)\b|FightStep|Fight\w+|Navigator", name)

    def test_it_presses_and_steers_nothing(self):
        text = code(WATCH).replace("FightMover.EdgeAhead(", "")
        for name in ("VirtualInput", "Btn", "Buttons", "LookController", "FightMover", "FightStep", "Navigator", "Autopilot",
                     "AutopilotRun", "WatchSets", "inputBank", "characterMotor", "AddComponent", "Harmony"):
            self.assertNotRegex(text, r"\b%s\b" % name)
        self.assertEqual(set(re.findall(r"\bstatic (?!(?:void|bool) \w+\()\w+", text)), set(), "nothing outlives it")
        self.assertEqual(re.findall(r"\b(?:body|shot|owner|report|victim)(?:\.\w+)+ [-+*/|&]?= ", text), [],
                         "and it writes to nothing of the game")

    def test_the_mover_jumps_when_it_did_before(self):
        text = code("Auto/FightMover.cs")
        for said in re.findall(r"[^;{}]*\bstep\.(?:jump|dodge|airDash) [|&^]?= [^;]*;", text):
            self.assertRegex(said, r"= false;$", "a plan's jump or dodge is taken back here, never added")
        self.assertEqual(text.count(JUMP), 1)
        self.assertEqual(text.count("Tap(Btn.Jump)"), 1)

    def test_it_looks_where_the_experiment_asked(self):
        """After the plan is settled and right before the jump it would have changed."""
        step = inside(code("Auto/FightMover.cs"), "HurtBox flyer)")
        before, _, after = step.partition(LOOK)
        self.assertTrue(after.strip().startswith(JUMP))
        self.assertTrue(before.strip().endswith("else buttons.Release(Btn.Sprint); sprinting = step.sprint; }"))

    def test_the_pilot_does_not_hear_its_events(self):
        """The autopilot's loop reads the event stream."""
        for path in sorted(PLUGIN.rglob("*.cs")):
            name = path.relative_to(PLUGIN).as_posix()
            if name.startswith(("obj/", "bin/")):
                continue
            text = code(name)
            with self.subTest(name):
                self.assertNotRegex(text, r"autopilot\.evade(?!Chance\b)", "that name means a jump was asked for")
                if name != WATCH:
                    self.assertNotRegex(text, "|".join(map(re.escape, KINDS)))


class ItsEvents(unittest.TestCase):
    def test_what_it_tells(self):
        text = code(WATCH)
        told = {}
        for kind in re.findall(r'Events\.Emit\("([\w.]+)", w =>', text):
            told[kind] = set(re.findall(r'\bName\("(\w+)"\)', inside(text, 'Events.Emit("%s", w =>' % kind)))
        self.assertEqual(told, KINDS)
        self.assertEqual({k: set(catalog.EVENTS.get(k, ())) for k in KINDS}, KINDS)

    def test_a_chance_has_the_rules_and_is_told_once(self):
        """One jump answers a whole volley, so every crossing in time at that plan gets its chance, each with its own lead.
        Asking marks the crossing, so that comes last."""
        look = inside(code(WATCH), LOOKS)
        self.assertTrue(look.startswith("survivor = body; timely.Clear(); for ("))
        self.assertEqual(look.count("timely.Add((id, due));"), 1)
        self.assertRegex(look, r"Crossing\(id, EventHooks\.Clean\(f\.shot\.name\), due\); \} timely\.Add\(\(id, due\)\); \} "
                               r"flights\[i\] = f; \} if \(timely\.Count == 0 \|\| ")
        self.assertTrue(look.endswith(
            "if (timely.Count == 0 || !Incoming.CanJump(timely[0].lead, s.grounded, s.edge, s.busy, s.danger, s.sinceJump) || "
            "!KeepsGround(body, s.drift)) return; "
            "foreach (var (id, lead) in timely) if (crossings.Chance(id)) Chance(id, lead, s.retreat);"))

    def test_the_drift_is_the_level_part(self):
        """The mover's own drift has kept its vertical part since the experiment, which looked at the level part."""
        self.assertEqual(inside(code(WATCH), "static bool KeepsGround(CharacterBody body, Vector3 drift)"),
                         "drift.y = 0f; return drift.sqrMagnitude < 1f || !FightMover.EdgeAhead(body, drift);")

    def test_the_protocol_explains_each(self):
        text = (REPO / "docs" / "PROTOCOL.md").read_text(encoding="utf-8")
        for kind, fields in KINDS.items():
            with self.subTest(kind):
                [listed] = re.findall(r"`%s \{([^}]*)\}`" % re.escape(kind), text)
                self.assertEqual({f.strip().rstrip("?") for f in listed.split(",")}, fields)


class ItsEnd(unittest.TestCase):
    def test_the_autopilot_ends_it_however_it_stops(self):
        run = inside(code("Auto/Autopilot.cs"), "static IEnumerator Run(AutopilotOptions options)")
        self.assertIn("try { WatchSets.Shots = mover.Shots; Events.Emit(\"autopilot.begin\"", run)
        self.assertTrue(inside(run, "finally").startswith("WatchSets.Shots = null; mover.Shots.End(); "),
                        "first of all, and also when another job has the input")
        self.assertIn("while (true) { mover.Shots.Tick(); ", run)

    def test_the_paths_that_let_the_mover_go(self):
        run = code("Auto/Autopilot.cs")
        self.assertIn("mover.Release();", inside(run, 'if (e.Kind == "stage.start")'))
        self.assertIn("if (body == null) { nav.Release(); mover.Release(); }", run)
        mover = code("Auto/FightMover.cs")
        self.assertTrue(inside(mover, "if (body != bound)").startswith("shots.End();"), "another survivor")
        self.assertNotIn("shots.", inside(mover, "public void Stop()"), "a moment without a target forgets no shot")
        self.assertTrue(inside(mover, "public void Release()").startswith("Stop(); shots.End();"))
        self.assertIn("Shots = null;", inside(code("Watch/WatchSets.cs"), "public static void Clear()"))

    def test_the_end_leaves_nothing_of_the_game_behind(self):
        """The game's objects go first: closing the windows writes events, and that can fail."""
        text = code(WATCH)
        self.assertEqual(inside(text, "void EndNow()"), "flights.Clear(); survivor = null; crossings.Clear(Time.time);")
        self.assertEqual(text.count("flights.Clear()"), 1, "and nothing else forgets them all")
        self.assertEqual(text.count("survivor = null;"), 1)


class WhatItFollows(unittest.TestCase):
    """The same shots have to be seen to miss as are seen to hit, or the numbers call the pilot worse than it is."""

    def test_out_of_sight_is_not_gone(self):
        look = inside(code(WATCH), LOOKS)
        self.assertEqual(re.findall(r"if \(!Live\(f, body, now\)\) \{ (.*?) \}", look), ["flights.RemoveAt(i); continue;"])
        self.assertEqual(look.count("flights.Remove"), 1, "only what is gone, too old or too far loses its place")
        self.assertIn("var prior = f.offset; var from = f.position; if (!See(ref f, body, now)) continue; "
                      "crossings.Visible(f.crossing, now, prior, f.offset, elapsed);", look)
        see = inside(code(WATCH), "static bool See(ref Flight f, CharacterBody body, float now)")
        self.assertEqual(see, "Vector3 centre = body.corePosition, position = f.shot.transform.position; "
                              "if (Blocked(centre, position)) return false; var d = position - centre; "
                              "f.position = position; f.offset = new V3(d.x, d.y, d.z); f.at = now; return true;")

    def test_an_enemy_shot_by_its_own_team(self):
        """The shooter can be dead by the time its shot arrives."""
        text = code(WATCH)
        self.assertEqual(inside(text, "static bool Live(Flight f, CharacterBody body, float now)"),
                         "if (!f.shot || !f.shot.gameObject.activeInHierarchy || !body.teamComponent || now - f.start > FollowS) "
                         "return false; var team = f.shot.teamFilter; "
                         "return team && TeamMask.GetEnemyTeams(body.teamComponent.teamIndex).HasTeam(team.teamIndex) && "
                         "(f.shot.transform.position - body.corePosition).sqrMagnitude <= FollowM * FollowM;")
        self.assertNotRegex(text, r"\bowner\b")

    def test_one_pass_keeps_its_number(self):
        look = inside(code(WATCH), LOOKS)
        self.assertIn("if (elapsed <= Incoming.FreshS && Incoming.Leaves(f.offset, travel)) f.left = true;", look)
        self.assertIn("int id = crossings.Predict(f.shot.gameObject, body, now, due, f.crossing, f.left); "
                      "if (id != f.crossing) { f.crossing = id; f.left = false; Crossing(", look)
        self.assertEqual(look.count("f.left"), 3, "set where it leaves, asked with the prediction, taken back with a new number")

    def test_every_projectile_and_every_hit_reach_it(self):
        """Before the lists of events.watch and the size of a hit have their say."""
        self.assertTrue(inside(code("Watch/WatchSets.cs"), "static void ProjectilePostfix(ProjectileController __instance)").startswith(
            "Shots?.Observe(__instance); if (!anyProjectile) return;"))
        self.assertIn("if (r.victimBody != player) return; WatchSets.Shots?.Damage(r); taken += amount;", code("Watch/EventHooks.cs"))

    def test_it_counts_the_health_a_hit_took(self):
        """damageDealt is the whole hit, whether or not it took any health."""
        self.assertEqual(inside(code(WATCH), "void DamageNow(DamageReport report)"),
                         "if (report.damageInfo != null) crossings.Damage(report.damageInfo.inflictor, report.victimBody, "
                         "Time.time, report.effectiveDamageToHealth);")

    def test_one_clock(self):
        """Looks, hits and windows are compared with each other, and a pause or slow motion must not come between them."""
        text = code(WATCH)
        self.assertEqual(set(re.findall(r"\bTime\.\w+", text)), {"Time.time"})
        self.assertEqual(inside(text, "void TickNow()"), "crossings.Tick(Time.time);")
        self.assertTrue(inside(code("Auto/FightMover.cs"), "HurtBox flyer)").startswith("float now = Time.time;"))


class ItsFailures(unittest.TestCase):
    def test_none_reaches_the_mover_or_the_game(self):
        """The work stands in a method of its own that isn't inlined: a member the game renamed fails where it is called."""
        text = code(WATCH)
        for name in ("Look", "Observe", "Damage", "Tick", "End"):
            with self.subTest(name):
                [opening] = re.findall(r"public void %s\([^)]*\)" % name, text)
                self.assertRegex(inside(text, opening), r"^try \{ %sNow\([^)]*\); \} catch \(Exception e\) \{ EventHooks\.Warn\(Source, e\); \}$" % name)
                self.assertRegex(text, r"\[MethodImpl\(MethodImplOptions\.NoInlining\)\] void %sNow\(" % name)

    def test_a_crowd_has_a_limit(self):
        """What died in a pause, when nothing looks, gives its place to a new shot."""
        text = code(WATCH)
        [most] = re.findall(r"const int Most = (\d+);", text)
        self.assertTrue(inside(text, "void ObserveNow(ProjectileController shot)").endswith(
            "if (!survivor) return; "
            "var f = new Flight { shot = shot, start = Time.time, at = float.NegativeInfinity }; "
            "if (!Live(f, survivor, f.start)) return; "
            "if (flights.Count >= Most) flights.RemoveAll(old => !Live(old, survivor, Time.time)); "
            "if (flights.Count >= Most) return; "
            "See(ref f, survivor, f.start); flights.Add(f);"))
        self.assertEqual(text.count("flights.Add("), 1)
        self.assertIn("At most %s are followed" % most, (REPO / "docs" / "PROTOCOL.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
