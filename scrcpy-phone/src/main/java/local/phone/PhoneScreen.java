package local.phone;

import com.mojang.blaze3d.platform.InputConstants;
import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.client.input.CharacterEvent;
import net.minecraft.client.input.KeyEvent;
import net.minecraft.client.input.MouseButtonEvent;
import net.minecraft.network.chat.Component;

final class PhoneScreen extends Screen {
    private ScrcpySession session;
    private final PhoneDisplay display;
    private int lastX, lastY;
    private int left, top, displayWidth, displayHeight;
    private boolean touching;

    PhoneScreen(PhoneDisplay display) {
        super(Component.translatable("item.scrcpy_phone.phone"));
        this.display = display;
    }

    @Override
    public void added() {
        session = display.start(minecraft);
        minecraft.textInputManager().startTextInput(this);
    }

    @Override
    public void removed() {
        if (touching && display.live()) {
            session.control.touch(PhoneControl.UP, lastX, lastY, display.width(), display.height());
        }
        touching = false;
    }

    @Override
    public boolean isInGameUi() {
        return true;
    }

    @Override
    public boolean isPauseScreen() {
        return false;
    }

    @Override
    public void extractRenderState(GuiGraphicsExtractor graphics) {
        if (display.update()) touching = false;
        int w = display.width();
        int h = display.height();
        double scale = Math.min((width - 36.0) / w, (height - 48.0) / h);
        displayWidth = Math.max(1, (int) Math.round(w * scale));
        displayHeight = Math.max(1, (int) Math.round(h * scale));
        left = (width - displayWidth) / 2;
        top = (height - displayHeight) / 2 - 8;
        int right = left + displayWidth;
        int bottom = top + displayHeight;
        int center = width / 2;

        // Bezel, speaker and side buttons.
        graphics.fill(left - 6, top - 6, right + 6, bottom + 14, 0xff070a10);
        graphics.fill(left - 4, top - 8, right + 4, bottom + 16, 0xff070a10);
        graphics.fill(left - 5, top - 5, right + 5, bottom + 13, 0xff424e60);
        graphics.fill(left - 3, top - 7, right + 3, bottom + 15, 0xff424e60);
        graphics.fill(left - 4, top - 4, right + 4, bottom + 12, 0xff11151c);
        graphics.fill(left - 2, top - 6, right + 2, bottom + 14, 0xff11151c);
        graphics.fill(center - 7, top - 4, center + 7, top - 2, 0xff526072);
        graphics.fill(right + 5, top + 22, right + 7, top + 39, 0xff808896);
        graphics.fill(right + 5, top + 48, right + 7, top + 57, 0xff808896);

        if (display.live()) {
            display.blit(graphics, left, top, right, bottom);
            int nav = bottom + 7;
            int back = left + displayWidth / 6;
            int recent = right - displayWidth / 6;
            for (int offset = 0; offset <= 3; offset++) {
                graphics.fill(back + offset - 2, nav - offset, back + offset, nav - offset + 1, 0xffd7dfe9);
                graphics.fill(back + offset - 2, nav + offset, back + offset, nav + offset + 1, 0xffd7dfe9);
            }
            graphics.fill(center - 6, nav - 1, center + 6, nav + 1, 0xffd7dfe9);
            graphics.outline(recent - 3, nav - 3, 6, 6, 0xffd7dfe9);
        } else {
            graphics.fillGradient(left, top, right, bottom, 0xff162842, 0xff0a101e);
            int middle = top + displayHeight / 2;
            graphics.centeredText(font, title, center, middle - 20, 0xff8ee6e2);
            int lineY = middle;
            for (var line : font.split(Component.literal(session.status()), Math.max(10, displayWidth - 8))) {
                graphics.centeredText(font, line, center, lineY, session.failed() ? 0xffffb6a5 : 0xffeeeeee);
                lineY += 11;
            }
            if (session.failed()) graphics.centeredText(font, "Повторить", center, lineY + 12, 0xff8ee6e2);
        }
        graphics.centeredText(font, "Esc — закрыть", center, bottom + 20, 0xffeeeeee);
    }

    private void touch(MouseButtonEvent event, int action) {
        lastX = Math.clamp((int) ((event.x() - left) * display.width() / displayWidth), 0, display.width() - 1);
        lastY = Math.clamp((int) ((event.y() - top) * display.height() / displayHeight), 0, display.height() - 1);
        session.control.touch(action, lastX, lastY, display.width(), display.height());
    }

    @Override
    public boolean mouseClicked(MouseButtonEvent event, boolean doubleClick) {
        if (session.failed() && event.isLeftMouse()) {
            touching = false;
            display.close();
            session = display.start(minecraft);
            return true;
        }
        if (!display.live()) return false;
        if (event.isRightMouse()) {
            session.control.key(4);
            return true;
        }
        double x = event.x() - left;
        double y = event.y() - top;
        if (!event.isLeftMouse() || x < 0 || x >= displayWidth || y < 0 || y >= displayHeight + 14) {
            return false;
        }
        if (y >= displayHeight) {
            int button = (int) (x * 3 / displayWidth);
            session.control.key(switch (button) {
                case 0 -> 4;   // Back
                case 1 -> 3;   // Home
                default -> 187; // Recent apps
            });
        } else {
            touching = true;
            touch(event, PhoneControl.DOWN);
        }
        return true;
    }

    @Override
    public boolean mouseDragged(MouseButtonEvent event, double dx, double dy) {
        if (!touching || !event.isLeftMouse()) return false;
        touch(event, PhoneControl.MOVE);
        return true;
    }

    @Override
    public boolean mouseReleased(MouseButtonEvent event) {
        if (!touching || !event.isLeftMouse()) return false;
        touching = false;
        touch(event, PhoneControl.UP);
        return true;
    }

    @Override
    public boolean charTyped(CharacterEvent event) {
        if (!display.live() || !event.isAllowedChatCharacter()) return false;
        session.control.text(event.codepointAsString());
        return true;
    }

    @Override
    public boolean keyPressed(KeyEvent event) {
        int code = switch (event.key()) {
            case InputConstants.KEY_RETURN, InputConstants.KEY_NUMPADENTER -> 66;
            case InputConstants.KEY_BACKSPACE -> 67;
            case InputConstants.KEY_DELETE -> 112;
            case InputConstants.KEY_UP -> 19;
            case InputConstants.KEY_DOWN -> 20;
            case InputConstants.KEY_LEFT -> 21;
            case InputConstants.KEY_RIGHT -> 22;
            case InputConstants.KEY_HOME -> 3;
            default -> -1;
        };
        if (code == -1 || !display.live()) return super.keyPressed(event);
        session.control.key(code);
        return true;
    }
}
