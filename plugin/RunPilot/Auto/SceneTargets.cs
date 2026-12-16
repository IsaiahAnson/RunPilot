using System.Collections.Generic;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>What act's move_to and interact can name in the scene right now: every purchase (chests, shrines,
    /// printers), every pickup on the ground, the teleporter, and any other interactable. Main thread only.</summary>
    internal static class SceneTargets
    {
        public sealed class Found
        {
            public Candidate Info;
            public GameObject Object;
        }

        public static List<Found> All(CharacterBody body)
        {
            var found = new List<Found>();
            var seen = new HashSet<GameObject>();
            Vector3 from = body != null ? body.footPosition : Vector3.zero;
            var interactor = body != null ? body.GetComponent<Interactor>() : null;

            foreach (var p in Object.FindObjectsOfType<PurchaseInteraction>())
            {
                if (p == null || !seen.Add(p.gameObject)) continue;
                bool usable = p.available && interactor != null && p.CanBeAffordedByInteractor(interactor);
                var f = Make(p.gameObject, "purchase", from, usable);
                f.Info.Paid = p.costType == CostTypeIndex.Money && p.cost > 0;
                found.Add(f);
            }
            foreach (var g in Object.FindObjectsOfType<GenericPickupController>())
                if (g != null && seen.Add(g.gameObject)) found.Add(Make(g.gameObject, "pickup", from, true));
            var tp = TeleporterInteraction.instance;
            if (tp != null && seen.Add(tp.gameObject)) found.Add(Make(tp.gameObject, "teleporter", from, true));
            foreach (var m in Object.FindObjectsOfType<MonoBehaviour>())
                if (m is IInteractable && seen.Add(m.gameObject)) found.Add(Make(m.gameObject, "other", from, true));
            return found;
        }

        /// <summary>The autopilot's cheaper list, read about once a second: purchases, pickups and optional free barrels.</summary>
        public static List<Found> Loot(CharacterBody body, bool funding)
        {
            var found = new List<Found>();
            Vector3 from = body != null ? body.footPosition : Vector3.zero;
            foreach (var p in Object.FindObjectsOfType<PurchaseInteraction>())
            {
                if (p == null) continue;
                var f = Make(p.gameObject, "purchase", from, p.available);
                f.Info.Paid = p.costType == CostTypeIndex.Money && p.cost > 0;
                found.Add(f);
            }
            if (funding && body)
            {
                var driver = body.GetComponent<InteractionDriver>();
                var actor = driver ? driver.interactor : null;
                if (actor)
                    foreach (var barrel in Object.FindObjectsOfType<BarrelInteraction>())
                    {
                        if (!barrel || barrel.GetComponent<PurchaseInteraction>()) continue;
                        var action = barrel.GetComponent<IInteractable>();
                        if (action != null && action.GetInteractability(actor) == Interactability.Available)
                            found.Add(Make(barrel.gameObject, "barrel", from, true));
                    }
            }
            foreach (var g in Object.FindObjectsOfType<GenericPickupController>())
                if (g != null) found.Add(Make(g.gameObject, "pickup", from, true));
            return found;
        }

        /// <summary>The object act's target names, or a PreconditionFailed that lists what is near.</summary>
        public static Found Resolve(string target, CharacterBody body)
        {
            var all = All(body);
            var infos = new List<Candidate>(all.Count);
            foreach (var f in all) infos.Add(f.Info);
            string why;
            var pick = Targets.Pick(target, infos, out why);
            if (pick == null) throw new ApiException(ErrorKind.PreconditionFailed, why, true);
            foreach (var f in all) if (f.Info.Id == pick.Value.Id) return f;
            throw new ApiException(ErrorKind.Internal, "the picked target isn't in the list");
        }

        static Found Make(GameObject go, string kind, Vector3 from, bool usable)
        {
            return new Found
            {
                Object = go,
                Info = new Candidate
                {
                    Id = Snapshot.Clean(go.name) + "#" + go.GetInstanceID(),
                    Name = Snapshot.Clean(go.name),
                    Kind = kind,
                    Dist = Vector3.Distance(from, go.transform.position),
                    Usable = usable,
                },
            };
        }
    }
}
