using System;
using System.Collections.Generic;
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
        bool sprinting, walking;
        public int WalkStops { get; private set; }
        public int PathResets { get; private set; }
        /// <summary>What threw the last path away, for autopilot.walk.</summary>
        public PathReset LastReset { get; private set; }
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
        int lastFrame = -1;
        Vector3 lastGoal, lastFoot, lastDir;
        CharacterBody aheadBody;
        float waitSince = -1f;
        bool dropping;
        const float FallWatchS = 8f;
        float fallWatchUntil = -1f;
        Vector3 fallGoal;
        bool lastGrounded = true;
        readonly LinkFlight flight = new LinkFlight();
        readonly SlideProbe slide = new SlideProbe();

        public Goal LandingGoal(CharacterBody body, Goal wanted, bool idle, Danger danger, float now)
        {
            if (!flight.Active) return wanted;
            if (!body || body != agentBody || !body.characterMotor)
            {
                flight.Reset();
                return wanted;
            }
            var goal = flight.Update(body, wanted, idle, danger, now, out bool replan);
            // The follower may have advanced along a different stretch of the
            // path. Let the next owner plan from the actual touchdown.
            if (replan) Refresh();
            return goal;
        }

        readonly GroundProbe guard = new GroundProbe();
        readonly PathStart start = new PathStart();
        WaypointHeight height;
        bool guarded;
        PathEnd pathEnd;
        readonly ShelfProbe contour = new ShelfProbe();
        float nextGuard;
        Vector3 checkedDir, checkedVelocity;
        Vector3? checkedWaypoint;
        public Vector3 LastMove => lastDir;
        public Vector3 Requested { get; private set; }
        public EdgeAction Correction { get; private set; }
        public bool Fallback { get; private set; }
        /// <summary>The last step followed a path that hadn't run out. Past the end of one the agent still says
        /// reachable and gives the goal as the next point, so the walker heads straight for it.</summary>
        public bool OnPath { get; private set; }
        /// Walking to a start round a wall, which can lead away from the goal for a while.
        public bool Joining { get; private set; }
        public bool PlannedDrop { get; private set; }
        public bool ShootingOnRoute { get; private set; }
        public float WalkJumpAt { get; private set; } = -1;
        public bool LinkJump { get; private set; }
        public Vector3? LinkEnd { get; private set; }
        public Vector3? Waypoint { get; private set; }
        public Vector3? DropLanding { get; private set; }

        // How much walking is left to the goal, along the path. The straight-line distance says nothing on a
        // winding map: the way to Aphelian Sanctuary's teleporter leads away from it for a minute.
        const float PathLeftEveryS = 2f, PathLeftFreshS = 6f, PathLeftSoonS = 0.5f;
        float pathLeftAt = -100f;
        double? pathLeft;
        bool pathLeftPending;

        /// <summary>True in the half second between a change (goal, jump limit, a fall) and the next measuring:
        /// no path left is known then, which is not the same as there being no path.</summary>
        public bool PathLeftPending { get { return pathLeftPending; } }
        public bool CurrentReading(Vector3 goal) => !pathLeftPending &&
            (goal - lastGoal).sqrMagnitude <= 25f && Time.time - pathLeftAt <= PathLeftFreshS;

        /// <summary>Metres of path left to goal, when the walker is on its way there and has a path; else null.</summary>
        public double? PathLeftTo(Vector3 goal)
        {
            if (!CurrentReading(goal)) return null;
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
        double? PathLength(CharacterBody body, Vector3 from, Vector3 to, float jumpHeight, List<V3> points = null)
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
                    points?.Add(new V3(at.x, at.y, at.z));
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
        void Replan(CharacterBody body, PathReset why = PathReset.OldPath)
        {
            bool wasBold = bold;
            float since = unreachableSince;
            Return(why);
            Bind(body);
            unreachableSince = since;
            if (!hasAgent) { bold = false; return; }
            if (!wasBold) return;
            bold = true;
            agent.maxJumpHeight = Mathf.Max(body.maxJumpHeight, BoldJumpM);
        }

        // A new agent has no goal, and the game waits up to 2 s before it asks for a path again.
        void TellGoal(Vector3 foot, Vector3 goal)
        {
            if (!hasAgent) return;
            agent.currentPosition = foot;
            agent.goalPosition = goal;
        }

        static Vector3 Place(V3 p) => new Vector3((float)p.X, (float)p.Y, (float)p.Z);

        // Stuck in a guarded walk: give up the start it was walking to, and look for another when no clear way is ahead.
        bool Rejoin(CharacterBody body, Vector3 foot, Vector3 goal, Vector3 next, bool joining, bool ended, bool routed, float jump, float now)
        {
            if (!hasAgent) return false;
            if (joining) { TellStart("failed", foot, null, start.Target); start.Fail(); }
            else if (PathStart.WayAhead(routed, ended, jump > 0)
                || (routed && ShelfProbe.WayUp(foot, next, agent.maxSlopeAngle))) return false;
            return FindStart(body, foot, goal, next, now);
        }

        bool FindStart(CharacterBody body, Vector3 foot, Vector3 goal, Vector3 blocked, float now)
        {
            if (!hasAgent || start.Spent) return false;
            var graph = GroundGraph();
            if (!graph) return false;
            var nodes = new List<V3>();
            foreach (var index in graph.FindNodesInRange(foot, 0f, (float)PathStart.RangeM, (HullMask)(1 << (int)body.hullClassification)))
                if (graph.GetNodePosition(index, out Vector3 at)) nodes.Add(new V3(at.x, at.y, at.z));
            float slope = agent.maxSlopeAngle, height = agent.maxJumpHeight;
            var feet = new V3(foot.x, foot.y, foot.z);
            Vector3 eye = Place(PathStart.Back(feet, new V3(blocked.x, blocked.y, blocked.z)));
            if (ShelfProbe.WayUp(foot, eye, slope, out float ground)) eye.y = ground; else eye = foot;
            bool found = start.Choose(feet, nodes, to => ShelfProbe.WayUp(eye, Place(to), slope), from =>
            {
                var points = new List<V3>();
                if (PathLength(body, Place(from), goal, height, points) == null) return null;
                points.Add(new V3(goal.x, goal.y, goal.z));
                return points;
            }, now);
            TellStart(found ? "found" : "none", foot, blocked, start.Target);
            return found;
        }

        void TellStart(string phase, Vector3 foot, Vector3? blocked, V3? at) => Events.Emit("autopilot.pathStart", w =>
        {
            w.Name("phase"); w.Value(phase);
            w.Name("pos"); EventHooks.Vec(w, foot);
            if (blocked.HasValue) { w.Name("blocked"); EventHooks.Vec(w, blocked.Value); }
            if (at.HasValue) { w.Name("start"); EventHooks.Vec(w, Place(at.Value)); }
            w.Name("walkM"); w.Value(Math.Round(start.WalkM, 2));
            w.Name("pathM"); w.Value(Math.Round(start.PathM, 2));
            w.Name("nodes"); w.Value(start.Nodes);
            w.Name("walkable"); w.Value(start.Walkable);
        });

        void ReplanFloor(CharacterBody body, Vector3 foot, Vector3 goal, Vector3 rejected)
        {
            contour.Rejected = rejected;
            float limit = agent.maxJumpHeight, slope = agent.maxSlopeAngle;
            Events.Emit("autopilot.waypointRejected", w =>
            {
                w.Name("pos"); EventHooks.Vec(w, foot);
                w.Name("waypoint"); EventHooks.Vec(w, rejected);
                w.Name("rise"); w.Value(Math.Round(rejected.y - foot.y, 2));
                w.Name("jumpLimit"); w.Value(Math.Round(limit, 2));
                w.Name("slope"); w.Value(Math.Round(slope, 2));
            });
            Replan(body, PathReset.WrongFloor);
            if (hasAgent)
            {
                agent.currentPosition = foot;
                agent.goalPosition = goal;
            }
            localPlanned = nextGuard = 0f;
            MeasureSoon();
        }

        void SetBold(CharacterBody body, bool on, PathReset why = PathReset.Bold)
        {
            if (bold == on) return;
            bold = on;
            MeasureSoon();
            if (!hasAgent) return;
            agent.maxJumpHeight = on ? Mathf.Max(body.maxJumpHeight, BoldJumpM) : body.maxJumpHeight;
            agent.InvalidatePath();
            CountReset(why);
        }

        void CountReset(PathReset why)
        {
            PathResets++;
            LastReset = why;
        }

        /// <summary>How many times the walk has been stuck since it last moved on.</summary>
        public int Stucks { get { return stuck.InARow; } }

        /// <summary>For autopilot.stuck: whether a navigation agent is bound, and what it last said.</summary>
        public bool HasAgent { get { return hasAgent; } }
        public bool LastReachable { get; private set; }
        public float LastHeightGap { get; private set; }
        /// <summary>Where the last step headed: the agent's next waypoint, or the goal when it gave none.</summary>
        public Vector3 LastNext { get; private set; }
        /// <summary>For autopilot.walk: whether the last step refused the waypoint as another floor's, and the jump
        /// speed the agent asked for (0: none).</summary>
        public bool WrongFloor { get; private set; }
        public float JumpAsked { get; private set; }

        /// <summary>Gives the agent back, so the next step asks for a new one and plans from where the body is.
        /// After a give-up nothing the old agent held is kept (see Replan for what it holds). The falls are:
        /// they are about the map, not the agent.</summary>
        public void Refresh(PathReset why = PathReset.Other)
        {
            // A bold jump or a drop that is in the air now may still end below the map: that fall is counted.
            if ((bold || dropping) && !lastGrounded) { fallWatchUntil = Time.time + FallWatchS; fallGoal = lastGoal; }
            flight.Reset();
            Return(why);
            noAgentFor = null;
            stuck.Reset();
            dropping = false;
            waitSince = -1f;
            boostAt = -1f;
            unreachableSince = -1f;
            MeasureSoon();
        }

        /// <summary>One frame of walking toward goal. Arrived within withinM metres (level distance, and no more than
        /// a jump apart in height) stops the body. Stuck and NoPath come after four stuck windows in a row.
        /// guardChase: check the ground of a moving goal too, from where the path to it runs out, and never go bold.
        /// freshPath: after a pause walk on a new path, not on the one from before it.</summary>
        public NavResult Step(CharacterBody body, Vector3 goal, double withinM, bool fixedGoal = true,
            bool idleTeleporter = false, bool autopilot = false, bool allowSlide = false, bool shootOnRoute = false,
            bool saving = false, bool guardChase = false, bool freshPath = false)
        {
            ShootingOnRoute = false;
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

            Bind(body);
            float now = Time.time;
            if (guardChase != guarded) start.Reset();
            // A chase refuses by its own rule, so neither kind of walk starts with the other's refusal.
            if (guardChase != guarded) { guarded = guardChase; height = default; }
            if ((goal - lastGoal).sqrMagnitude > 25f || (guardChase && bold))
            {
                // Somewhere new: plan it the careful way first. A boss that moves changes nothing about the floor
                // overhead, so a chase keeps its refusal.
                if (!guardChase) height = default;
                contour.Reset();
                nextGuard = 0;
                lastGoal = goal;
                SetBold(body, false, PathReset.GoalMoved);
                // The path left was measured to the old goal. A stale 5 m to a pickup, read as the way to the
                // teleporter, could never be beaten (rounds 24 to 26, one false stuck event each).
                MeasureSoon();
                dropping = false;
                waitSince = -1f;
                unreachableSince = -1f;
                boostAt = -1f;
            }
            if (PathEnd.Old(freshPath, Time.frameCount - lastFrame, now - lastStep, (foot - lastFoot).magnitude))
            {
                Replan(body);
                if (guardChase) height = default;
                start.Reset();
                // The pause is no time without a path. Counted as such, it could step off a ledge at once.
                unreachableSince = -1f;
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
            lastFrame = Time.frameCount;
            lastFoot = foot;
            Vector3 next = goal;
            var motor = body.characterMotor;
            bool grounded = motor == null || motor.isGrounded;
            if (flight.Steering)
            {
                Requested = lastDir = flight.Heading(foot, motor.velocity, now);
                walking = true;
                VirtualInput.SetMoveWorld(new V3(lastDir.x, 0, lastDir.z));
                lastGrounded = false;
                return NavResult.Moving;
            }
            if (motor && hasAgent && autopilot && slide.Step(body, foot, agent.maxSlopeAngle, now,
                fixedGoal && idleTeleporter && allowSlide, flight.Active || boostAt >= 0 || now - WalkJumpAt < 2,
                dropping, out var back, out var tap))
            {
                if (tap)
                {
                    VirtualInput.Buttons.Tap(Btn.Jump);
                    WalkJumpAt = now;
                    LinkJump = false;
                    LinkEnd = null;
                }
                if (sprinting) VirtualInput.Buttons.Release(Btn.Sprint);
                sprinting = false;
                nextGuard = 0;
                Correction = EdgeAction.Clear;
                Waypoint = DropLanding = null;
                Fallback = PlannedDrop = OnPath = false;
                Joining = false;
                aheadBody = body;
                Requested = lastDir = back;
                walking = true;
                VirtualInput.SetMoveWorld(new V3(back.x, 0, back.z));
                lastGrounded = false;
                return NavResult.Moving;
            }
            bool reachable = true;
            bool routed = false;
            bool wrongFloor = false;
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
            // The agent's own answer, before a refusal puts the goal in its place.
            bool ended = pathEnd.Note(new V3(goal.x, goal.y, goal.z), new V3(next.x, next.y, next.z));
            // On its way round a wall: that comes before the path, whose first point is behind the wall.
            bool joining = false;
            if (guardChase && hasAgent)
            {
                var at = start.Target;
                switch (start.Update(new V3(foot.x, foot.y, foot.z), now))
                {
                    case PathStart.Step.Going: joining = true; routed = false; jump = 0f; break;
                    case PathStart.Step.Failed: TellStart("failed", foot, null, at); break;
                    case PathStart.Step.Arrived:
                        TellStart("arrived", foot, null, at);
                        Replan(body, PathReset.Other); TellGoal(foot, goal);
                        routed = reachable = false; next = goal; jump = 0f;   // the old path's point is stale
                        break;
                }
            }
            if (hasAgent && autopilot && (fixedGoal || guardChase))
            {
                Vector3 offset = next - foot;
                if (fixedGoal)
                {
                    // Walking sideways makes even the upper floor pass the
                    // slope calculation eventually. Look for the missing ramp.
                    bool ramp = !idleTeleporter || !routed || !grounded ||
                        !height.NeedsRamp(offset.y, agent.maxJumpHeight) ||
                        ShelfProbe.Ramp(foot, next, agent.maxJumpHeight, agent.maxSlopeAngle);
                    wrongFloor = height.Reject(routed, grounded, offset.x, offset.y, offset.z,
                        agent.maxJumpHeight, agent.maxSlopeAngle, ramp);
                }
                // Past the end of the path the point is the enemy itself, which may well be overhead.
                else wrongFloor = !(routed && ended) && height.RejectChase(routed, grounded, offset.x, offset.y, offset.z,
                    jump > 0, agent.maxJumpHeight, agent.maxSlopeAngle,
                    routed && grounded && height.Look(now) && ShelfProbe.WayUp(foot, next, agent.maxSlopeAngle), now);
                if (wrongFloor)
                {
                    // Do not flatten an upper-floor waypoint into a sprint across
                    // the rim. Use the same guarded walk as a missing route.
                    if (grounded && routed && height.Replan(now)) ReplanFloor(body, foot, goal, next);
                    reachable = routed = false;
                    next = goal;
                    jump = 0;
                    boostAt = -1f;
                }
            }
            if (guardChase && !joining && grounded && routed && jump <= 0 && !ended &&
                start.Look(new V3(next.x, next.y, next.z), now) && !ShelfProbe.WayUp(foot, next, agent.maxSlopeAngle))
                joining = FindStart(body, foot, goal, next, now);
            // What the way to the start leads round: a start that fails is given up for another way round the same thing.
            var ahead = next;
            if (joining)
            {
                next = Place(start.Target.Value);
                reachable = true;
                routed = wrongFloor = false;
                jump = 0;
                boostAt = -1f;
            }
            LastReachable = reachable;
            LastNext = next;
            WrongFloor = wrongFloor;
            JumpAsked = jump;
            // An enemy overhead with the path run out is as near as walking gets: it stands under it. Hopping
            // there would read as stuck, a give-up every six seconds. An enemy on a ledge still has path left. The
            // agent's goal is a tick old, so a moving enemy is a little off it: within 2 m is the goal.
            if (!fixedGoal && hasAgent && reachable && flat.magnitude <= withinM && (next - goal).sqrMagnitude < 4f)
            {
                Stop();
                return NavResult.Arrived;
            }
            // Only a goal that stays put is measured: nobody reads the path left to an enemy.
            if (fixedGoal && !wrongFloor) MeasurePath(body, foot, goal, now); else pathLeft = null;
            if (hasAgent && !reachable)
            {
                if (unreachableSince < 0f) unreachableSince = now;
                // A guarded walk was measured on the careful route. Without one it ends, as "no path".
                else if (!guardChase && !bold && falls.Allowed(goal.x, goal.y, goal.z) && now - unreachableSince > BoldAfterS)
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
            bool shelf = fixedGoal && idleTeleporter && hasAgent && !reachable && bold && unreachableSince >= 0f
                && falls.Allowed(goal.x, goal.y, goal.z) && !pathLeft.HasValue && CurrentReading(goal);
            bool crossing = LowerRoad(body, foot, goal, flat, now, shelf, idleTeleporter);
            dropping |= crossing;
            bool rejected = wrongFloor && height.Repeated;
            bool traverse = autopilot && fixedGoal && hasAgent && idleTeleporter && !dropping &&
                LastHeightGap > agent.maxJumpHeight && (rejected ||
                    (wrongFloor && contour.Ascending) ||
                    (!wrongFloor && jump <= 0 && unreachableSince >= 0 &&
                        ShelfRoute.SeekClimb(LastHeightGap, agent.maxJumpHeight, now - unreachableSince,
                            reachable || pathLeft.HasValue)));
            if (!traverse) contour.Reset();
            if (crossing) dir = verifiedHeading;
            else if (traverse && grounded && contour.TryStep(foot, flat, agent.maxSlopeAngle, now, !rejected, out var side))
                dir = side;
            else if (hasAgent && !reachable) dir = SafeLine(body, goal, dropping);
            Requested = dir;
            bool onPath = routed && !ended;
            bool check = autopilot && (LedgeGuard.CheckWalk(fixedGoal, routed, grounded, jump, dropping) ||
                LedgeGuard.CheckChaseEnd(guardChase, onPath, grounded, jump, dropping));
            bool approach = autopilot && RouteGuard.Check(fixedGoal, idleTeleporter, routed, grounded, jump,
                dropping, saving ? foot.y - next.y : 0);
            if (check || approach)
            {
                var velocity = motor ? motor.velocity : Vector3.zero;
                // SaveUp can get the distant chest itself as the first waypoint
                // after a pickup. Its height says nothing about the next few metres.
                Vector3? node = approach && idleTeleporter ? next : (Vector3?)null;
                // A different waypoint can change the safe landing height even
                // if the heading hasn't changed. Recheck a turn or shove too.
                if (now >= nextGuard || checkedWaypoint != node || (dir - checkedDir).sqrMagnitude > .01f
                    || LedgeGuard.Recheck(checkedVelocity.x, checkedVelocity.z, velocity.x, velocity.z))
                {
                    checkedDir = dir;
                    checkedVelocity = velocity;
                    checkedWaypoint = node;
                    Correction = guard.Check(body, flat, velocity, grounded, ref dir, waypoint: node);
                    nextGuard = now + .10f;
                }
                else if (Correction != EdgeAction.Clear) dir = lastDir;
                if (traverse && contour.AfterGuard(foot, dir, Correction))
                {
                    dir = Vector3.zero;
                    Correction = EdgeAction.Stop;
                }
            }
            else
            {
                nextGuard = 0;
                Correction = EdgeAction.Clear;
            }
            PlannedDrop = dropping;
            Fallback = !routed;
            OnPath = onPath;
            Joining = joining;
            Waypoint = routed ? next : (Vector3?)null;
            DropLanding = crossing ? verifiedLanding : (Vector3?)null;
            lastDir = dir;
            aheadBody = body;
            walking = true;
            VirtualInput.SetMoveWorld(new V3(dir.x, 0, dir.z));

            // Preserve the sprint and forward aim for links, drops and uncertain footing.
            ShootingOnRoute = shootOnRoute && grounded && routed && !bold && !wrongFloor && !dropping &&
                jump <= 0 && !flight.Active && Correction == EdgeAction.Clear;
            // Off the path, or past its end, a guarded walk's ledge checks wait for the ground, so it falls at a walk.
            bool blindFall = guarded && !grounded && !onPath;
            bool far = !ShootingOnRoute && flat.magnitude > SprintBeyondM && !check && !blindFall &&
                Correction == EdgeAction.Clear;
            if (far != sprinting)
            {
                if (far) VirtualInput.Buttons.Hold(Btn.Sprint); else VirtualInput.Buttons.Release(Btn.Sprint);
                sprinting = far;
            }
            lastGrounded = grounded;
            if (!crossing && !flight.Active && jump > 0f && grounded && !VirtualInput.Buttons.Pending(Btn.Jump))
            {
                // Prefer a short, reachable air jump over a utility dash. On longer
                // links the walker still waits for its usual boost.
                bool boost = JumpLink.NeedsBoost(jump, body.jumpPower);
                JumpLanding prediction = default;
                if (autopilot && idleTeleporter && fixedGoal && routed && !dropping && motor)
                {
                    Vector3 offset = next - foot;
                    prediction = JumpLanding.Predict(offset.y, new Vector2(offset.x, offset.z).magnitude,
                        body.jumpPower, body.maxJumpHeight, agent.maxWalkSpeed,
                        boost && body.maxJumpCount > 1 && motor.jumpCount == 0);
                    if (prediction.Extra) boost = false;
                }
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
                WalkJumpAt = now;
                LinkJump = true;
                LinkEnd = Waypoint;
                boostAt = boost ? now + BoostAfterS : -1f;
                if (!boost && prediction.Reachable) flight.Begin(prediction, next, foot, now);
            }
            else if (jump <= 0f) waitSince = -1f;
            if (boostAt > 0f && now >= boostAt)
            {
                boostAt = -1f;
                var skills = body.skillLocator;
                if (!grounded && skills != null && skills.utility != null && skills.utility.IsReady() && !VirtualInput.Buttons.Pending(Btn.Utility))
                    VirtualInput.Buttons.Tap(Btn.Utility);
            }

            if (stuck.Update(foot.x, foot.y, foot.z, now))
            {
                // With a path in hand and no ground made, the path follower may be on the wrong stretch of it.
                bool rejoined = guardChase && grounded && Rejoin(body, foot, goal, ahead, joining, ended, routed, jump, now);
                if (!rejoined && hasAgent && reachable) { Replan(body, PathReset.Stuck); if (guardChase) TellGoal(foot, goal); }
                else if (!rejoined && hasAgent && !wrongFloor) { agent.InvalidatePath(); CountReset(PathReset.Stuck); }
                if (!rejoined && (!wrongFloor || guardChase) && grounded && !VirtualInput.Buttons.Pending(Btn.Jump))
                {
                    if (guard.CanUnstick(body, check, Correction, dir))
                    {
                        VirtualInput.Buttons.Tap(Btn.Jump);
                        WalkJumpAt = now;
                        LinkJump = false;
                        LinkEnd = null;
                    }
                    else if (check && Correction == EdgeAction.Clear)
                    {
                        Events.Emit("autopilot.hopBlocked", w =>
                        {
                            w.Name("pos"); EventHooks.Vec(w, foot);
                            w.Name("intent"); EventHooks.Vec(w, dir);
                        });
                    }
                }
                // At a ledge over the goal it waits for the drop: giving up there, and starting over, would
                // set the wait back to nought every time.
                bool dropToCome = hasAgent && !reachable && !dropping && falls.Allowed(goal.x, goal.y, goal.z)
                    && (DropDown.Awaited(fixedGoal, LastHeightGap, flat.magnitude)
                        || (shelf && OnPlains() && now - unreachableSince < DropDown.AfterS));
                if (stuck.InARow >= GiveUpAfter && (dropToCome || rejoined)) stuck.Reset();
                else if (stuck.InARow >= GiveUpAfter)
                {
                    // The next try starts with a new agent: the same one would do the same thing again.
                    Refresh(PathReset.GaveUp);
                    return reachable ? NavResult.Stuck : NavResult.NoPath;
                }
            }
            return NavResult.Moving;
        }

        float nextProbe, verifiedUntil;
        Vector3 verifiedFoot, verifiedGoal, verifiedHeading, verifiedLanding;
        bool leftShelf;

        static bool OnPlains() => UnityEngine.SceneManagement.SceneManager.GetActiveScene().name == "golemplains";

        // A disconnected upper shelf can have a lower road directly ahead even when the teleporter itself
        // is higher. Require solid ground across the direction of travel and a real route from that ground.
        bool LowerRoad(CharacterBody body, Vector3 foot, Vector3 goal, Vector3 flat, float now, bool shelf, bool idle)
        {
            if (!shelf && verifiedUntil <= 0f) return false;
            var motor = body.characterMotor;
            if (idle && goal == verifiedGoal && now < verifiedUntil && motor)
            {
                // Keep the measured heading in the air, instead of turning back at the cliff.
                if (!motor.isGrounded) { leftShelf = true; return true; }
                if (!leftShelf && shelf && (foot - verifiedFoot).sqrMagnitude < 25f) return true;
            }
            verifiedUntil = 0f;
            if (!shelf || now < nextProbe || !OnPlains() || !body.healthComponent ||
                !DropDown.CheckLanding(idle, motor && motor.isGrounded, body.healthComponent.combinedHealthFraction,
                    flat.magnitude, now - unreachableSince, agent.maxWalkSpeed)) return false;
            nextProbe = now + 0.25f;
            var forward = flat.normalized;
            var side = Vector3.Cross(Vector3.up, forward) * 2f;
            int mask = LayerIndex.world.mask;
            float lo = float.PositiveInfinity, hi = float.NegativeInfinity, normal = 1f;
            Vector3 landing = default;
            for (int d = 6; d <= 22; d += 4)
            {
                var ahead = foot + Vector3.up + forward * d;
                if (Physics.Linecast(foot + Vector3.up, ahead, mask, QueryTriggerInteraction.Ignore)) return false;
                for (int i = -1; i <= 1; i++)
                {
                    if (!Physics.Raycast(ahead + side * i, Vector3.down, out var hit, (float)DropDown.MaxLandingDropM + 1,
                        mask, QueryTriggerInteraction.Ignore)) return false;
                    normal = Mathf.Min(normal, hit.normal.y);
                    lo = Mathf.Min(lo, hit.point.y);
                    hi = Mathf.Max(hi, hit.point.y);
                    if (normal < .8f || hi - lo > 3f) return false;
                    if (d == 14 && i == 0) landing = hit.point;
                }
            }
            if (foot.y - hi < DropDown.MinM) return false;
            var onward = PathLength(body, landing, goal, body.maxJumpHeight);
            if (!DropDown.Landing(foot.y - lo, normal, hi - lo, onward)) return false;
            verifiedFoot = foot;
            verifiedLanding = landing;
            verifiedGoal = goal;
            verifiedHeading = forward;
            verifiedUntil = now + 2f;
            leftShelf = false;
            fallGoal = goal;
            fallWatchUntil = now + FallWatchS;
            Events.Emit("autopilot.landing", w =>
            {
                w.Name("from"); EventHooks.Vec(w, foot);
                w.Name("landing"); EventHooks.Vec(w, landing);
                w.Name("pathLeft"); w.Value(Math.Round(onward.Value));
            });
            return true;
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

        /// <summary>No move and no sprint, and the stuck count starts over: standing still on purpose isn't being
        /// stuck. The agent is kept for the next step.</summary>
        public void Stop()
        {
            if (walking) WalkStops++;
            walking = false;
            flight.Reset();
            slide.Reset();
            contour.Reset();
            start.Reset();
            verifiedUntil = 0f;
            nextGuard = 0;
            Requested = lastDir = Vector3.zero;
            Fallback = PlannedDrop = OnPath = false;
            Joining = false;
            Waypoint = DropLanding = null;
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

        void Return(PathReset why = PathReset.Other)
        {
            if (!hasAgent) return;
            CountReset(why);
            hasAgent = false;
            agentBody = null;
            try { BaseAI.nodeGraphNavigationSystem.ReturnAgent(ref agent); } catch (Exception) { }
        }

        public void BeginStage(float now)
        {
            Release();
            stuck.BeginStage(now);
        }

        /// <summary>Stops and gives the agent back: the body is gone or the stage is changing.</summary>
        public void Release(bool letGo = true)
        {
            flight.Reset();
            slide.Reset();
            height = default;
            WalkJumpAt = -1;
            LinkJump = false;
            LinkEnd = Waypoint = DropLanding = null;
            if (letGo) Stop();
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
