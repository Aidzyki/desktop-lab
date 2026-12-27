"""End-to-end check on a test WAV. Replaces the microphone, compositor and clipboard."""
from pathlib import Path
import os
import subprocess as sp
import tempfile
import time
import wave
import sys

def main(filename):
    binary = Path.home()/".local/bin/voice-input"
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        env = dict(os.environ, PATH=f"{tmp}:/usr/bin", XDG_RUNTIME_DIR=str(tmp))
        with wave.open(filename) as audio:
            assert audio.getparams()[:3] == (1,2,16000)
            (tmp/"audio").write_bytes(audio.readframes(audio.getnframes()))
        for name, body in [
            ("parec", 'import time\nsys.stdout.buffer.write(Path("audio").read_bytes())\nsys.stdout.flush()\nPath("started").touch()\ntime.sleep(30)'),
            ("wl-copy", 'Path("result").write_bytes(sys.stdin.buffer.read())'),
            ("hyprctl", '''if sys.argv[1] == "-j":
    print('{"address":"0xabcdef", "class":"kitty"}')
elif sys.argv[1] == "dispatch":
    Path("sent").write_text(sys.argv[2])
    print("ok")
''')]:
            f=tmp/name
            f.write_text("#!/usr/bin/python3\nfrom pathlib import Path\nimport sys\n"+body+"\n")
            f.chmod(0o700)
        child=sp.Popen([binary,"--cpu"],env=env,cwd=tmp)
        try:
            for _ in range(250):
                if (tmp/"started").exists():
                    break
                time.sleep(0.02)
            assert (tmp/"started").exists()
            time.sleep(.15)
            sp.run([binary],env=env,cwd=tmp,check=True,timeout=4)
            assert child.wait(timeout=75) == 0
            assert 'CTRL SHIFT' in (tmp/"sent").read_text()
            assert not (tmp/"voice-input.stop").exists()
            print("Inserted into test target:",(tmp/"result").read_text())
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()

if __name__=="__main__":
    main(sys.argv[1])
