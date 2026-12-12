namespace RunPilot.Core
{
    /// <summary>Whether the game hands a dropped pickup to a body that touches it. It wants the interact button
    /// for the rest: a lunar coin, an item whose tier asks first, a lunar equipment, an equipment when every
    /// slot is taken. The plugin reads the facts off the game; the rule is GenericPickupController.OnTriggerStay.</summary>
    public static class ContactPickup
    {
        public const int Default = 0, ConfirmFirst = 1, ConfirmAll = 2;

        public struct Facts
        {
            /// <summary>The pickup has no definition, or reading it threw.</summary>
            public bool Unknown;
            public int CoinValue;
            public bool IsItem;
            /// <summary>The item tier's pickup rule: Default, ConfirmFirst or ConfirmAll.</summary>
            public int Rule;
            /// <summary>How many of the item the body has.</summary>
            public int Held;
            /// <summary>One of the game's rarer reasons holds: an exclusive group, a key item already held.</summary>
            public bool Refused;
            public bool IsEquipment, LunarEquipment, SlotsFull;
        }

        public static bool Taken(Facts f)
        {
            if (f.Unknown || f.Refused || f.CoinValue != 0) return false;
            if (f.IsItem && (f.Rule == ConfirmAll || (f.Rule == ConfirmFirst && f.Held <= 0))) return false;
            if (f.IsEquipment && (f.LunarEquipment || f.SlotsFull)) return false;
            return true;
        }
    }
}
