package local.phone;

import net.fabricmc.api.ClientModInitializer;
import net.fabricmc.fabric.api.client.command.v2.ClientCommandRegistrationCallback;
import net.fabricmc.fabric.api.client.command.v2.FabricClientCommandSource;
import net.fabricmc.fabric.api.client.event.lifecycle.v1.ClientLifecycleEvents;
import net.fabricmc.fabric.api.client.event.lifecycle.v1.ClientTickEvents;
import net.fabricmc.fabric.api.client.networking.v1.ClientPlayConnectionEvents;
import net.fabricmc.fabric.api.client.rendering.v1.hud.HudElementRegistry;
import net.fabricmc.fabric.api.client.rendering.v1.hud.VanillaHudElements;
import net.fabricmc.fabric.api.event.player.ItemEvents;
import net.minecraft.client.Minecraft;
import net.minecraft.resources.Identifier;
import net.minecraft.world.InteractionResult;

import static net.fabricmc.fabric.api.client.command.v2.ClientCommands.literal;

public final class PhoneClient implements ClientModInitializer {
    private final PhoneDisplay display = new PhoneDisplay();
    private boolean openAfterChat;
    private boolean hudStopped;

    @Override
    public void onInitializeClient() {
        ItemEvents.USE.register((level, player, hand) -> {
            if (!level.isClientSide() || player.getItemInHand(hand).getItem() != PhoneMod.PHONE) {
                return null;
            }
            Minecraft client = Minecraft.getInstance();
            if (player == client.player && client.gui.screen() == null) {
                open(client);
            }
            return InteractionResult.SUCCESS;
        });

        ClientCommandRegistrationCallback.EVENT.register((dispatcher, registry) ->
            dispatcher.register(literal("phone")
                .requires(FabricClientCommandSource::attended)
                .executes(context -> {
                    openAfterChat = true;
                    return 1;
                })
                .then(literal("stop").executes(context -> {
                    openAfterChat = false;
                    hudStopped = true;
                    if (context.getSource().getClient().gui.screen() instanceof PhoneScreen phone) {
                        phone.onClose();
                    }
                    display.close();
                    return 1;
                }))));

        HudElementRegistry.attachElementAfter(VanillaHudElements.HOTBAR,
                Identifier.fromNamespaceAndPath("scrcpy_phone", "offhand"), graphics -> {
                    Minecraft client = Minecraft.getInstance();
                    if (!hudStopped && client.gui.screen() == null && hasPhoneInOffhand(client)) {
                        display.drawHud(client, graphics);
                    }
                });
        ClientTickEvents.END_CLIENT_TICK.register(this::tick);
        ClientPlayConnectionEvents.DISCONNECT.register((handler, client) -> {
            openAfterChat = false;
            hudStopped = false;
            display.close();
        });
        ClientLifecycleEvents.CLIENT_STOPPING.register(client -> display.close());
    }

    private static boolean hasPhoneInOffhand(Minecraft client) {
        return client.player != null && client.player.isAlive() && !client.player.isSpectator()
                && client.player.getOffhandItem().getItem() == PhoneMod.PHONE;
    }

    private void open(Minecraft client) {
        hudStopped = false;
        client.gui.setScreen(new PhoneScreen(display));
    }

    private void tick(Minecraft client) {
        if (openAfterChat) {
            openAfterChat = false;
            if (client.player != null && client.gui.screen() == null) open(client);
        }
        boolean offhand = hasPhoneInOffhand(client);
        if (!offhand) hudStopped = false;
        if (client.gui.screen() instanceof PhoneScreen || (offhand && !hudStopped)) {
            display.start(client);
            display.tickAudio(client);
        } else {
            display.close();
        }
    }
}
