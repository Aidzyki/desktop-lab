package local.phone;

import java.io.BufferedOutputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ArrayBlockingQueue;

final class PhoneControl {
    static final int DOWN = 0;
    static final int UP = 1;
    static final int MOVE = 2;

    @FunctionalInterface
    private interface Message {
        void write(DataOutputStream out) throws IOException;
    }

    private final ArrayBlockingQueue<Message> pending = new ArrayBlockingQueue<>(128);

    void sendTo(OutputStream socket) throws IOException, InterruptedException {
        var out = new DataOutputStream(new BufferedOutputStream(socket));
        while (true) {
            pending.take().write(out);
            out.flush();
        }
    }

    // scrcpy 5.0.1 control packets use big-endian integers and video pixel coordinates.
    void touch(int action, int x, int y, int width, int height) {
        if (action == MOVE && pending.remainingCapacity() < 8) return;
        pending.offer(out -> {
            out.writeByte(2);
            out.writeByte(action);
            out.writeLong(-2L); // Finger
            out.writeInt(x);
            out.writeInt(y);
            out.writeShort(width);
            out.writeShort(height);
            out.writeShort(action == UP ? 0 : 0xffff);
            out.writeInt(0);
            out.writeInt(0);
        });
    }

    void key(int code) {
        pending.offer(out -> {
            for (int action = DOWN; action <= UP; action++) {
                out.writeByte(0);
                out.writeByte(action);
                out.writeInt(code);
                out.writeInt(0); // repeat
                out.writeInt(0); // modifiers
            }
        });
    }

    void text(String character) {
        byte[] bytes = character.getBytes(StandardCharsets.UTF_8);
        pending.offer(out -> {
            out.writeByte(1);
            out.writeInt(bytes.length);
            out.write(bytes);
        });
    }
}
