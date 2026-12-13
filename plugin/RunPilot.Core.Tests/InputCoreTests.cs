using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class InputCoreTests
    {
        public static void Run()
        {
            ButtonNameRows();
            VirtualButtonRows();
            KeyItemRows();
            AimRows();
            LookRows();
            DeadmanRows();
            ActStepRows();
        }

        static string R3(double v) { return (Math.Round(v, 3) + 0.0).ToString(CultureInfo.InvariantCulture); }   // + 0.0: no "-0"

        static void LookRows()
        {
            Equal("delta_wraps", "20,-20,180,0", string.Join(",", new[] { AimMath.Delta(350, 10), AimMath.Delta(10, 350), AimMath.Delta(0, 180), AimMath.Delta(90, 450) }.Select(R3)));

            // world direction to the game's camera-relative move axes (x right, y forward)
            var east = LookMath.MoveAxes(new V3(1, 0, 0), 0);
            Equal("move_east_camera_north", "1,0", R3(east.x) + "," + R3(east.y));
            var eastFacingEast = LookMath.MoveAxes(new V3(1, 0, 0), 90);
            Equal("move_east_camera_east", "0,1", R3(eastFacingEast.x) + "," + R3(eastFacingEast.y));
            var northFacingEast = LookMath.MoveAxes(new V3(0, 0, 1), 90);
            Equal("move_north_camera_east", "-1,0", R3(northFacingEast.x) + "," + R3(northFacingEast.y));
            var longer = LookMath.MoveAxes(new V3(3, 7, 4), 0);
            Equal("move_is_a_direction", "0.6,0.8", R3(longer.x) + "," + R3(longer.y));
            var none = LookMath.MoveAxes(new V3(0, 5, 0), 30);
            Equal("move_straight_up_is_none", "0,0", R3(none.x) + "," + R3(none.y));

            // the camera sits 5 m behind the pivot looking north; the target is 10 m east of the pivot
            var behind = LookMath.Toward(new V3(0, 0, -5), new V3(0, 0, 1), new V3(0, 0, 0), new V3(10, 0, 0));
            Equal("look_turns_about_the_pivot", "90,0", R3(behind.dYaw) + "," + R3(behind.dPitch));
            Equal("look_error_is_the_rays", R3(AimMath.Angle(new V3(0, 0, 1), new V3(10, 0, 5))), R3(behind.errorDeg));
            // an over-the-shoulder camera whose ray already passes through the target needs no turn
            var shoulder = LookMath.Toward(new V3(1, 0.5, -5), new V3(0, 0, 1), new V3(0, 0, 0), new V3(1, 0.5, 30));
            Equal("look_on_target_is_still", "0,0,0", R3(shoulder.dYaw) + "," + R3(shoulder.dPitch) + "," + R3(shoulder.errorDeg));
            // the ray points at yaw 350; the target is at yaw 10: the short way is +20
            double r350 = 350 * Math.PI / 180, r10 = 10 * Math.PI / 180;
            var wrap = LookMath.Toward(new V3(0, 0, 0), new V3(Math.Sin(r350), 0, Math.Cos(r350)), new V3(0, 0, 0), new V3(50 * Math.Sin(r10), 0, 50 * Math.Cos(r10)));
            Equal("look_takes_the_short_way", "20", R3(wrap.dYaw));
            var up = LookMath.Toward(new V3(0, 0, 0), new V3(0, 0, 1), new V3(0, 0, 0), new V3(0, 40, 0.0001));
            Equal("look_pitch_is_clamped", "-85", R3(up.dPitch));
            var down = LookMath.Toward(new V3(0, 0, 0), new V3(0, 0, 1), new V3(0, 0, 0), new V3(0, -10, 10));
            Equal("look_down_is_positive_pitch", "45", R3(down.dPitch));
            var onPivot = LookMath.Toward(new V3(0, 0, -5), new V3(0, 0, 1), new V3(0, 0, 0), new V3(0, 0, 0.01));
            Equal("look_at_the_pivot_is_still", "0,0", R3(onPivot.dYaw) + "," + R3(onPivot.dPitch));

            var angles = LookMath.Angles(new V3(0, 0, 1), 90, 10);
            Equal("look_angles", "90,10,90", R3(angles.dYaw) + "," + R3(angles.dPitch) + "," + R3(angles.errorDeg));
            var steep = LookMath.Angles(new V3(1, 0, 0), 90, -120);
            Equal("look_angles_clamped", "0,-85,85", R3(steep.dYaw) + "," + R3(steep.dPitch) + "," + R3(steep.errorDeg));
        }

        static void DeadmanRows()
        {
            // what an act step waits on: the game has read the tap, and the cycle has been handed over
            var p = new VirtualButtons();
            Check("pending_idle", !p.Pending(Btn.Jump) && p.PendingCycles == 0);
            p.Tap(Btn.Jump);
            p.Tap(Btn.Jump);
            Check("pending_until_read", p.Pending(Btn.Jump) && !p.Pending(Btn.Primary));
            p.Observe(Btn.Jump, p.IsDown(Btn.Jump));
            Check("pending_while_a_tap_is_queued", p.Pending(Btn.Jump));
            p.Tick(5);
            p.Observe(Btn.Jump, p.IsDown(Btn.Jump));
            Check("pending_ends_once_every_tap_was_read", !p.Pending(Btn.Jump));
            p.Hold(Btn.Primary);
            Check("a_hold_is_not_pending", !p.Pending(Btn.Primary));
            p.CycleKeyItem(1);
            p.CycleKeyItem(-1);
            Equal("pending_cycles", 2, p.PendingCycles);
            p.KeyItemAxis(1);
            Equal("pending_cycles_after_a_latch", 1, p.PendingCycles);
            p.ReleaseAll();
            Equal("pending_cycles_after_release", 0, p.PendingCycles);

            var d = new Deadman();
            Equal("deadman_default_ttl", 3000, Deadman.DefaultTtlMs);
            Check("deadman_idle_never_fires", !d.ShouldRelease(1000000, active: false, holders: 0));
            Check("deadman_unrenewed_fires", d.ShouldRelease(1, active: true, holders: 0));
            d.Renew(1000, 500);
            Equal("deadman_expiry", 1500L, d.ExpiresMs);
            Check("deadman_holds_until_ttl", !d.ShouldRelease(1499, active: true, holders: 0));
            Check("deadman_fires_at_ttl", d.ShouldRelease(1500, active: true, holders: 0));
            Check("deadman_waits_for_a_job", !d.ShouldRelease(999999, active: true, holders: 1));
            d.Renew(2000, 0);
            Equal("deadman_zero_ttl_is_default", 5000L, d.ExpiresMs);
        }

        static void ButtonNameRows()
        {
            var all = (Btn[])Enum.GetValues(typeof(Btn));
            Equal("action_ids", "7,8,9,10,4,18,5,6,28,44", string.Join(",", all.Select(Btns.ActionId)));
            Check("action_ids_round_trip", all.All(b => Btns.FromActionId(Btns.ActionId(b)) == b));
            Check("action_id_not_a_button", Btns.FromActionId(47) == null && Btns.FromActionId(0) == null && Btns.FromActionId(-1) == null);
            Equal("key_item_cycle_axis", 47, Btns.KeyItemCycleAxis);
            Equal("alias_shift", (Btn?)Btn.Utility, TryBtn("SHIFT"));
            Equal("alias_key_item", (Btn?)Btn.KeyItem, TryBtn("key_item"));
            Equal("parse_names", "Primary,Primary,Secondary,Special,Jump,Interact,Equipment,Sprint,Ping,KeyItem,Sprint,Utility",
                string.Join(",", new[] { "primary", "M1", "m2", "r", "space", "E", "q", "ctrl", "Ping", "KeyItem", "SPRINT", "utility" }
                    .Select(n => TryBtn(n)?.ToString() ?? "refused")));
            Check("no_info_button", Throws<ApiException>(() => Btns.Parse("info"), e => e.Message.Contains("primary") && e.Kind == ErrorKind.InvalidRequest));
            Check("parse_rejects_numbers", Throws<ApiException>(() => Btns.Parse("3")));
            Check("parse_rejects_null", Throws<ApiException>(() => Btns.Parse(null)));
        }

        static void VirtualButtonRows()
        {
            var v = new VirtualButtons();
            v.Tap(Btn.Special);
            v.Tap(Btn.Special);
            Equal("two_taps_two_presses", 2, RisingEdges(v, Btn.Special, ticks: 10));

            var spaced = new VirtualButtons();
            spaced.Tap(Btn.Jump);
            spaced.Tap(Btn.Jump);
            Equal("taps_up_between", "1,0,1,0,0,0", Pattern(spaced, Btn.Jump, 6));

            // the game ORs its polls between fixed ticks: at 240 fps (4 polls a tick) each tap is still its own press
            var fast = new VirtualButtons();
            for (int i = 0; i < 3; i++) fast.Tap(Btn.Special);
            Equal("taps_at_high_fps", 3, GamePresses(fast, Btn.Special, ticks: 20, framesPerTick: 4));

            var unpolled = new VirtualButtons();
            unpolled.Tap(Btn.Interact);
            for (long t = 1; t <= 5; t++) unpolled.Tick(t);   // the game isn't reading input (a menu, a loading screen)
            bool stillDown = unpolled.IsDown(Btn.Interact);
            unpolled.Observe(Btn.Interact, true);
            unpolled.Tick(6);
            Check("tap_waits_for_the_game", stillDown && !unpolled.IsDown(Btn.Interact));

            var held = new VirtualButtons();
            held.Hold(Btn.Primary, untilTick: 5);
            Equal("hold_until_tick", "1,1,1,1,0,0", Pattern(held, Btn.Primary, 6));

            // a tap queued behind a hold waits for the hold to end and one tick of up
            var holdThenTap = new VirtualButtons();
            holdThenTap.Hold(Btn.Primary, untilTick: 3);
            holdThenTap.Tap(Btn.Primary);
            Equal("tap_after_hold", "1,1,0,1,0", Pattern(holdThenTap, Btn.Primary, 5));

            var forever = new VirtualButtons();
            forever.Hold(Btn.Primary);
            forever.Hold(Btn.Secondary);
            forever.Tick(1000);
            bool bothDown = forever.IsDown(Btn.Primary) && forever.IsDown(Btn.Secondary);
            forever.Release(Btn.Primary);
            Check("release_one", bothDown && !forever.IsDown(Btn.Primary) && forever.IsDown(Btn.Secondary));

            Check("release_all_clears", ReleaseAllClearsQueued());

            var active = new VirtualButtons();
            bool idle = !active.AnyActive;
            active.Tap(Btn.Jump);
            bool tapActive = active.AnyActive;
            active.Tick(1);
            active.Observe(Btn.Jump, true);
            bool afterSeen = active.AnyActive;
            active.Hold(Btn.Sprint, untilTick: 3);
            bool holding = active.AnyActive;
            active.Tick(3);
            Check("any_active", idle && tapActive && !afterSeen && holding && !active.AnyActive,
                string.Join(",", idle, tapActive, afterSeen, holding, active.AnyActive));

            Check("bad_button", Throws<ArgumentOutOfRangeException>(() => new VirtualButtons().Tap((Btn)42)));
        }

        static bool ReleaseAllClearsQueued()
        {
            var v = new VirtualButtons();
            for (int i = 0; i < 3; i++) v.Tap(Btn.Special);
            v.Hold(Btn.Primary);
            v.CycleKeyItem(1);
            v.ReleaseAll();
            bool anyDown = false;
            for (long t = 1; t <= 10; t++)
            {
                v.Tick(t);
                foreach (Btn b in Enum.GetValues(typeof(Btn)))
                {
                    bool d = v.IsDown(b);
                    v.Observe(b, d);
                    anyDown |= d;
                }
                anyDown |= v.KeyItemAxis((int)t) != 0;
            }
            return !anyDown && !v.AnyActive;
        }

        static void KeyItemRows()
        {
            var k = new VirtualButtons();
            k.CycleKeyItem(-1);
            Equal("key_item_axis_one_frame", "-1,-1,0", Floats(k.KeyItemAxis(5), k.KeyItemAxis(5), k.KeyItemAxis(6)));
            var next = new VirtualButtons();
            next.CycleKeyItem(1);
            Equal("key_item_axis_next", "1,1,0", Floats(next.KeyItemAxis(9), next.KeyItemAxis(9), next.KeyItemAxis(10)));

            // a second cycle waits, like a second tap, for one tick of 0 after the first one's tick
            var two = new VirtualButtons();
            two.CycleKeyItem(1);
            two.CycleKeyItem(-1);
            var reads = new List<float>();
            two.Tick(1);
            reads.Add(two.KeyItemAxis(1));
            reads.Add(two.KeyItemAxis(1));
            reads.Add(two.KeyItemAxis(2));
            two.Tick(2);
            reads.Add(two.KeyItemAxis(3));
            two.Tick(3);
            reads.Add(two.KeyItemAxis(4));
            reads.Add(two.KeyItemAxis(4));
            reads.Add(two.KeyItemAxis(5));
            Equal("key_item_cycles_spaced", "1,1,0,0,-1,-1,0", Floats(reads.ToArray()));

            var pending = new VirtualButtons();
            pending.CycleKeyItem(1);
            bool before = pending.AnyActive;
            pending.KeyItemAxis(1);
            Check("key_item_active", before && !pending.AnyActive);
            Check("key_item_bad_dir", Throws<ArgumentOutOfRangeException>(() => new VirtualButtons().CycleKeyItem(0))
                && Throws<ArgumentOutOfRangeException>(() => new VirtualButtons().CycleKeyItem(2)));
        }

        static void AimRows()
        {
            var o = new V3(0, 0, 0);
            Equal("yaw_east", 90.0, Math.Round(AimMath.YawPitch(o, new V3(1, 0, 0)).yaw, 6));
            Equal("yaw_west", 270.0, Math.Round(AimMath.YawPitch(o, new V3(-1, 0, 0)).yaw, 6));
            Equal("yaw_north", 0.0, Math.Round(AimMath.YawPitch(o, new V3(0, 0, 1)).yaw, 6));
            Equal("pitch_up_negative", -45.0, Math.Round(AimMath.YawPitch(o, new V3(0, 1, 1)).pitch, 6));
            Equal("pitch_down_positive", 45.0, Math.Round(AimMath.YawPitch(o, new V3(0, -1, 1)).pitch, 6));
            var offset = AimMath.YawPitch(new V3(1, 2, 3), new V3(2, 2, 3));
            Check("yaw_pitch_relative", Math.Round(offset.yaw, 6) == 90.0 && Math.Round(offset.pitch, 6) == 0.0);

            Equal("bearing_west", 270.0, Math.Round(AimMath.Bearing(new V3(0, 0, 1), new V3(-1, 0, 0)), 6));
            Equal("bearing_left_of_east", 270.0, Math.Round(AimMath.Bearing(new V3(1, 0, 0), new V3(0, 0, 1)), 6));
            Equal("bearing_right_of_east", 90.0, Math.Round(AimMath.Bearing(new V3(1, 0, 0), new V3(0, 0, -1)), 6));
            Equal("bearing_ignores_height", 90.0, Math.Round(AimMath.Bearing(new V3(0, 0, 1), new V3(1, 50, 0)), 6));
            // a hair west of north: a plain "+360 when negative" rounds to exactly 360
            double tinyWestYaw = AimMath.YawPitch(o, new V3(-1e-18, 0, 1)).yaw;
            double tinyWestBearing = AimMath.Bearing(new V3(0, 0, 1), new V3(-1e-18, 0, 1));
            Check("angles_stay_below_360", tinyWestYaw >= 0 && tinyWestYaw < 360 && tinyWestBearing >= 0 && tinyWestBearing < 360,
                tinyWestYaw.ToString("R", CultureInfo.InvariantCulture) + " " + tinyWestBearing.ToString("R", CultureInfo.InvariantCulture));

            Equal("angle_right", 90.0, Math.Round(AimMath.Angle(new V3(1, 0, 0), new V3(0, 1, 0)), 6));
            Equal("angle_same", 0.0, Math.Round(AimMath.Angle(new V3(2, 0, 0), new V3(1, 0, 0)), 6));
            Equal("angle_opposite", 180.0, Math.Round(AimMath.Angle(new V3(1, 0, 0), new V3(-3, 0, 0)), 6));
            Equal("clamp_pitch", "85,-85,10,0",
                string.Join(",", new[] { 100.0, -90.0, 10.0, double.NaN }.Select(p => AimMath.ClampPitch(p).ToString(CultureInfo.InvariantCulture))));
        }

        static void ActStepRows()
        {
            Check("act_unknown_kind", Throws<ApiException>(() => Steps("[{\"jump\":1}]"), e => e.Message.Contains("step 0") && e.Kind == ErrorKind.InvalidRequest));
            var walk = TrySteps("[{\"move_to\":{\"target\":\"nearest_pickup\"},\"within_m\":1,\"timeout_s\":10},{\"interact\":{\"target\":\"nearest_chest\"}}]");
            Check("act_within_timeout", walk != null && walk[0].WithinM == 1 && walk[0].TimeoutS == 10 && walk[1].WithinM == 2);
            // A walk step with no timeout_s gets the default, so a long walk ends with its own error and not the job's.
            Check("act_walk_default_timeout", walk != null && walk[1].TimeoutS == ActSteps.DefaultWalkTimeoutS && ActSteps.DefaultWalkTimeoutS == 120);
            Check("act_timeout_only_on_walks", Throws<ApiException>(() => Steps("[{\"tap\":\"jump\",\"timeout_s\":1}]"), e => e.Message.Contains("step 0")));
            var rel = TrySteps("[{\"release\":\"all\"},{\"release\":\"primary\"}]");
            Check("act_release_all", rel != null && rel[0].ReleaseAll && !rel[1].ReleaseAll && rel[1].Button == Btn.Primary);
            Check("act_hold_all_refused", Throws<ApiException>(() => Steps("[{\"hold\":\"all\"}]")));
            Check("act_release_all_any_case", TrySteps("[{\"release\":\"ALL\"}]")?[0].ReleaseAll == true);

            var every = TrySteps("[{\"hold\":\"m1\",\"for_s\":1.5},{\"tap\":\"special\"},{\"release\":\"primary\"},{\"move\":{\"x\":0,\"y\":1},\"for_s\":2},"
                + "{\"move_to\":{\"point\":[1,2,3]}},{\"look\":{\"yaw\":90,\"pitch\":10}},{\"interact\":{\"target\":\"teleporter\"},\"timeout_s\":10},"
                + "{\"choose\":{\"index\":0}},{\"wait\":{\"ticks\":15}},"
                + "{\"wait_for\":{\"event\":\"projectile.spawned\",\"match\":{\"prefab\":\"ExampleProjectile\"},\"timeout_s\":3}},"
                + "{\"key_item_cycle\":-1}]");
            Equal("act_kinds", "hold,tap,release,move,move_to,look,interact,choose,wait,wait_for,key_item_cycle",
                every == null ? "refused" : string.Join(",", every.Select(s => s.Kind)));
            Check("act_fields", every != null && every[0].Button == Btn.Primary && every[0].ForS == 1.5 && every[1].Button == Btn.Special
                && every[3].X == 0 && every[3].Y == 1 && every[3].ForS == 2 && every[4].MoveTo.Arr("point").Count == 3
                && every[5].Look.Num("yaw") == 90 && every[6].Interact.Str("target") == "teleporter" && every[6].TimeoutS == 10
                && every[7].Choose == 0 && every[8].Wait.Int("ticks") == 15 && every[9].WaitFor.Str("event") == "projectile.spawned"
                && every[10].Cycle == -1);
            var until = TrySteps("[{\"wait_for\":{\"riding\":true,\"still\":true,\"for_s\":0.5,\"timeout_s\":8}}]");
            Check("act_wait_for_a_condition", until != null && until[0].Kind == "wait_for" && until[0].WaitFor == null && until[0].Until.Terms.Length == 2
                && until[0].Until.ForS == 0.5 && until[0].Until.TimeoutS == 8);
            Check("act_wait_for_an_event_has_no_condition", every != null && every[9].Until == null);
            Check("act_bad_condition_names_its_step", Throws<ApiException>(() => Steps("[{\"tap\":\"jump\"},{\"wait_for\":{\"ridin\":true}}]"),
                e => e.Kind == ErrorKind.InvalidRequest && e.Message.StartsWith("step 1: ") && e.Message.Contains("riding")
                    && e.Data is JsonObject d && d.Num("step", -1) == 1 && d.Str("field") == "wait_for.ridin"));
            // A hold's release and the press after it must not land in one frame, or the game sees one long press.
            var ends = TrySteps("[{\"wait\":{\"s\":1}},{\"wait_for\":{\"riding\":true}},{\"look\":{\"yaw\":1}},{\"move_to\":{\"target\":\"teleporter\"}},"
                + "{\"move\":{\"y\":1},\"for_s\":1},{\"move\":{\"y\":1}},{\"hold\":\"jump\",\"for_s\":1},{\"hold\":\"jump\"},{\"release\":\"jump\"},{\"tap\":\"jump\"},"
                + "{\"interact\":{\"target\":\"teleporter\"}},{\"choose\":{\"index\":0}},{\"key_item_cycle\":1}]");
            Equal("act_ends_clean", "wait,wait_for,look,move_to,move", ends == null ? "refused" : string.Join(",", ends.Where(s => s.EndsClean).Select(s => s.Kind)));
            Check("act_hold_keeps_holding", TrySteps("[{\"hold\":\"primary\"}]")?[0].ForS == 0);
            Check("act_empty", TrySteps("[]")?.Count == 0);
            Check("act_look_forms", TrySteps("[{\"look\":{\"point\":[1,2,3],\"track\":true}},{\"look\":{\"target\":\"group-a.center\"}},{\"look\":{\"pitch\":-20}}]")?.Count == 3);

            string[] refused =
            {
                "[{\"hold\":\"primary\",\"for_s\":0}]",                          // for_s must be positive
                "[{\"hold\":\"primary\",\"for_s\":\"1\"}]",                      // and a number
                "[{\"tap\":\"jump\",\"for_s\":1}]",                              // for_s only on hold and move
                "[{\"tap\":\"jump\",\"x\":1}]",                                  // an unknown step-level field
                "[{\"tap\":\"jump\",\"hold\":\"primary\"}]",                     // one kind per step
                "[{\"wait\":{\"seconds\":1}}]",                                  // an unknown field inside a step
                "[{\"wait\":{\"s\":1,\"ticks\":2}}]",                            // one unit per wait
                "[{\"wait\":{}}]",
                "[{\"wait\":{\"ticks\":1.5}}]",                                  // ticks and frames are whole numbers
                "[{\"wait\":{\"frames\":0}}]",
                "[{\"wait\":{\"s\":0}}]",
                "[{\"key_item_cycle\":2}]",
                "[{\"key_item_cycle\":0}]",
                "[{\"key_item_cycle\":\"next\"}]",
                "[{\"move\":{\"x\":2}}]",                                        // axes run -1..1
                "[{\"move\":{\"z\":1}}]",
                "[{\"move_to\":{}}]",
                "[{\"move_to\":{\"point\":[1,2]}}]",
                "[{\"move_to\":{\"point\":[1,2,3],\"target\":\"teleporter\"}}]",
                "[{\"move_to\":{\"target\":\"teleporter\"},\"within_m\":0}]",
                "[{\"move_to\":{\"target\":\"teleporter\"},\"within_m\":\"far\"}]",
                "[{\"look\":{\"target\":\"enemy\",\"yaw\":3}}]",                 // one aim source per look
                "[{\"look\":{}}]",
                "[{\"look\":{\"point\":[1,2,\"x\"]}}]",
                "[{\"look\":{\"target\":\"enemy\",\"track\":1}}]",
                "[{\"interact\":{}}]",
                "[{\"interact\":{\"target\":\"\"}}]",
                "[{\"interact\":{\"target\":\"teleporter\"},\"timeout_s\":0}]",
                "[{\"choose\":{\"index\":-1}}]",
                "[{\"choose\":{\"index\":1.5}}]",
                "[{\"wait_for\":{}}]",                                           // wait_for needs an event or a condition
                "[{\"wait_for\":{\"match\":{}}}]",
                "[{\"wait_for\":7}]",
                "[{\"wait_for\":{\"event\":\"chat\",\"riding\":true}}]",          // one or the other
                "[{\"wait_for\":{\"event\":\"\"}}]",
                "[{\"wait_for\":{\"event\":\"chat\",\"match\":[]}}]",
                "[{\"wait_for\":{\"event\":\"chat\",\"timeout_s\":0}}]",
                "[{\"tap\":\"info\"}]",
                "[{\"tap\":7}]",
                "[1]",
                "[{}]",
            };
            var accepted = refused.Where(json => !Throws<ApiException>(() => Steps(json),
                e => e.Kind == ErrorKind.InvalidRequest && e.Message.Contains("step 0"))).ToList();
            Check("act_refusals", accepted.Count == 0, "accepted: " + string.Join(" ", accepted));
            Check("act_error_names_step", Throws<ApiException>(() => Steps("[{\"tap\":\"jump\"},{\"tap\":\"nope\"}]"),
                e => e.Message.Contains("step 1") && e.Message.Contains("primary") && e.Data is JsonObject d && d.Num("step", -1) == 1));
            Check("act_null_steps", Throws<ApiException>(() => ActSteps.Parse(null), e => e.Kind == ErrorKind.InvalidRequest));
            // a long name from a request is cut short in the message that goes back to the caller and into logs
            Check("long_names_cut", Throws<ApiException>(() => Btns.Parse(new string('x', 500)), e => e.Message.Length < 300)
                && Throws<ApiException>(() => Steps("[{\"" + new string('k', 500) + "\":1}]"), e => e.Message.Length < 300 && e.Message.Contains("step 0")));
        }

        static List<ActStep> Steps(string json)
        {
            return ActSteps.Parse((JsonArray)Json.Parse(json));
        }

        /// <summary>The steps, or null when Parse refuses them, so a refusal fails its own row and not the suite.</summary>
        static List<ActStep> TrySteps(string json)
        {
            try { return Steps(json); }
            catch (ApiException) { return null; }
        }

        static Btn? TryBtn(string name)
        {
            try { return Btns.Parse(name); }
            catch (ApiException) { return null; }
        }

        /// <summary>One poll a tick: Tick, then the shim answers the game once. "1" is down.</summary>
        static string Pattern(VirtualButtons v, Btn b, int ticks)
        {
            var sb = new StringBuilder();
            for (long t = 1; t <= ticks; t++)
            {
                v.Tick(t);
                bool down = v.IsDown(b);
                v.Observe(b, down);
                if (sb.Length > 0) sb.Append(',');
                sb.Append(down ? '1' : '0');
            }
            return sb.ToString();
        }

        static int RisingEdges(VirtualButtons v, Btn b, int ticks)
        {
            string p = "0," + Pattern(v, b, ticks);
            int edges = 0;
            for (int i = 2; i < p.Length; i += 2)
                if (p[i] == '1' && p[i - 2] == '0') edges++;
            return edges;
        }

        /// <summary>framesPerTick polls between fixed ticks. Like the game, each fixed tick pushes the OR of the polls
        /// since the last one and clears it; returns the presses those pushes make (their rising edges).</summary>
        static int GamePresses(VirtualButtons v, Btn b, int ticks, int framesPerTick)
        {
            bool buffer = false, last = false;
            int presses = 0;
            for (long t = 1; t <= ticks; t++)
            {
                bool pushed = buffer;
                buffer = false;
                if (pushed && !last) presses++;
                last = pushed;
                v.Tick(t);
                for (int f = 0; f < framesPerTick; f++)
                {
                    bool d = v.IsDown(b);
                    v.Observe(b, d);
                    buffer |= d;
                }
            }
            return presses;
        }

        static string Floats(params float[] values)
        {
            return string.Join(",", values.Select(f => f.ToString(CultureInfo.InvariantCulture)));
        }
    }
}
