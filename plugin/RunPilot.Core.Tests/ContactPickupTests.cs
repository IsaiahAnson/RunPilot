namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class ContactPickupTests
    {
        public static void Run()
        {
            // The game hands a dropped pickup to a body that touches it, except the ones it wants the interact
            // button for. The autopilot only walks, so it leaves those alone.
            var item = new ContactPickup.Facts { IsItem = true };
            T.Check("contact_pickup_plain_item", ContactPickup.Taken(item));

            item.Rule = ContactPickup.ConfirmFirst;
            T.Check("contact_pickup_confirm_first_without_one", !ContactPickup.Taken(item));
            item.Held = 1;
            T.Check("contact_pickup_confirm_first_with_one", ContactPickup.Taken(item));
            item.Rule = ContactPickup.ConfirmAll;
            T.Check("contact_pickup_confirm_all", !ContactPickup.Taken(item));
            item.Rule = ContactPickup.Default;
            item.Refused = true;                        // the game's other reasons: an exclusive group, a key item held
            T.Check("contact_pickup_refused_item", !ContactPickup.Taken(item));

            T.Check("contact_pickup_coin", !ContactPickup.Taken(new ContactPickup.Facts { CoinValue = 1 }));

            var equipment = new ContactPickup.Facts { IsEquipment = true };
            T.Check("contact_pickup_equipment_free_slot", ContactPickup.Taken(equipment));
            equipment.SlotsFull = true;
            T.Check("contact_pickup_equipment_slots_full", !ContactPickup.Taken(equipment));
            equipment.SlotsFull = false;
            equipment.LunarEquipment = true;
            T.Check("contact_pickup_lunar_equipment", !ContactPickup.Taken(equipment));

            T.Check("contact_pickup_unknown", !ContactPickup.Taken(new ContactPickup.Facts { Unknown = true }));
        }
    }
}
