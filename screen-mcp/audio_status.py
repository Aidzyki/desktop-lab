"""Read playback routing and mute metadata only. Never open an audio source."""
import json
import subprocess


def playback(app):
    def read(kind):
        return json.loads(subprocess.check_output(
            ["pactl", "--format=json", "list", kind], timeout=1, stderr=subprocess.DEVNULL))

    def volume(item):
        channels = item.get("volume", {}).values()
        return dict(muted=item.get("mute"), levels=[c.get("value_percent") for c in channels])

    devices = {s["index"]: s for s in read("sinks")}
    results = []
    for stream in read("sink-inputs"):
        name = stream.get("properties", {}).get("application.name", "")
        if app.casefold() not in name.casefold():
            continue
        sink = devices.get(stream.get("sink"), {})
        results.append(dict(app=name, corked=stream.get("corked"), **volume(stream),
                            output=dict(name=sink.get("description"), state=sink.get("state"),
                                        **volume(sink))))
    return dict(streams=results, measured_signal=False)
