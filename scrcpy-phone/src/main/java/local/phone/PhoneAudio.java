package local.phone;

import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.util.ArrayDeque;
import java.util.concurrent.ArrayBlockingQueue;

import org.lwjgl.openal.AL;
import org.lwjgl.openal.ALC10;
import org.lwjgl.openal.ALCapabilities;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import static org.lwjgl.openal.AL10.*;

final class PhoneAudio implements AutoCloseable {
    private static final Logger LOG = LoggerFactory.getLogger("scrcpy_phone");
    private static final int RAW_CODEC = 0x00726177;
    private static final int RATE = 48000;
    private static final int FRAME_BYTES = 4; // Stereo, signed 16-bit PCM
    private static final int CHUNK_BYTES = RATE * FRAME_BYTES / 50; // 20 ms
    private static final int BUFFER_COUNT = 6;

    private final ArrayBlockingQueue<byte[]> pending = new ArrayBlockingQueue<>(BUFFER_COUNT);
    private final ByteBuffer upload = ByteBuffer.allocateDirect(CHUNK_BYTES);
    private final int[] buffers = new int[BUFFER_COUNT];
    private final ArrayDeque<Integer> free = new ArrayDeque<>();
    private ALCapabilities context;
    private int source;
    private volatile boolean ended;
    private boolean disabled;

    // Socket thread. Keep draining scrcpy even while the game is muted or stalled.
    void read(InputStream input) throws IOException {
        var in = new DataInputStream(new BufferedInputStream(input));
        try {
            int codec = in.readInt();
            if (codec != RAW_CODEC) throw new IOException("scrcpy audio header: " + codec);
            byte[] chunk = new byte[CHUNK_BYTES];
            int used = 0;
            while (!Thread.currentThread().isInterrupted()) {
                in.readLong(); // presentation timestamp and packet flags
                int size = in.readInt();
                if (size < 0 || size > 65536 || size % FRAME_BYTES != 0) {
                    throw new IOException("Invalid PCM packet size: " + size);
                }
                while (size > 0) {
                    int count = Math.min(size, CHUNK_BYTES - used);
                    in.readFully(chunk, used, count);
                    size -= count;
                    used += count;
                    if (used == CHUNK_BYTES) {
                        if (!pending.offer(chunk)) {
                            pending.poll();
                            pending.offer(chunk);
                        }
                        chunk = new byte[CHUNK_BYTES];
                        used = 0;
                    }
                }
            }
        } finally {
            ended = true;
        }
    }

    // Only the Minecraft client thread touches the game's OpenAL context.
    void tick(float gain) {
        if (disabled) return;
        if (ended || gain <= 0) {
            close();
            return;
        }
        if (source == 0 && pending.size() < 4) return;
        try {
            if (ALC10.alcGetCurrentContext() == 0) return;
            ALCapabilities current = AL.getCapabilities();
            if (current != context) {
                // Device reload disposed the old context, including its source IDs.
                source = 0;
                free.clear();
                context = current;
            }
            if (source == 0) {
                source = alGenSources();
                if (source == 0) throw new IllegalStateException("No OpenAL source available");
                alSourcei(source, AL_SOURCE_RELATIVE, AL_TRUE);
                alSourcef(source, AL_ROLLOFF_FACTOR, 0);
                alGenBuffers(buffers);
                for (int buffer : buffers) free.add(buffer);
            }

            alSourcef(source, AL_GAIN, gain);
            int processed = alGetSourcei(source, AL_BUFFERS_PROCESSED);
            for (int i = 0; i < processed; i++) free.add(alSourceUnqueueBuffers(source));
            while (!free.isEmpty()) {
                byte[] chunk = pending.poll();
                if (chunk == null) break;
                int buffer = free.remove();
                upload.clear().put(chunk).flip();
                alBufferData(buffer, AL_FORMAT_STEREO16, upload, RATE);
                alSourceQueueBuffers(source, buffer);
            }
            if (free.size() <= BUFFER_COUNT - 4 && alGetSourcei(source, AL_SOURCE_STATE) != AL_PLAYING) {
                alSourcePlay(source);
            }
        } catch (RuntimeException | LinkageError e) {
            LOG.warn("Unable to play phone audio", e);
            disabled = true;
            close();
        }
    }

    @Override
    public void close() {
        pending.clear();
        if (source == 0) return;
        try {
            if (ALC10.alcGetCurrentContext() != 0 && context == AL.getCapabilities()) {
                alSourceStop(source);
                alDeleteSources(source);
                alDeleteBuffers(buffers);
            }
        } finally {
            source = 0;
            free.clear();
        }
    }
}
