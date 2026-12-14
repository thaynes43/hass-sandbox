"""Offline JPEGs for the camera grid. No files, network or camera inputs."""

import base64
import io
import json
import resource
import time

from panel_gateway.stills import StillCache
from PIL import Image, ImageDraw


def main():
    started = time.process_time()
    cache = StillCache()
    frames = []
    for number in range(9):
        with Image.new("RGB", (2048, 1152), (20 + number * 10, 60, 94)) as art:
            draw = ImageDraw.Draw(art)
            draw.rectangle((110, 115, 510 + number * 140, 940), fill="white")
            source = io.BytesIO()
            art.save(source, format="JPEG")
        raw = source.getvalue()
        data = cache.get(raw)
        assert cache.get(raw) == data
        assert len(data) <= 300_000
        with Image.open(io.BytesIO(data)) as image:
            assert image.format == "JPEG" and image.size == (1920, 1080)
            assert not image.getexif()
        frames.append(base64.b64encode(data).decode("ascii"))
    cache.clear()
    print(json.dumps({
        "frames": frames,
        "cpuMs": round(1000 * (time.process_time() - started)),
        "peakKiB": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }))


if __name__ == "__main__":
    main()
