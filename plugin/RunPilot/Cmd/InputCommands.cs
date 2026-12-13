using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>A look request as sent (look.at, input.set's look, an act look step), checked off the main thread and
    /// resolved to a LookTarget on it.</summary>
    internal sealed class LookSpec
    {
        public string Target;
        public double[] Point;
        public double? Yaw, Pitch;
        public bool Track;

        static readonly string[] Kinds = { "enemy", "pickup", "interactable", "teleporter" };
        const string Center = ".center";

        /// <summary>True for a name that only means something here: one thing on the stage, or the middle of a group.</summary>
        public static bool IsPlace(string name) { return Array.IndexOf(Kinds, name) >= 0 || name.EndsWith(Center, StringComparison.Ordinal); }

        /// <summary>Reads target, point, yaw, pitch and track from a reader over the look object; exactly one of
        /// target, point, or yaw and pitch.</summary>
        public static LookSpec Read(ArgReader args)
        {
            var spec = new LookSpec
            {
                Target = args.Str("target"),
                Point = args.Vec3("point"),
                Yaw = args.Raw("yaw") != null ? args.Num("yaw", min: -360, max: 360) : (double?)null,
                Pitch = args.Raw("pitch") != null ? args.Num("pitch", min: -90, max: 90) : (double?)null,
                Track = args.Bool("track"),
            };
            int sources = (spec.Target != null ? 1 : 0) + (spec.Point != null ? 1 : 0) + (spec.Yaw.HasValue || spec.Pitch.HasValue ? 1 : 0);
            if (sources != 1) throw ArgReader.Invalid("target", "one of target, point, or yaw and pitch");
            if (spec.Target != null && spec.Target.Length == 0) throw ArgReader.Invalid("target", "a non-empty name");
            return spec;
        }

        /// <summary>Main thread: finds the thing to look at. An entity is followed while it lives.</summary>
        public LookTarget Resolve()
        {
            if (Point != null)
            {
                var p = new Vector3((float)Point[0], (float)Point[1], (float)Point[2]);
                return new LookTarget { Label = "point", Point = () => p };
            }
            if (Target == null) return new LookTarget { Label = "angles", Yaw = Yaw, Pitch = Pitch };

            var player = GameReads.PlayerBody();
            Vector3 from = player != null ? player.corePosition : Vector3.zero;
            if (Target.EndsWith(Center, StringComparison.Ordinal))
            {
                string group = Target.Substring(0, Target.Length - Center.Length);
                if (!SpawnGroups.Has(group)) throw NameMatch.Unknown("target", Target, Names());
                if (SpawnGroups.Center(group) == null) throw Gone("group " + group + " has no living body");
                return new LookTarget { Label = Target, Point = () => SpawnGroups.Center(group) };
            }
            switch (Target)
            {
                case "teleporter":
                {
                    var tp = TeleporterInteraction.instance;
                    if (!Readiness.Alive(tp)) throw Gone("this stage has no teleporter");
                    return new LookTarget { Label = Target, Point = () => tp ? tp.transform.position : (Vector3?)null };
                }
                case "pickup":
                {
                    var g = InstanceTracker.GetInstancesList<GenericPickupController>().Where(x => x != null)
                        .OrderBy(x => (x.transform.position - from).sqrMagnitude).FirstOrDefault();
                    if (g == null) throw Gone("no pickup is on the stage");
                    return new LookTarget { Label = Target, Point = () => g ? g.transform.position : (Vector3?)null };
                }
                case "interactable":
                {
                    var p = InstanceTracker.GetInstancesList<PurchaseInteraction>().Where(x => x != null && x.available)
                        .OrderBy(x => (x.transform.position - from).sqrMagnitude).FirstOrDefault();
                    if (p == null) throw Gone("no interactable is available on the stage");
                    return new LookTarget { Label = Snapshot.Clean(p.name), Point = () => p ? p.transform.position : (Vector3?)null };
                }
            }
            bool enemy = Target == "enemy";
            var bodies = CharacterBody.readOnlyInstancesList.Where(b => b != null && b != player && b.healthComponent != null && b.healthComponent.alive);
            bodies = enemy
                ? bodies.Where(b => player == null || TeamManager.IsTeamEnemy(player.teamComponent.teamIndex, b.teamComponent.teamIndex))
                : bodies.Where(b => string.Equals(Snapshot.Clean(b.name), Target, StringComparison.OrdinalIgnoreCase));
            var body = bodies.OrderBy(b => (b.corePosition - from).sqrMagnitude).FirstOrDefault();
            if (body == null)
            {
                if (enemy) throw Gone("no enemy is alive");
                throw NameMatch.Unknown("target", Target, Names());
            }
            return new LookTarget
            {
                Label = Snapshot.Clean(body.name),
                Point = () => body && body.healthComponent && body.healthComponent.alive ? body.corePosition : (Vector3?)null,
            };
        }

        static IEnumerable<string> Names()
        {
            return Kinds.Concat(SpawnGroups.Names.Select(n => n + Center))
                .Concat(CharacterBody.readOnlyInstancesList.Where(b => b != null).Select(b => Snapshot.Clean(b.name)).Distinct());
        }

        static ApiException Gone(string why)
        {
            return new ApiException(ErrorKind.PreconditionFailed, why, true);
        }
    }

    /// <summary>input.set, input.release, look.at and act (PROTOCOL section 4, design 9.7).</summary>
    internal static class InputCommands
    {
        const double SettleS = 1.5;

        static ArgSpec A(string name, string type, bool required = false)
        {
            return new ArgSpec { Name = name, Type = type, Required = required };
        }

        public static void Register()
        {
            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "input.set",
                Summary = "sets Claude's virtual input: move, held and tapped buttons and a look target; it is let go ttlMs after the last input command (default 3000)",
                Mutates = true,
                Needs = Needs.Body,
                Args = new[] { A("move", "object"), A("hold", "string[]"), A("release", "string[]"), A("tap", "string[]"), A("look", "object"), A("ttlMs", "integer") },
            }, args =>
            {
                var move = args.Obj("move");
                double mx = 0, my = 0;
                double[] world = null;
                if (move != null)
                {
                    var m = new ArgReader(move, "input.set move");
                    world = m.Vec3("world");
                    bool axes = m.Raw("x") != null || m.Raw("y") != null;
                    mx = m.Num("x", min: -1, max: 1);
                    my = m.Num("y", min: -1, max: 1);
                    m.Done();
                    if (world != null && axes) throw ArgReader.Invalid("move", "{x, y} or {world: [x, y, z]}, not both");
                }
                var hold = Buttons(args.List("hold"));
                var release = Buttons(args.List("release"));
                var tap = Buttons(args.List("tap"));
                var lookObj = args.Obj("look");
                LookSpec look = null;
                if (lookObj != null)
                {
                    var l = new ArgReader(lookObj, "input.set look");
                    look = LookSpec.Read(l);
                    l.Done();
                }
                int ttl = (int)args.Int("ttlMs", def: Deadman.DefaultTtlMs, min: 100, max: 60000);
                args.Done();
                return Set(move != null, mx, my, world, hold, release, tap, look, ttl);
            });

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "input.release",
                Summary = "lets go of all virtual input and gives input back to the person: all buttons up, no move, no look target, owner Human",
                Mutates = true,
                Needs = Needs.None,
                Args = new ArgSpec[0],
            }, args =>
            {
                args.Done();
                return Release();
            });

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "look.at",
                Summary = "turns the camera to a target, a point or a yaw and pitch and returns where it ended up; track keeps following the target",
                Mutates = true,
                Needs = Needs.Body,
                Args = new[] { A("target", "string"), A("point", "number[3]"), A("yaw", "number"), A("pitch", "number"), A("track", "boolean") },
            }, args =>
            {
                var look = LookSpec.Read(args);
                args.Done();
                return LookAt(look);
            });

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "act",
                Summary = "runs direct-control steps in order (hold, tap, release, move, look, choose, wait, wait_for, key_item_cycle) and lets go of everything when it ends",
                Mutates = true,
                Needs = Needs.Body,
                Args = new[] { A("steps", "object[]", true) },
            }, args =>
            {
                var steps = ActSteps.Parse(args.Arr("steps", required: true));
                args.Done();
                return ActRunner.Start(steps);
            }, drivesInput: true);
        }

        static Btn[] Buttons(string[] names)
        {
            return names == null ? new Btn[0] : names.Select(Btns.Parse).ToArray();
        }

        static IEnumerator Set(bool hasMove, double mx, double my, double[] world, Btn[] hold, Btn[] release, Btn[] tap, LookSpec look, int ttlMs)
        {
            if (look != null && Time.timeScale == 0f) throw Paused();
            LookTarget target = look?.Resolve();
            VirtualInput.Take(ttlMs);
            foreach (var b in release) VirtualInput.Buttons.Release(b);
            foreach (var b in hold) VirtualInput.Buttons.Hold(b);
            foreach (var b in tap) VirtualInput.Buttons.Tap(b);
            if (hasMove)
            {
                if (world != null) VirtualInput.SetMoveWorld(new V3(world[0], world[1], world[2]));
                else VirtualInput.SetMove(mx, my);
            }
            if (target != null) LookController.Aim(target);
            var w = new JsonWriter();
            w.BeginObject();
            VirtualInput.Write(w);
            w.EndObject();
            yield return Json.Parse(w.ToString());
        }

        static IEnumerator Release()
        {
            VirtualInput.ReleaseAll();
            VirtualInput.Owner = InputOwner.Human;
            yield return new JsonObject();
        }

        static IEnumerator LookAt(LookSpec look)
        {
            var result = new JsonObject();
            var settle = Settle(look, result, null);
            while (settle.MoveNext()) yield return settle.Current;
            yield return result;
        }

        /// <summary>Aims, waits until the camera's ray is on the target or gets no closer (LookSettle; 1.5 s at
        /// most), and writes yaw, pitch, errorDeg, settled and target into result. Without track the look ends there
        /// and the camera stays. prefix names an act step in errors.</summary>
        internal static IEnumerator Settle(LookSpec look, JsonObject result, string prefix)
        {
            if (Time.timeScale == 0f) throw Paused(prefix);
            var target = look.Resolve();
            VirtualInput.Take();
            LookController.Aim(target);
            var settle = new LookSettle();
            long deadline = Clock.Ms + (long)(SettleS * 1000);
            while (true)
            {
                yield return null;
                if (LookController.Lost != null) throw new ApiException(ErrorKind.PreconditionFailed, (prefix ?? "") + LookController.Lost, true);
                if (Time.timeScale == 0f) throw Paused(prefix);
                if (settle.Frame(LookController.Frames, LookController.ErrorDeg, LookController.StepDeg, LookController.Blending)) break;
                if (Clock.Ms > deadline) break;
            }
            if (LookController.Frames == 0)
            {
                LookController.Stop();
                throw new ApiException(ErrorKind.PreconditionFailed, (prefix ?? "") + "the camera didn't turn: no camera under the player's control ran in 1.5 s", true);
            }
            if (!look.Track) LookController.Stop();
            result["target"] = new JsonString(target.Label);
            result["yaw"] = new JsonNumber(Math.Round(LookController.Yaw, 2));
            result["pitch"] = new JsonNumber(Math.Round(LookController.Pitch, 2));
            result["errorDeg"] = new JsonNumber(Math.Round(LookController.ErrorDeg, 2));
            result["settled"] = settle.OnTarget ? JsonBool.True : JsonBool.False;
            result["tracking"] = look.Track ? JsonBool.True : JsonBool.False;
        }

        static ApiException Paused(string prefix = null)
        {
            return new ApiException(ErrorKind.PreconditionFailed, (prefix ?? "") + "time is paused", true);
        }
    }
}
