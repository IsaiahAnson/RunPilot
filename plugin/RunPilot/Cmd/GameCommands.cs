using System;
using System.Collections;
using System.Collections.Generic;
using RunPilot.Core;
using UnityEngine;
using GameConsole = RoR2.Console;

namespace RunPilot
{
    /// <summary>game.status and console.run (PROTOCOL section 4).</summary>
    internal static class GameCommands
    {
        /// <summary>Takes a picture once the game's fade to black is gone, and writes it. It waits here and not in the
        /// capturer's queue, so a look at the live game never waits behind it. A fade that came back while the
        /// picture was being made is waited for again, within the same limit.</summary>
        static IEnumerator CaptureSave(CaptureArgs a, string path)
        {
            var fade = new FadeWait(Clock.Ms);
            byte[] jpg = null;
            CaptureInfo info = null;
            do
            {
                while (!fade.Over(Capturer.Fade(), Clock.Ms)) yield return null;
                double waitedS = fade.WaitedS;
                Exception error = null;
                int done = 0;
                Capturer.Request(a.Size, a.Quality, a.Hud, (j, i, e) =>
                {
                    jpg = j; info = i; error = e;
                    System.Threading.Volatile.Write(ref done, 1);
                });
                while (System.Threading.Volatile.Read(ref done) == 0) yield return null;
                if (error is ApiException api) throw api;
                if (error != null) throw new ApiException(ErrorKind.Internal, "the capture failed: " + error.GetType().Name + ": " + error.Message);
                info.WaitedS = waitedS;
            }
            while (!fade.Over(info.Fade, Clock.Ms));
            System.IO.Directory.CreateDirectory(System.IO.Path.GetDirectoryName(path));
            System.IO.File.WriteAllBytes(path, jpg);
            yield return info.Result(path, jpg.Length);
        }

        const int MaxLines = 200, MaxLineChars = 2000, MaxCommandChars = 4096;

        public static void Register()
        {
            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "capture.save",
                Summary = "saves a picture of the game's frame as runs\\<id>\\frames\\<HHMMSS>-<name>.jpg, after waiting up to 4 s for the game's fade to black to go; size s, m (default) or l; the HUD is off unless hud is true",
                Mutates = false,
                Needs = Needs.None,
                Args = new[]
                {
                    new ArgSpec { Name = "name", Type = "string", Required = true },
                    new ArgSpec { Name = "size", Type = "string", Required = false },
                    new ArgSpec { Name = "hud", Type = "boolean", Required = false },
                },
            }, args =>
            {
                var a = CaptureArgs.Parse(args);
                args.Done();
                // The path is checked here, on the request thread, so a bad name answers 400 before anything runs.
                string path = CaptureArgs.FramePath(RunPilotState.Session.RunDir, DateTime.Now.ToString("HHmmss", System.Globalization.CultureInfo.InvariantCulture), a.Name);
                return CaptureSave(a, path);
            });

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "game.status",
                Summary = "scene, stage, readiness, run, body, pause and time scale, and the input owner",
                Mutates = false,
                Needs = Needs.None,
                Args = new ArgSpec[0],
            }, args => Status());

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "console.run",
                Summary = "runs one console line as the local user through the console filter; returns the lines it printed",
                Mutates = true,
                Needs = Needs.None,
                Args = new[] { new ArgSpec { Name = "line", Type = "string", Required = true } },
            }, args =>
            {
                string line = args.Str("line", required: true);
                if (line.Trim().Length == 0) throw new ApiException(ErrorKind.InvalidRequest, "line is empty");
                if (line.Length > MaxCommandChars) throw new ApiException(ErrorKind.InvalidRequest, "line is over " + MaxCommandChars + " characters");
                return ConsoleRun(line);
            });
        }

        static IEnumerator Status()
        {
            var body = GameReads.PlayerBody();
            string bodyName = Readiness.Alive(body) ? body.name.Replace("(Clone)", "") : null;
            var snap = FrameSnapshot.Current;
            var w = new JsonWriter();
            w.BeginObject();
            w.Name("scene"); w.Value(snap.Scene);
            w.Name("stage"); w.Value(Readiness.Stage());
            w.Name("ready"); w.Value(RunPilotState.Ready);
            w.Name("why"); if (RunPilotState.Ready) w.Null(); else w.Value(RunPilotState.Why);
            w.Name("run");
            var gt = Events.GameTime;
            if (gt == null) w.Null();
            else
            {
                w.BeginObject();
                w.Name("stopwatch"); w.Value(gt.Value);
                w.EndObject();
            }
            w.Name("body");
            if (bodyName == null) w.Null();
            else
            {
                w.BeginObject();
                w.Name("name"); w.Value(bodyName);
                w.EndObject();
            }
            w.Name("paused"); w.Value(snap.Paused);
            w.Name("timeScale"); w.Value((double)Time.timeScale);
            w.Name("singlePlayer"); w.Value(GameReads.SinglePlayer());
            w.Name("owner"); w.Value(RunPilotState.Owner.ToString());
            w.Name("autopilot");
            var auto = AutopilotRun.Current;
            if (auto != null) w.Value(auto.Goal.ToString()); else w.Null();
            w.Name("lastProjectile");
            if (WatchSets.LastProjectile is Vector3 last) EventHooks.Vec(w, last); else w.Null();
            w.EndObject();
            yield return Json.Parse(w.ToString());
        }

        /// <summary>The lines the console printed while the command ran and during the next frame; a line the
        /// filter blocked answers 403.</summary>
        static IEnumerator ConsoleRun(string line)
        {
            var console = GameReads.ConsoleInstance();
            if (!Readiness.Alive(console)) throw new ApiException(ErrorKind.PreconditionFailed, "the console isn't up yet", true);
            var lines = new List<string>();
            int dropped = 0;
            GameConsole.LogReceivedDelegate onLog = log =>
            {
                string text = GameReads.LogMessage(log) ?? "";
                if (lines.Count >= MaxLines)
                {
                    dropped++;
                    return;
                }
                lines.Add(text.Length > MaxLineChars ? text.Substring(0, MaxLineChars) : text);
            };
            var logReceived = GameReads.LogReceived;
            long blocked = ConsoleFilter.BlockedCount;
            logReceived.AddEventHandler(null, onLog);
            try
            {
                GameReads.ConsoleSubmit(console, GameReads.Sender(GameReads.FirstLocalUser()), line, false);
                if (ConsoleFilter.BlockedCount != blocked)
                    throw new ApiException(ErrorKind.Forbidden, "console command blocked: " + ConsoleFilter.LastBlocked);
                yield return Wait.Frames(1);
            }
            finally
            {
                logReceived.RemoveEventHandler(null, onLog);
            }

            var w = new JsonWriter();
            w.BeginObject();
            w.Name("lines");
            w.BeginArray();
            foreach (var l in lines) w.Value(l);
            w.EndArray();
            if (dropped > 0)
            {
                w.Name("droppedLines"); w.Value((long)dropped);
            }
            w.EndObject();
            yield return Json.Parse(w.ToString());
        }
    }
}
