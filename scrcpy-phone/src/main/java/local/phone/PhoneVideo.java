package local.phone;

import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.io.File;
import java.io.IOException;
import java.io.OutputStream;
import java.net.Socket;
import java.util.concurrent.atomic.AtomicReference;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

final class PhoneVideo {
    record Frame(int width, int height, byte[] pixels) {}

    private static final Logger LOG = LoggerFactory.getLogger("scrcpy_phone");
    private static final int H264 = 0x68323634;
    private final AtomicReference<Frame> latest = new AtomicReference<>();
    private final AtomicReference<byte[]> spare = new AtomicReference<>();
    private volatile Process decoder;

    Frame poll() {
        return latest.getAndSet(null);
    }

    void recycle(Frame frame) {
        spare.set(frame.pixels());
    }

    void read(Socket stream, File log) throws IOException {
        stream.setSoTimeout(15000);
        try (var in = new DataInputStream(new BufferedInputStream(stream.getInputStream()))) {
            if (in.readInt() != H264) throw new IOException("Expected scrcpy H.264 stream");
            byte[] buffer = new byte[32768];
            while (true) {
                if (Thread.currentThread().isInterrupted()) {
                    throw new java.io.InterruptedIOException("Phone stream stopped");
                }
                // scrcpy 5 uses a 12-byte header for both session changes and video packets.
                long flagsAndTime = in.readLong();
                int size = in.readInt();
                if (flagsAndTime < 0) {
                    int width = (int) flagsAndTime;
                    int height = size;
                    startDecoder(width, height, stream, log);
                    continue;
                }
                if (decoder == null || size < 0 || size > 16 * 1024 * 1024) {
                    throw new IOException("Invalid scrcpy frame");
                }
                OutputStream out = decoder.getOutputStream();
                while (size > 0) {
                    int count = Math.min(size, buffer.length);
                    in.readFully(buffer, 0, count);
                    out.write(buffer, 0, count);
                    size -= count;
                }
                out.flush();
            }
        } finally {
            stopDecoder();
        }
    }

    private void startDecoder(int width, int height, Socket stream, File log) throws IOException {
        if (width < 1 || height < 1 || width > 2048 || height > 2048) {
            throw new IOException("Invalid video size " + width + "x" + height);
        }
        stopDecoder();
        Process process = new ProcessBuilder("ffmpeg", "-loglevel", "error",
                "-probesize", "32", "-analyzeduration", "0", "-flags", "low_delay",
                "-threads", "1", "-f", "h264", "-i", "pipe:0", "-fps_mode", "passthrough",
                "-threads", "1", "-pix_fmt", "rgba", "-f", "rawvideo", "-flush_packets", "1", "pipe:1")
                .redirectError(ProcessBuilder.Redirect.appendTo(log)).start();
        decoder = process;
        Thread.startVirtualThread(() -> {
            try (var frames = new DataInputStream(process.getInputStream())) {
                int size = width * height * 4;
                while (process == decoder) {
                    byte[] pixels = spare.getAndSet(null);
                    if (pixels == null || pixels.length != size) pixels = new byte[size];
                    frames.readFully(pixels);
                    if (process != decoder) return;
                    Frame skipped = latest.getAndSet(new Frame(width, height, pixels));
                    if (skipped != null) recycle(skipped);
                }
            } catch (IOException e) {
                if (process == decoder) {
                    LOG.debug("FFmpeg stopped", e);
                    process.destroyForcibly();
                }
            }
        });
        process.onExit().thenRun(() -> {
            if (process == decoder) {
                try {
                    stream.close();
                } catch (IOException e) {
                    LOG.debug("Video socket closed", e);
                }
            }
        });
    }

    private void stopDecoder() {
        Process old = decoder;
        decoder = null;
        if (old != null) old.destroyForcibly();
    }
}
