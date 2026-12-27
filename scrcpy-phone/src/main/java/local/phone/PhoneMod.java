package local.phone;

import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.creativetab.v1.CreativeModeTabEvents;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.Items;

public final class PhoneMod implements ModInitializer {
    static final ResourceKey<Item> PHONE_KEY = ResourceKey.create(Registries.ITEM,
            Identifier.fromNamespaceAndPath("scrcpy_phone", "phone"));
    static final Item PHONE = new Item(new Item.Properties().setId(PHONE_KEY).stacksTo(1));

    @Override
    public void onInitialize() {
        Registry.register(BuiltInRegistries.ITEM, PHONE_KEY, PHONE);
        var tools = ResourceKey.create(Registries.CREATIVE_MODE_TAB,
                Identifier.withDefaultNamespace("tools_and_utilities"));
        CreativeModeTabEvents.modifyOutputEvent(tools).register(output -> output.insertAfter(Items.CLOCK, PHONE));
    }
}
