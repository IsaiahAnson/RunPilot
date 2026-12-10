using System.Linq;

namespace RunPilot.Core
{
    /// <summary>spawn's arguments (PROTOCOL section 4). Exactly one way to place the masters: at a point, around the
    /// last watched projectile or a point, or (the default) at a distance and bearing from the camera's forward.</summary>
    public sealed class SpawnSpec
    {
        public enum Place { Ahead, At, AroundProjectile, AroundPoint }

        public const int MaxCount = 50;
        public const double DefaultDistance = 10;
        public static readonly string[] Teams = { "Monster", "Player", "Neutral", "Lunar", "Void" };

        SpawnSpec() { }

        public string Master { get; private set; }
        public int Count { get; private set; }
        public Place Where { get; private set; }

        /// <summary>The point for At and AroundPoint, else null.</summary>
        public double[] At { get; private set; }
        public double Distance { get; private set; }
        public double Bearing { get; private set; }

        /// <summary>The radius of the circle the masters stand on; 0 puts them all on the one spot.</summary>
        public double Spread { get; private set; }
        public string Team { get; private set; }
        public string Elite { get; private set; }
        public bool Braindead { get; private set; }
        public bool God { get; private set; }
        public string As { get; private set; }

        public static SpawnSpec Parse(ArgReader args)
        {
            string master = args.Str("master", required: true);
            if (string.IsNullOrWhiteSpace(master)) throw ArgReader.Invalid("master", "a master name");
            var spec = new SpawnSpec
            {
                Master = master,
                Count = (int)args.Int("count", def: 1, min: 1, max: MaxCount),
            };
            double[] at = args.Vec3("at");
            JsonValue around = args.Raw("around");
            double? distance = args.Raw("distance") != null ? args.Num("distance", min: 0, max: 1000) : (double?)null;
            double? bearing = args.Raw("bearing") != null ? args.Num("bearing", min: -360, max: 360) : (double?)null;
            spec.Spread = args.Num("spread", def: 0, min: 0, max: 100);
            spec.Team = args.Enum("team", Teams, "Monster");
            spec.Elite = args.Str("elite");
            spec.Braindead = args.Bool("braindead");
            spec.God = args.Bool("god");
            spec.As = args.Str("as");
            if (spec.As != null) NameRule.Check("as", spec.As);
            args.Done();

            if (at != null)
            {
                if (around != null) throw ArgReader.Invalid("around", "left out when at is given");
                if (bearing != null) throw ArgReader.Invalid("bearing", "left out when at is given");
                if (distance != null) throw ArgReader.Invalid("distance", "left out when at is given");
                spec.Where = Place.At;
                spec.At = at;
            }
            else if (around != null)
            {
                const string want = "last_projectile or [x, y, z]";
                if (bearing != null) throw ArgReader.Invalid("bearing", "left out when around is given");
                if (around is JsonString s && s.Value == "last_projectile") spec.Where = Place.AroundProjectile;
                else if (around is JsonArray a && a.Count == 3 && a.All(e => e is JsonNumber))
                {
                    spec.Where = Place.AroundPoint;
                    spec.At = a.Select(e => ((JsonNumber)e).Value).ToArray();
                }
                else throw ArgReader.Invalid("around", want);
                spec.Distance = distance ?? 0;
            }
            else
            {
                spec.Where = Place.Ahead;
                spec.Distance = distance ?? DefaultDistance;
                spec.Bearing = bearing ?? 0;
            }
            return spec;
        }
    }
}
