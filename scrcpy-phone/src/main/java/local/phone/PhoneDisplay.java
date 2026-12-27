package local.phone;

import com.mojang.blaze3d.platform.NativeImage;
import com.mojang.blaze3d.systems.RenderSystem;
import com.mojang.renderpearl.api.textures.FilterMode;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.client.renderer.texture.TextureResources;
import net.minecraft.sounds.SoundSource;

// The HUD and the interactive screen share the same connection and GPU texture.
final class PhoneDisplay implements AutoCloseable {
    private ScrcpySession session;
    private NativeImage image;
    private TextureResources texture;

    ScrcpySession start(Minecraft client) {
        if (session == null) {
            session = new ScrcpySession(client.gameDirectory.toPath());
            session.start();
        }
        return session;
    }

    void tickAudio(Minecraft client) {
        float gain = client.options.getFinalSoundSourceVolume(SoundSource.RECORDS);
        session.audio.tick(client.isPaused() || session.failed() ? 0 : gain);
    }

    boolean live() {
        return texture != null && !session.failed();
    }

    int width() {
        return live() ? image.getWidth() : 9;
    }

    int height() {
        return live() ? image.getHeight() : 18;
    }

    boolean update() {
        if (session == null) return false;
        var frame = session.video.poll();
        if (frame == null) return false;
        boolean resized = image == null || image.getWidth() != frame.width() || image.getHeight() != frame.height();
        if (resized) {
            releaseImage();
            image = new NativeImage(frame.width(), frame.height(), false);
        }
        image.getPixelBytes().put(frame.pixels());
        session.video.recycle(frame);
        if (texture == null) {
            var sampler = RenderSystem.getSamplerCache().getClampToEdge(FilterMode.LINEAR);
            texture = TextureResources.from2dImage(() -> "Android display", image, sampler);
        } else {
            image.writeToGpuTexture(RenderSystem.getDevice().createCommandEncoder(), texture.texture());
        }
        return resized;
    }

    void blit(GuiGraphicsExtractor graphics, int left, int top, int right, int bottom) {
        graphics.blit(texture.textureView(), texture.sampler(), left, top, right, bottom, 0, 1, 0, 1);
    }

    void drawHud(Minecraft client, GuiGraphicsExtractor graphics) {
        if (session == null) return;
        update();
        int guiWidth = graphics.guiWidth();
        int guiHeight = graphics.guiHeight();
        double scale = Math.min(guiWidth * 0.28 / width(), guiHeight * 0.36 / height());
        int left = 9;
        int right = left + (live() ? Math.max(1, (int) Math.round(width() * scale)) : 56);
        // Leave room for the offhand slot and survival bars at large GUI scales.
        int margin = 9;
        if (right + 4 > guiWidth / 2 - 121) margin = 32;
        if (right + 4 > guiWidth / 2 - 94) margin = 58;
        int bottom = guiHeight - margin;
        int top = bottom - Math.max(1, (int) Math.round(height() * scale));

        graphics.fill(left - 3, top - 2, right + 3, bottom + 2, 0xff090d14);
        graphics.fill(left - 2, top - 3, right + 2, bottom + 3, 0xff090d14);
        graphics.outline(left - 2, top - 2, right - left + 4, bottom - top + 4, 0xff617084);
        if (live()) {
            blit(graphics, left, top, right, bottom);
        } else {
            graphics.fillGradient(left, top, right, bottom, 0xff162842, 0xff0a101e);
            String message = session.failed() ? "Нет связи" : "Связь…";
            graphics.centeredText(client.font, message, (left + right) / 2, (top + bottom) / 2 - 4,
                    session.failed() ? 0xffffb6a5 : 0xff8ee6e2);
        }
    }

    private void releaseImage() {
        if (texture != null) texture.close();
        if (image != null) image.close();
        image = null;
        texture = null;
    }

    @Override
    public void close() {
        if (session == null) return;
        session.close();
        session = null;
        releaseImage();
    }
}
