using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using EntityStates;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>wait_for's conditions in the live game (PROTOCOL 4.1). UntilSpec says what was asked and UntilRun when
    /// it is met; this says, for each living body, what is still missing. An act step and the state.wait command both
    /// run Until. Main thread.</summary>
    internal static class Conditions
    {
        /// <summary>A body at rest on the ground reads 0; the slowest walk is several times this.</summary>
        const float StillMps = 0.5f;

        const int SteadyRow = 30;
        const double SteadyFrameS = 0.1;

        /// <summary>One condition with its names resolved.</summary>
        sealed class Check
        {
            public UntilSpec.Term Term;
            public BuffIndex Buff;
            public Func<Vector3?> Point;
            public Sampler.Target Others;
            public readonly Dictionary<CharacterBody, MeasuredSpeed> Riders = new Dictionary<CharacterBody, MeasuredSpeed>();
        }

        /// <summary>The drop pod a body sits in, or null.</summary>
        public static SurvivorPodController Pod(CharacterBody body)
        {
            return body && body.currentVehicle ? body.currentVehicle.GetComponent<SurvivorPodController>() : null;
        }

        /// <summary>Why the game reads no input for a body yet, or null. A drop pod takes one press, interact, once it has
        /// landed. Any other vehicle says nothing here: a seat can idle its rider's machine, and a rider isn't spawning.</summary>
        public static string Spawning(CharacterBody body)
        {
            var pod = Pod(body);
            if (pod) return pod.exitAllowed ? null : "in a pod that can't be left yet";
            var machine = EntityStateMachine.FindByCustomName(body.gameObject, "Body");
            if (machine == null) return null;
            var now = machine.state;
            return SpawnIn.Playing(now == null || now is Uninitialized ? null : now.GetType(), machine.initialStateType.stateType,
                body.preferredInitialStateType.stateType, machine.mainStateType.stateType) ? "still spawning in" : null;
        }

        /// <summary>Waits until the player's body has spawned in and the game draws steady frames: after a stage load
        /// neither is true for a moment, and both settle in the same 1.5 s. Writes ready, and why not when the limit
        /// passed first, into result.</summary>
        public static IEnumerator PlayerReady(JsonObject result, double limitS)
        {
            var steady = new SteadyFrames(SteadyRow, SteadyFrameS);
            long deadline = Clock.Ms + (long)(limitS * 1000);
            string why;
            while (true)
            {
                bool fast = steady.Frame(Time.unscaledDeltaTime);
                var body = GameReads.PlayerBody();
                why = !Readiness.Alive(body) ? "no player body" : Spawning(body) ?? (fast ? null : "the frames are still slow");
                if (why == null || Clock.Ms > deadline) break;
                yield return null;
            }
            result["ready"] = why == null ? JsonBool.True : JsonBool.False;
            if (why != null) result["notReady"] = new JsonString(why);
        }

        /// <summary>state.wait.</summary>
        public static IEnumerator Command(UntilSpec spec)
        {
            var result = new JsonObject();
            var until = Until(spec, result, text => new ApiException(ErrorKind.Timeout, text));
            while (until.MoveNext()) yield return until.Current;
            yield return result;
        }

        /// <summary>Waits for spec and writes {who, met, living, waitedS, frame, t} into result. A condition that is
        /// already true costs no frame. timedOut makes the error from its text, which names what was still missing; an
        /// optional wait writes met: false and that text instead.</summary>
        public static IEnumerator Until(UntilSpec spec, JsonObject result, Func<string, ApiException> timedOut)
        {
            var target = Sampler.Resolve(spec.Who, "who");
            var checks = spec.Terms.Where(t => !t.OfGroup).Select(Prepare).ToArray();
            var run = new UntilRun(spec);
            var missing = new List<string>();
            string unmet = null;
            long from = Clock.Ms, deadline = from + (long)(spec.TimeoutS * 1000);
            while (true)
            {
                missing.Clear();
                foreach (var body in target.Bodies())
                    if (body != null && body.healthComponent != null && body.healthComponent.alive)
                        missing.Add(checks.Select(c => WhyNot(body, c)).FirstOrDefault(w => w != null));
                if (run.Step(Time.time, missing)) break;
                if (Clock.Ms > deadline)
                {
                    string text = "waited " + Num(spec.TimeoutS) + " s for " + spec + ": " + run.Last;
                    if (!spec.Optional) throw timedOut(text);
                    unmet = text;
                    break;
                }
                yield return null;
            }
            result["who"] = new JsonString(spec.Who);
            result["met"] = unmet == null ? JsonBool.True : JsonBool.False;
            if (unmet != null) result["notMet"] = new JsonString(unmet);
            result["living"] = new JsonNumber(missing.Count);
            result["waitedS"] = new JsonNumber(Math.Round((Clock.Ms - from) / 1000.0, 3));
            result["frame"] = new JsonNumber(Events.Frame);
            result["t"] = new JsonNumber(Math.Round(Events.T, 3));
        }

        static Check Prepare(UntilSpec.Term term)
        {
            var check = new Check { Term = term };
            if (term.Kind == "buff") check.Buff = Sampler.Buff("buff", term.Name);
            else if (term.Kind == "near" && term.Name != null && !LookSpec.IsPlace(term.Name)) check.Others = Sampler.Resolve(term.Name, "near");
            return check;
        }

        /// <summary>Where the target of near is now, or null and why. A name that who takes means the nearest living one of them.
        /// A place that isn't there yet, or is gone, is looked up again each frame, and the nearest enemy can be another one
        /// every time.</summary>
        static Vector3? Place(CharacterBody body, Check c, out string why)
        {
            why = null;
            if (c.Others != null)
            {
                var other = c.Others.Bodies().Where(b => b != null && b != body && b.healthComponent != null && b.healthComponent.alive)
                    .OrderBy(b => (b.corePosition - body.corePosition).sqrMagnitude).FirstOrDefault();
                if (other == null) why = "no " + c.Term.Name + " is alive";
                return other == null ? (Vector3?)null : other.corePosition;
            }
            var at = c.Point == null || c.Term.Name == "enemy" ? null : c.Point();
            if (at != null) return at;
            try
            {
                c.Point = new LookSpec { Target = c.Term.Name, Point = c.Term.Point }.Resolve().Point;
                at = c.Point();
                if (at == null) why = "its target is gone";
            }
            catch (ApiException e) when (e.Kind == ErrorKind.PreconditionFailed) { why = e.Message; }
            return at;
        }

        /// <summary>How fast a body moves, or null while a rider's speed isn't measured yet.</summary>
        static double? Speed(CharacterBody body, Check c)
        {
            if (body.currentVehicle == null) return Sampler.Velocity(body).magnitude;
            if (!c.Riders.TryGetValue(body, out var ride)) c.Riders[body] = ride = new MeasuredSpeed();
            var at = body.transform.position;
            return ride.At(Time.time, at.x, at.y, at.z);
        }

        /// <summary>What keeps one condition from being true of a living body, or null.</summary>
        static string WhyNot(CharacterBody body, Check c)
        {
            var t = c.Term;
            switch (t.Kind)
            {
                case "ready":
                {
                    string spawning = Spawning(body);
                    return t.Want ? spawning : spawning == null ? "spawned in" : null;
                }
                case "riding": return Flag(t, body.currentVehicle != null, "in a vehicle", "in no vehicle");
                case "grounded": return Flag(t, body.characterMotor != null && body.characterMotor.isGrounded, "on the ground", "in the air");
                case "still":
                {
                    double? speed = Speed(body, c);
                    if (speed == null) return "in a vehicle whose speed isn't measured yet";
                    return Flag(t, speed < StillMps, "at rest", "moving at " + Num(speed.Value) + " m/s");
                }
                case "vulnerable":
                {
                    string shield = Shield(body);
                    return t.Want ? shield : shield == null ? "can take damage" : null;
                }
                case "can_cast": return CantCast(body, t.Name);
                case "buff":
                    bool has = body.GetBuffCount(c.Buff) > 0;
                    return has == t.Want ? null : (has ? "has " : "has no ") + t.Name;
                case "hp_below":
                case "hp_above":
                {
                    double share = Snapshot.Frac(body.healthComponent);
                    return (t.Kind == "hp_below" ? share <= t.Number : share >= t.Number) ? null : "health at " + Num(share);
                }
                case "near":
                {
                    var at = Place(body, c, out string why);
                    if (at == null) return why;
                    float m = Vector3.Distance(body.corePosition, at.Value);
                    return m <= t.Number ? null : Num(m) + " m away";
                }
                default: throw new ApiException(ErrorKind.Internal, "no check for the condition " + t.Kind);
            }
        }

        static string Flag(UntilSpec.Term t, bool now, string yes, string no)
        {
            return now == t.Want ? null : now ? yes : no;
        }

        /// <summary>What makes hits do nothing, or null.</summary>
        static string Shield(CharacterBody body)
        {
            if (body.healthComponent.godMode) return "god mode is on";
            if (body.HasBuff(RoR2Content.Buffs.HiddenInvincibility)) return "can't be hurt yet after a spawn";
            if (body.HasBuff(RoR2Content.Buffs.Immune)) return "immune";
            if (body.HasBuff(DLC2Content.Buffs.SojournVehicle)) return "in Sojourn, which takes no hits";
            return body.CheckInvincible() ? "invincible for now" : null;
        }

        /// <summary>Why a press of the slot's button wouldn't start its skill now, or null. The skill's own rule
        /// decides, so one that needs a target in sight (Huntress) isn't castable without it.</summary>
        static string CantCast(CharacterBody body, string slot)
        {
            var skill = SetupCommands.Slot(body, slot);
            if (!Readiness.Alive(skill)) throw new ApiException(ErrorKind.PreconditionFailed, "the body has no " + slot + " skill");
            string spawning = Spawning(body);
            if (spawning != null) return spawning;
            if (skill.CanExecute()) return ReadsSkillButtons(body) ? null : slot + " can't start now: no state of the body reads its button";
            return skill.stock < 1 ? slot + " ready in " + Num(skill.cooldownRemaining) + " s" : slot + " can't start now";
        }

        /// <summary>The game starts a skill from its button only in some states of a body. In a roll, a seat or a stun a press
        /// goes nowhere, although the skill itself could start.</summary>
        static bool ReadsSkillButtons(CharacterBody body)
        {
            foreach (var machine in body.GetComponents<EntityStateMachine>())
            {
                if (machine.state is GenericSkillInputs) return true;
                if (machine.customName == "Body" && (machine.IsInMainState() || machine.state is GenericCharacterMain)) return true;
            }
            return false;
        }

        static string Num(double v) { return v.ToString("0.##", CultureInfo.InvariantCulture); }
    }
}
