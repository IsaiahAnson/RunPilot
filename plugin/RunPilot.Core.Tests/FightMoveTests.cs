namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class FightMoveTests
    {
        static FightView At(double dist, double now = 0)
        {
            return new FightView { dist = dist, hpFrac = 1, now = now };
        }

        public static void Run()
        {
            // Range band: hold between NearM and FarM, always moving sideways.
            var m = new FightMove();
            var s = m.Next(At(18));
            T.Check("fight_strafes_in_band", s.strafe != 0 && s.radial == 0, "strafe " + s.strafe + " radial " + s.radial);
            T.Check("fight_fires_in_band", s.fire && !s.sprint);
            T.Check("fight_backs_off_when_near", new FightMove().Next(At(FightMove.NearM - 1)).radial == -1);
            T.Check("fight_closes_in_when_far", new FightMove().Next(At(FightMove.FarM + 1)).radial == 1);
            T.Check("fight_still_strafes_when_near", new FightMove().Next(At(5)).strafe != 0);

            // The strafe side: kept, flipped by a wall or a cliff, and flipped after a while.
            var k = new FightMove();
            int side = k.Next(At(18, 0)).strafe;
            T.Check("strafe_side_is_kept", k.Next(At(18, 1)).strafe == side && k.Next(At(18, 2)).strafe == side);
            var o = new FightMove();
            side = o.Next(At(18, 0)).strafe;
            var blocked = At(18, 1);
            blocked.obstructed = true;
            T.Check("strafe_flips_when_blocked", o.Next(blocked).strafe == -side);
            blocked.now = 1.1;
            T.Check("strafe_no_flip_flop_while_blocked", o.Next(blocked).strafe == -side);
            blocked.now = 1.1 + FightMove.BlockedFlipS;
            T.Check("strafe_flips_again_if_still_blocked", o.Next(blocked).strafe == side);
            var t = new FightMove();
            side = t.Next(At(18, 0)).strafe;
            T.Check("strafe_flips_after_a_while", t.Next(At(18, FightMove.FlipEveryS + 0.1)).strafe == -side);

            // Jumps: only with an enemy near, and spaced out.
            var j = new FightMove();
            T.Check("no_jump_at_range", !j.Next(At(18, 0)).jump);
            T.Check("jump_when_near", j.Next(At(6, 1)).jump);
            T.Check("jump_not_every_tick", !j.Next(At(6, 1.2)).jump);
            T.Check("jump_again_later", j.Next(At(6, 1 + FightMove.JumpEveryS)).jump);

            // The dodge: when it is ready and an enemy is close, not otherwise.
            var d = new FightMove();
            var close = At(FightMove.CloseM - 1, 0);
            T.Check("no_dodge_when_not_ready", !d.Next(close).dodge);
            close.utilityReady = true;
            close.now = 0.1;
            T.Check("dodge_when_close", d.Next(close).dodge);
            close.now = 0.3;
            T.Check("dodge_not_twice_in_a_row", !d.Next(close).dodge);
            var far = At(18, 0);
            far.utilityReady = true;
            T.Check("no_dodge_at_range", !new FightMove().Next(far).dodge);
            var hurt = At(18, 0);
            hurt.utilityReady = true;
            hurt.hpFrac = FightMove.DodgeHp - 0.05;
            T.Check("dodge_when_hurt", new FightMove().Next(hurt).dodge);

            // A ledge ahead: no dodge and no jump, which would carry it over. It still moves and shoots.
            var edge = At(5, 0);
            edge.utilityReady = true;
            edge.hpFrac = 0.2;
            edge.edgeAhead = true;
            s = new FightMove().Next(edge);
            T.Check("edge_ahead_no_dodge", !s.dodge);
            T.Check("edge_ahead_no_jump", !s.jump);
            T.Check("edge_ahead_still_moves_and_shoots", s.fire && (s.strafe != 0 || s.radial != 0));
            var edgeMove = new FightMove();
            edgeMove.Next(edge);
            edge.edgeAhead = false;
            s = edgeMove.Next(edge);
            T.Check("edge_gone_dodges_and_jumps_at_once", s.dodge && s.jump);

            // Retreat: away from the enemy; run without shooting when it is close, shoot when it is far.
            var r = At(10, 0);
            r.retreat = true;
            s = new FightMove().Next(r);
            T.Check("retreat_moves_away", s.radial == -1);
            T.Check("retreat_runs_when_enemy_close", s.sprint && !s.fire);
            // A correction can cancel that sprint on a fresh or held plan.
            bool Counter(EdgeAction edge, Danger danger = Danger.None, bool cover = false, CombatStyle style = null) =>
                FightMove.GuardPrimary(s, style ?? CombatStyle.Commando, danger, edge, cover);
            T.Check("guard_no_shot_while_sprinting", !Counter(EdgeAction.Brake));
            s.sprint = false;
            T.Check("guard_brake_returns_primary", Counter(EdgeAction.Brake));
            T.Check("guard_turn_returns_primary", Counter(EdgeAction.Turn));
            T.Check("guard_stop_returns_primary", Counter(EdgeAction.Stop));
            T.Check("guard_clear_leaves_plan_alone", !Counter(EdgeAction.Clear));
            T.Check("guard_cover_keeps_priority", !Counter(EdgeAction.Turn, cover: true));
            T.Check("guard_laser_keeps_priority", !Counter(EdgeAction.Brake, Danger.Laser));
            T.Check("guard_nova_keeps_priority", !Counter(EdgeAction.Stop, Danger.Nova));
            T.Check("guard_excludes_other_survivors", !Counter(EdgeAction.Brake, style: CombatStyle.Huntress));
            T.Check("guard_excludes_melee_loadout", !Counter(EdgeAction.Brake,
                style: CombatStyle.Resolve("CommandoBody", AttackRange.Melee)));
            s.fire = true;
            T.Check("guard_leaves_regular_attacks_alone", !Counter(EdgeAction.Brake));
            r.dist = FightMove.FleeM + 5;
            s = new FightMove().Next(r);
            T.Check("retreat_shoots_from_far", s.radial == -1 && !s.sprint && s.fire);
            r.dist = 10;
            r.utilityReady = true;
            T.Check("retreat_dodges", new FightMove().Next(r).dodge);

            // The teleporter zone: near its edge the only move is back in.
            var z = At(18, 0);
            z.zoneRadius = 30;
            z.zoneDist = 10;
            s = new FightMove().Next(z);
            T.Check("zone_strafes_inside", !s.toZone && s.strafe != 0);
            z.zoneDist = 30 * FightMove.ZoneEdge + 1;
            s = new FightMove().Next(z);
            T.Check("zone_edge_goes_back_in", s.toZone && s.strafe == 0 && s.radial == 0 && s.fire);
            z.retreat = true;
            T.Check("zone_does_not_hold_a_retreat", !new FightMove().Next(z).toZone);
            var near = At(5, 0);
            near.zoneRadius = 30;
            near.zoneDist = 10;
            T.Check("zone_still_backs_off_inside", new FightMove().Next(near).radial == -1);
        }
    }
}
