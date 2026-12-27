package local.phone;

import java.io.File;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ThreadLocalRandom;
import java.util.concurrent.TimeUnit;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

final class ScrcpySession implements AutoCloseable {
    private static final Logger LOG = LoggerFactory.getLogger("scrcpy_phone");
    private static final String DEVICE = System.getenv().getOrDefault("ANDROID_SERIAL", "");
    private static final String SERVER = "/usr/share/scrcpy/scrcpy-server";
    private static final String SDK_ADB = "/opt/android-sdk/platform-tools/adb";
    private static final String ADB = System.getenv().getOrDefault("ADB",
            Files.isExecutable(Path.of(SDK_ADB)) ? SDK_ADB : "adb");

    final PhoneVideo video = new PhoneVideo();
    final PhoneAudio audio = new PhoneAudio();
    final PhoneControl control = new PhoneControl();
    private final File log;
    private final Thread worker;
    private volatile boolean closed;
    private volatile String status = "Подключение…";
    private volatile boolean failed;

    ScrcpySession(Path gameDir) {
        log = gameDir.resolve("logs/scrcpy-phone.log").toFile();
        worker = Thread.ofVirtual().name("phone-session").unstarted(this::run);
    }

    void start() {
        worker.start();
    }

    String status() {
        return status;
    }

    boolean failed() {
        return failed;
    }

    private void run() {
        String problem = "Проверь ANDROID_SERIAL и отладку ADB";
        try {
            Files.createDirectories(log.toPath().getParent());
            if (!Files.isRegularFile(Path.of(SERVER))) {
                problem = "Установи scrcpy 5.0.1";
                throw new IOException("Missing " + SERVER);
            }
            connectDevice();
            problem = "Ошибка запуска scrcpy";
            status = "Запуск scrcpy…";
            String id = "%08x".formatted(ThreadLocalRandom.current().nextInt(Integer.MAX_VALUE));
            String remote = "/data/local/tmp/scrcpy-phone-" + id + ".jar";
            int port = Integer.parseInt(device("forward", "tcp:0", "localabstract:scrcpy_" + id));
            try {
                device("push", SERVER, remote);
                if (closed) return;
                // Only the Android server runs. Video and input stay inside this client.
                Process server = process(ADB, "-s", DEVICE, "shell", "CLASSPATH=" + remote,
                        "app_process", "/", "com.genymobile.scrcpy.Server", "5.0.1", "scid=" + id,
                        "tunnel_forward=true", "audio=true", "audio_source=output", "audio_codec=raw",
                        "control=true", "clipboard_autosync=false",
                        "video_codec=h264", "max_size=960", "max_fps=24", "video_bit_rate=4000000",
                        "send_device_meta=false", "send_stream_meta=true", "send_frame_meta=true",
                        "send_dummy_byte=true").start();
                // scrcpy accepts sockets in video, audio, control order.
                try (Socket stream = openVideo(port, server);
                     Socket sound = connect(port);
                     Socket commands = connect(port)) {
                    commands.setTcpNoDelay(true);
                    problem = "Проверь ADB и FFmpeg";
                    status = "Жду видео…";
                    mirror(stream, sound, commands);
                } finally {
                    server.destroy();
                }
            } finally {
                // Cleanup must also run when Esc interrupted setup or playback.
                Thread.interrupted();
                adb(false, "-s", DEVICE, "forward", "--remove", "tcp:" + port);
            }
        } catch (Exception e) {
            if (!closed) {
                LOG.warn("Phone stream failed. See {}", log, e);
                status = problem;
                failed = true;
            }
        }
    }

    private void connectDevice() throws IOException, InterruptedException {
        if (DEVICE.isBlank()) throw new IOException("Set ANDROID_SERIAL to an authorized adb device");
        if (!device("get-state").equals("device")) throw new IOException("Phone unavailable");
    }

    private String device(String... args) throws IOException, InterruptedException {
        var command = new ArrayList<>(List.of("-s", DEVICE));
        command.addAll(List.of(args));
        return adb(true, command.toArray(String[]::new));
    }

    private String adb(boolean required, String... args) throws IOException, InterruptedException {
        if (closed && required) throw new InterruptedException();
        var command = new ArrayList<>(List.of(ADB));
        command.addAll(List.of(args));
        var builder = process(command.toArray(String[]::new));
        Process task = builder.redirectOutput(ProcessBuilder.Redirect.PIPE).start();
        try {
            if (!task.waitFor(9, TimeUnit.SECONDS)) throw new IOException("ADB timeout");
            String response = task.inputReader().readAllAsString().strip();
            if (task.exitValue() == 0) return response;
            if (required) throw new IOException("ADB failed: " + response);
            return "";
        } finally {
            task.destroyForcibly();
        }
    }

    private ProcessBuilder process(String... command) {
        return new ProcessBuilder(command).redirectError(ProcessBuilder.Redirect.appendTo(log))
                .redirectOutput(ProcessBuilder.Redirect.appendTo(log));
    }

    private static Socket connect(int port) throws IOException {
        Socket socket = new Socket();
        try {
            socket.connect(new InetSocketAddress("127.0.0.1", port), 1500);
            return socket;
        } catch (IOException e) {
            socket.close();
            throw e;
        }
    }

    private Socket openVideo(int port, Process server) throws IOException, InterruptedException {
        // ADB starts accepting connections before the Android server is ready.
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10);
        while (System.nanoTime() < deadline && server.isAlive() && !closed) {
            Socket socket = null;
            try {
                socket = connect(port);
                socket.setSoTimeout(1500);
                if (socket.getInputStream().read() == 0) {
                    socket.setSoTimeout(0);
                    return socket;
                }
            } catch (IOException e) {
                LOG.debug("Waiting for scrcpy", e);
            }
            if (socket != null) socket.close();
            Thread.sleep(100);
        }
        throw new IOException("No scrcpy handshake");
    }

    private void mirror(Socket stream, Socket sound, Socket commands) throws IOException {
        Thread receiver = Thread.startVirtualThread(() -> {
            try {
                audio.read(sound.getInputStream());
            } catch (IOException e) {
                if (!closed && !sound.isClosed()) LOG.warn("Phone audio unavailable", e);
            }
        });
        Thread sender = Thread.startVirtualThread(() -> {
            try {
                control.sendTo(commands.getOutputStream());
            } catch (InterruptedException ignored) {
                // Screen closed.
            } catch (IOException e) {
                worker.interrupt();
            }
        });
        try {
            if (!closed) video.read(stream, log);
        } finally {
            receiver.interrupt();
            sender.interrupt();
        }
    }

    @Override
    public void close() {
        closed = true;
        worker.interrupt();
        audio.close();
    }
}
