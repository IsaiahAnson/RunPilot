using System;
using RoR2;
using RoR2.CharacterAI;
using RoR2.Navigation;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    internal enum NavResult { Arrived, Moving, Stuck, NoPath }

    /// <summary>Walks the player's body to a point through the game's ground node graph (design 9.10). It asks the
    /// navigation system for an agent, feeds it the body's and the goal's positions, and turns the next waypoint
    /// into a world move direction and the agent's jump into jump taps. Its only output is VirtualInput. The one
    /// walker for act's move_to and interact and for the autopilot. Main thread only; Dispose gives the agent back.</summary>
    internal sealed class Navigator : IDisposable
    {
        /// <summary>Stuck windows in a row before a walk gives up.</summary>
        const int GiveUpAfter = 4;
        const float SprintBeyondM = 10f, VerticalReachM = 4f;

        BroadNavigationSystem.Agent agent;
        bool hasAgent;
        CharacterBody agentBody, noAgentFor;
        readonly StuckDetector stuck = new StuckDetector();
        bool sprinting;
        // With no path the walk is a straight line; the game's local navigator keeps that line off cliffs.
        readonly LocalNavigator local = new LocalNavigator();
        CharacterBody localBody;
        float localPlanned;
        Vector3 localMove;
        const float LocalPlanEveryS = 0.15f;

        // The bold plan. The path finder only uses a jump link when the body's jump clears it at a walk. On
        // Aphelian Sanctuary every way to the teleporter has a link that asks for 5.3 m at a sprint; Commando
        // jumps 3.75 m, so the answer was "no path". After a moment without a path the walker asks again with
        // a higher jump, runs at those links and adds the utility skill in the air. Two falls end it.
        const float BoldJumpM = 8f, BoldAfterS = 1.5f, BoostAfterS = 0.3f, TeleportM = 15f;
        bool bold;
        readonly BoldFalls falls = new BoldFalls();
        float unreachableSince = -1f, boostAt = -1f, lastStep = -1f;
        Vector3 lastGoal, lastFoot, lastDir;
        CharacterBody aheadBody;
        float waitSince = -1f;
        bool dropping;
        const float FallWatchS = 8f;
        float fallWatchUntil = -1f;
        Vector3 fallGoal;
        bool lastGrounded = true;
        readonly GroundProbe guard = new GroundProbe();
        readonly PursuitGuard pursuitGuard = new PursuitGuard();
        HurtBox pursued;
        public bool GuardedPursuit { get; private set; }
        public bool KeptSide { get; private set; }
        float nextGuard;
        Vector3 checkedDir, checkedVelocity;
        public Vector3 LastMove => lastDir;
        public Vector3 Requested { get; private set; }
        public EdgeAction Correction { get; private set; }
        public bool Fallback { get; private set; }
        public bool PlannedDrop { get; private set; }

        // How much walking is left to the goal, along the path. The straight-line distance says nothing on a
        // winding map: the way to Aphelian Sanctuary's teleporter leads away from it for a minute.
        const float PathLeftEveryS = 2f, PathLeftFreshS = 6f, PathLeftSoonS = 0.5f;
        float pathLeftAt = -100f;
        double? pathLeft;
        bool pathLeftPending;

        /// <summary>True in the half second between a change (goal, jump limit, a fall) and the next measuring:
        /// no path left is known then, which is not the same as there being no path.</summary>
        public bool PathLeftPending { get { return pathLeftPending; } }

        /// <summary>Metres of path left to goal, when the walker is on its way there and has a path; else null.</summary>
        public double? PathLeftTo(Vector3 goal)
        {
            if ((goal - lastGoal).sqrMagnitude > 25f || Time.time - pathLeftAt > PathLeftFreshS) return null;
            return pathLeft;
        }

        /// <summary>What was measured no longer holds (another goal, another jump limit, another place): no
        /// reading until the next one, which comes within half a second and not at once, so a goal that keeps
        /// moving can't make the path finder run every frame.</summary>
        void MeasureSoon()
        {
            pathLeft = null;
            pathLeftPending = true;
            pathLeftAt = Mathf.Min(pathLeftAt, Time.time - PathLeftEveryS + PathLeftSoonS);
        }

        void MeasurePath(CharacterBody body, Vector3 foot, Vector3 goal, float now)
        {
            if (now - pathLeftAt < PathLeftEveryS) return;
            pathLeftAt = now;
            pathLeft = null;
            pathLeftPending = false;
            if (!hasAgent) return;
            // The agent's own limit, so the measure is the route it walks. The careful and the bold route
            // differ in length; the autopilot keeps a separate count for each.
            pathLeft = PathLength(body, foot, goal, agent.maxJumpHeight);
        }

        /// <summary>Metres of path from one place to another for a body that jumps this high, with the agent's
        /// slope and speed; null when there is no path, no ground graph or no agent. One run of the path finder.</summary>
        double? PathLength(CharacterBody body, Vector3 from, Vector3 to, float jumpHeight)
        {
            if (!hasAgent) return null;
            RoR2.Path path = null;
            try
            {
                var graph = GroundGraph();
                if (!graph) return null;
                path = new RoR2.Path(graph);
                var req = new RoR2.Navigation.NodeGraph.PathRequest();
                req.startPos = from;
                req.endPos = to;
                req.hullClassification = body.hullClassification;
                req.maxJumpHeight = jumpHeight;
                req.maxSlope = agent.maxSlopeAngle;
                req.maxSpeed = agent.maxWalkSpeed;
                req.path = path;
                var task = graph.ComputePath(req);
                if (task == null || !task.wasReachable) return null;
                double sum = 0;
                Vector3 prev = from;
                for (int i = 0; i < path.waypointsCount; i++)
                {
                    Vector3 at;
                    if (!graph.GetNodePosition(path[i].nodeIndex, out at)) continue;
                    sum += Vector3.Distance(prev, at);
                    prev = at;
                }
                return sum + Vector3.Distance(prev, to);
            }
            catch (Exception) { return null; }
            finally { if (path != null) { try { path.Dispose(); } catch (Exception) { } } }
        }

        static RoR2.Navigation.NodeGraph GroundGraph()
        {
            var info = SceneInfo.instance;
            return info ? info.GetNodeGraph(RoR2.Navigation.MapNodeGroup.GraphType.Ground) : null;
        }

        /// <summary>Whether Measure can answer for this body: the stage has a ground graph and the navigation
        /// system gave an agent. Without that every answer would read "no path".</summary>
        public bool CanMeasure(CharacterBody body)
        {
            if (body == null) return false;
            Bind(body);
            if (!hasAgent) return false;
            try { return GroundGraph(); } catch (Exception) { return false; }
        }

        /// <summary>Metres of path between two places for this body, the way the walker would go: the careful
        /// route, and when there is none the bold one (unless bold jumps toward that place already ended in
        /// two falls). kind says which, as RouteProgress.Careful or Bold. Null when there is no path. For the
        /// chest survey: up to two runs of the path finder, so the caller asks a few times a second, not
        /// every frame.</summary>
        public double? Measure(CharacterBody body, Vector3 from, Vector3 to, out int kind)
        {
            kind = RouteProgress.Careful;
            if (body == null) return null;
            Bind(body);
            if (!hasAgent) return null;
            double? careful = PathLength(body, from, to, body.maxJumpHeight);
            if (careful != null) return careful;
            kind = RouteProgress.Bold;
            if (!falls.Allowed(to.x, to.y, to.z)) return null;
            return PathLength(body, from, to, Mathf.Max(body.maxJumpHeight, BoldJumpM));
        }

        /// <summary>Whether the walk is on a bold plan, for autopilot.where.</summary>
        public bool Bold { get { return bold; } }

        /// <summary>A point ahead along the walk, at eye height, for looking where it goes.</summary>
        public Vector3? Ahead()
        {
            if (!aheadBody || lastDir.sqrMagnitude < 0.0001f) return null;
            return aheadBody.corePosition + lastDir * 15f;
        }

        /// <summary>A new agent in place of the old one, on the same plan. Issue 61: the game's path follower
        /// keeps its place when a new path comes in, if the new path has the stretch it was on anywhere in it.
        /// A body that fell off a plateau got a path back up the ramp whose last stretch was the one it had been
        /// walking, so the follower skipped the ramp and pointed at a node 35 m overhead, for 16 minutes.
        /// InvalidatePath asks for a new path and leaves that place as it is; only a new agent forgets it.</summary>
        void Replan(CharacterBody body)
        {
            ResetSteering(why: SideReset.Replan);
            bool wasBold = bold;
            float since = unreachableSince;
            Return();
            Bind(body);
            unreachableSince = since;
            if (!hasAgent) { bold = false; return; }
            if (!wasBold) return;
            bold = true;
            agent.maxJumpHeight = Mathf.Max(body.maxJumpHeight, BoldJumpM);
        }

        void SetBold(CharacterBody body, bool on)
        {
            if (bold == on) return;
            ResetSteering();
            bold = on;
            MeasureSoon();
            if (!hasAgent) return;
            agent.maxJumpHeight = on ? Mathf.Max(body.maxJumpHeight, BoldJumpM) : body.maxJumpHeight;
            agent.InvalidatePath();
        }

        /// <summary>How many times the walk has been stuck since it last moved on.</summary>
        public int Stucks { get { return stuck.InARow; } }

        /// <summary>For autopilot.stuck: whether a navigation agent is bound, and what it last said.</summary>
        public bool HasAgent { get { return hasAgent; } }
        public bool LastReachable { get; private set; }
        public float LastHeightGap { get; private set; }
        /// <summary>Where the last step headed: the agent's next waypoint, or the goal when it gave none.</summary>
        public Vector3 LastNext { get; private set; }

        /// <summary>Gives the agent back, so the next step asks for a new one and plans from where the body is.
        /// After a give-up nothing the old agent held is kept (see Replan for what it holds). The falls are:
        /// they are about the map, not the agent.</summary>
        public void Refresh()
        {
            ResetSteering();
            // A bold jump or a drop that is in the air now may still end below the map: that fall is counted.
            if ((bold || dropping) && !lastGrounded) { fallWatchUntil = Time.time + FallWatchS; fallGoal = lastGoal; }
            Return();
            noAgentFor = null;
            stuck.Reset();
            dropping = false;
            waitSince = -1f;
            boostAt = -1f;
            unreachableSince = -1f;
            MeasureSoon();
        }

        /// <summary>One frame of walking toward goal. Arrived within withinM metres (level distance, and no more than
        /// a jump apart in height) stops the body. Stuck and NoPath come after four stuck windows in a row.</summary>
        public NavResult Step(CharacterBody body, Vector3 goal, double withinM, bool fixedGoal = true, bool autopilot = false,
            HurtBox pursuit = null, bool warning = false)
        {
            if (body == null) { Release(); return NavResult.Moving; }
            Vector3 foot = body.footPosition;
            Vector3 flat = goal - foot;
            float dy = Mathf.Abs(flat.y);
            LastHeightGap = flat.y;
            flat.y = 0f;
            if (flat.magnitude <= withinM && dy <= VerticalReachM)
            {
                Stop();
                return NavResult.Arrived;
            }

            if (!ReferenceEquals(pursued, pursuit) || (hasAgent && agentBody != body))
            {
                ResetSteering(true, warning ? SideReset.Warning : SideReset.Target);
                pursued = pursuit;
            }
            Bind(body);
            float now = Time.time;
            if ((goal - lastGoal).sqrMagnitude > 25f)
            {
                // Somewhere new: plan it the careful way first.
                ResetSteering();
                lastGoal = goal;
                SetBold(body, false);
                // The path left was measured to the old goal. A stale 5 m to a pickup, read as the way to the
                // teleporter, could never be beaten (rounds 24 to 26, one false stuck event each).
                MeasureSoon();
                dropping = false;
                waitSince = -1f;
                unreachableSince = -1f;
                boostAt = -1f;
            }
            // A bold jump that fell short ends below the map, and the game puts the body back somewhere else.
            if ((bold || dropping || now < fallWatchUntil) && lastStep > 0f && now - lastStep < 0.5f && (foot - lastFoot).magnitude > TeleportM)
            {
                Vector3 aimedAt = now < fallWatchUntil ? fallGoal : goal;
                fallWatchUntil = -1f;
                falls.Fell(aimedAt.x, aimedAt.y, aimedAt.z);
                MeasureSoon();
                if (!falls.Allowed(goal.x, goal.y, goal.z)) SetBold(body, false);
            }
            lastStep = now;
            lastFoot = foot;
            Vector3 next = goal;
            bool reachable = true;
            bool routed = false;
            float jump = 0f;
            if (hasAgent)
            {
                agent.currentPosition = foot;
                agent.goalPosition = goal;
                var o = agent.output;
                if (o.nextPosition.HasValue) next = o.nextPosition.Value;
                reachable = o.targetReachable;
                routed = reachable && o.nextPosition.HasValue;
                jump = o.desiredJumpVelocity;
            }
            LastReachable = reachable;
            LastNext = next;
            // An enemy overhead with the path run out is as near as walking gets: it stands under it. Hopping
            // there would read as stuck, a give-up every six seconds. An enemy on a ledge still has path left. The
            // agent's goal is a tick old, so a moving enemy is a little off it: within 2 m is the goal.
            if (!fixedGoal && hasAgent && reachable && flat.magnitude <= withinM && (next - goal).sqrMagnitude < 4f)
            {
                Stop();
                return NavResult.Arrived;
            }
            // Only a goal that stays put is measured: nobody reads the path left to an enemy.
            if (fixedGoal) MeasurePath(body, foot, goal, now); else pathLeft = null;
            if (hasAgent && !reachable)
            {
                if (unreachableSince < 0f) unreachableSince = now;
                else if (!bold && falls.Allowed(goal.x, goal.y, goal.z) && now - unreachableSince > BoldAfterS)
                {
                    SetBold(body, true);
                    unreachableSince = -1f;
                }
            }
            else unreachableSince = -1f;
            Vector3 dir = next - foot;
            dir.y = 0f;
            if (dir.sqrMagnitude < 0.04f) { routed = false; dir = goal - foot; dir.y = 0f; }
            dir.Normalize();
            // A ledge just above the goal with no path down: step off it. A drop that ends below the map counts
            // as a fall for this goal, like a bold jump that fell short.
            dropping = hasAgent && !reachable && unreachableSince >= 0f && falls.Allowed(goal.x, goal.y, goal.z)
                && DropDown.Allowed(fixedGoal, LastHeightGap, flat.magnitude, now - unreachableSince);
            if (hasAgent && !reachable) dir = SafeLine(body, goal, dropping);
            var motor = body.characterMotor;
            bool grounded = motor == null || motor.isGrounded;
            Requested = dir;
            bool check = autopilot && LedgeGuard.CheckWalk(fixedGoal, routed, grounded, jump, dropping);
            bool follow = check && !warning && !fixedGoal && routed && pursuit;
            if (!follow || !GuardedPursuit)
                pursuitGuard.ResetRoute(warning ? SideReset.Warning : !grounded ? SideReset.Airborne :
                    jump > 0 ? SideReset.Jump : SideReset.Route);
            if (follow != GuardedPursuit) nextGuard = 0;
            GuardedPursuit = follow;
            KeptSide = false;
            bool refresh = false;
            if (check)
            {
                var velocity = motor ? motor.velocity : Vector3.zero;
                // Bound the cost on long pursuits. A turn, a shove or a route transition
                // cancels the short reuse interval. Never replay a previous clear input.
                // Never reuse a corrected pursuit step without fresh ground and velocity probes.
                if ((follow && Correction != EdgeAction.Clear) || now >= nextGuard ||
                    Fallback == routed || (dir - checkedDir).sqrMagnitude > .01f
                    || (velocity - checkedVelocity).sqrMagnitude > 1f)
                {
                    checkedDir = dir;
                    checkedVelocity = velocity;
                    Correction = guard.Check(body, flat, velocity, grounded, ref dir, follow ? pursuitGuard : null, next);
                    KeptSide = follow && pursuitGuard.KeptSide;
                    if (follow && pursuitGuard.WaypointChanged) ReportWaypoint(foot, next);
                    if (follow && pursuitGuard.PickedSide) ReportSide(foot, Requested, dir);
                    refresh = follow && pursuitGuard.Replan;
                    nextGuard = now + .10f;
                }
                else if (Correction != EdgeAction.Clear) dir = lastDir;
            }
            else
            {
                nextGuard = 0;
                Correction = EdgeAction.Clear;
            }
            PlannedDrop = dropping;
            Fallback = !routed;
            lastDir = dir;
            aheadBody = body;
            VirtualInput.SetMoveWorld(new V3(dir.x, 0, dir.z));

            bool far = flat.magnitude > SprintBeyondM && Correction == EdgeAction.Clear && !(check && Fallback);
            if (far != sprinting)
            {
                if (far) VirtualInput.Buttons.Hold(Btn.Sprint); else VirtualInput.Buttons.Release(Btn.Sprint);
                sprinting = far;
            }
            lastGrounded = grounded;
            if (jump > 0f && grounded && !VirtualInput.Buttons.Pending(Btn.Jump))
            {
                // A link the jump alone doesn't clear: the utility skill in the air carries it further, so
                // it stands at the edge until that skill is ready.
                bool boost = JumpLink.NeedsBoost(jump, body.jumpPower);
                var util = body.skillLocator != null ? body.skillLocator.utility : null;
                if (waitSince < 0f) waitSince = now;
                if (JumpLink.Wait(boost, util != null, util != null && util.IsReady(), now - waitSince))
                {
                    lastDir = Vector3.zero;
                    VirtualInput.SetMoveWorld(new V3(0, 0, 0));
                    stuck.Reset();
                    return NavResult.Moving;
                }
                waitSince = -1f;
                VirtualInput.Buttons.Tap(Btn.Jump);
                if (boost) boostAt = now + BoostAfterS;
            }
            else if (jump <= 0f) waitSince = -1f;
            if (boostAt > 0f && now >= boostAt)
            {
                boostAt = -1f;
                var skills = body.skillLocator;
                if (!grounded && skills != null && skills.utility != null && skills.utility.IsReady() && !VirtualInput.Buttons.Pending(Btn.Utility))
                    VirtualInput.Buttons.Tap(Btn.Utility);
            }

            if (refresh)
            {
                // The current frame still uses the freshly checked correction, never a
                // jump or an unguarded straight line while the new route is pending.
                var anchor = pursuitGuard.Anchor;
                ReportRefresh(foot, new Vector3((float)anchor.X, (float)anchor.Y, (float)anchor.Z), pursuitGuard.Gain);
                Replan(body);
                return NavResult.Moving;
            }
            if (stuck.Update(foot.x, foot.y, foot.z, now))
            {
                // With a path in hand and no ground made, the path follower may be on the wrong stretch of it.
                if (hasAgent && reachable) Replan(body);
                else if (hasAgent) agent.InvalidatePath();
                if (grounded && Correction == EdgeAction.Clear && !VirtualInput.Buttons.Pending(Btn.Jump))
                    VirtualInput.Buttons.Tap(Btn.Jump);
                // At a ledge over the goal it waits for the drop: giving up there, and starting over, would
                // set the wait back to nought every time.
                bool dropToCome = hasAgent && !reachable && !dropping && falls.Allowed(goal.x, goal.y, goal.z)
                    && DropDown.Awaited(fixedGoal, LastHeightGap, flat.magnitude);
                if (stuck.InARow >= GiveUpAfter && dropToCome) stuck.Reset();
                else if (stuck.InARow >= GiveUpAfter)
                {
                    // The next try starts with a new agent: the same one would do the same thing again.
                    Refresh();
                    return reachable ? NavResult.Stuck : NavResult.NoPath;
                }
            }
            return NavResult.Moving;
        }

        /// <summary>The straight line toward goal, turned back at a cliff edge. Round 2 of the two-stage run died
        /// here: 400 m from a teleporter with no path, the plain line walked off the same ledge 25 times.</summary>
        Vector3 SafeLine(CharacterBody body, Vector3 goal, bool mayDrop)
        {
            float now = Time.time;
            if (localBody != body) { localBody = body; local.SetBody(body); localPlanned = 0f; }
            if (now - localPlanned >= LocalPlanEveryS)
            {
                float dt = localPlanned > 0f ? Mathf.Clamp(now - localPlanned, 0.02f, 0.5f) : LocalPlanEveryS;
                localPlanned = now;
                local.targetPosition = goal;
                local.allowWalkOffCliff = mayDrop;
                local.Update(dt);
                Vector3 mv = local.moveVector;
                mv.y = 0f;
                localMove = float.IsNaN(mv.x) || float.IsNaN(mv.z) ? Vector3.zero : mv;
            }
            return localMove;
        }

        static void ReportRefresh(Vector3 foot, Vector3 waypoint, double gain)
        {
            Events.Emit("autopilot.pursuitReplan", w =>
            {
                w.Name("pos"); EventHooks.Vec(w, foot);
                w.Name("waypoint"); EventHooks.Vec(w, waypoint);
                w.Name("gain"); w.Value(Math.Round(gain, 2));
            });
        }

        void ReportWaypoint(Vector3 foot, Vector3 waypoint)
        {
            var old = pursuitGuard.PreviousWaypoint;
            Events.Emit("autopilot.pursuitWaypoint", w =>
            {
                w.Name("pos"); EventHooks.Vec(w, foot);
                w.Name("anchor"); EventHooks.Vec(w, new Vector3((float)old.X, (float)old.Y, (float)old.Z));
                w.Name("waypoint"); EventHooks.Vec(w, waypoint);
                w.Name("gain"); w.Value(Math.Round(pursuitGuard.PreviousGain, 2));
                w.Name("continued"); w.Value(pursuitGuard.Continued);
                w.Name("keptSide"); w.Value(pursuitGuard.KeptSide);
                w.Name("correction"); w.Value(Correction.ToString());
            });
        }

        void ReportSide(Vector3 foot, Vector3 request, Vector3 output)
        {
            Events.Emit("autopilot.pursuitTurn", w =>
            {
                w.Name("pos"); EventHooks.Vec(w, foot);
                w.Name("requested"); EventHooks.Vec(w, request);
                w.Name("intent"); EventHooks.Vec(w, output);
                w.Name("side"); w.Value(pursuitGuard.Side);
                w.Name("reason"); w.Value(pursuitGuard.Reason.ToString());
                if (pursuitGuard.PreviousSafe.HasValue)
                {
                    w.Name("previousSafe"); w.Value(pursuitGuard.PreviousSafe.Value);
                }
            });
        }

        void ResetSteering(bool end = false, SideReset why = SideReset.Route)
        {
            nextGuard = 0;
            if (end)
            {
                pursuitGuard.End(why);
                pursued = null;
            }
            else pursuitGuard.ResetRoute(why);
        }

        /// <summary>No move and no sprint, and the stuck count starts over: standing still on purpose isn't being
        /// stuck. The agent is kept for the next step.</summary>
        public void Stop()
        {
            ResetSteering(true, SideReset.End);
            GuardedPursuit = KeptSide = false;
            Requested = lastDir = Vector3.zero;
            Fallback = PlannedDrop = false;
            Correction = EdgeAction.Clear;
            stuck.Reset();
            VirtualInput.SetMoveWorld(new V3(0, 0, 0));
            if (sprinting) VirtualInput.Buttons.Release(Btn.Sprint);
            sprinting = false;
            boostAt = -1f;
            waitSince = -1f;
        }

        void Bind(CharacterBody body)
        {
            if (hasAgent && agentBody == body) return;
            // No ground graph for this body: walk the straight line, and don't ask again every frame.
            if (!hasAgent && noAgentFor == body) return;
            Return();
            bool asked = false;
            try
            {
                BaseAI.nodeGraphNavigationSystem.RequestAgent(ref agent);
                asked = true;
                agent.ConfigureFromBody(body);
                // The walker sprints on long legs, so paths are planned at sprint speed: a jump link that is
                // too far at a walk is in reach at a run. At walking speed Aphelian Sanctuary's teleporter
                // had no path from most of the map.
                agent.maxWalkSpeed = body.moveSpeed * body.sprintingSpeedMultiplier;
                agent.enabled = true;
                bold = false;
                unreachableSince = -1f;
                hasAgent = true;
                agentBody = body;
            }
            catch (Exception)
            {
                if (asked) { try { BaseAI.nodeGraphNavigationSystem.ReturnAgent(ref agent); } catch (Exception) { } }
                hasAgent = false;
                agentBody = null;
                noAgentFor = body;
            }
        }

        void Return()
        {
            if (!hasAgent) return;
            hasAgent = false;
            agentBody = null;
            try { BaseAI.nodeGraphNavigationSystem.ReturnAgent(ref agent); } catch (Exception) { }
        }

        /// <summary>Stops and gives the agent back: the body is gone or the stage is changing.</summary>
        public void Release(bool letGo = true)
        {
            if (letGo) Stop(); else ResetSteering(true);
            Return();
            localBody = null;
            local.SetBody(null);
            noAgentFor = null;
            falls.Clear();
            dropping = false;
            waitSince = -1f;
            pathLeft = null;
            fallWatchUntil = -1f;
            LastNext = Vector3.zero;
        }

        public void Dispose() { Release(); }
    }
}
