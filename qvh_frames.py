"""Private, latest-frame-only video feed from the USB mirror."""
from contextlib import contextmanager
import socket
import subprocess
import threading
import time

import numpy as np

# RGB rows must be four-byte aligned. Keep portrait geometry close to iPad points.
WIDTH, HEIGHT = 960, 1374
PIPELINE = (
    'queue name=audio_target ! wavparse ignore-length=true ! audioconvert ! audioresample ! autoaudiosink sync=false '
    'queue name=video_target ! h264parse ! avdec_h264 max-threads=2 ! tee name=v '
    'v. ! queue max-size-buffers=1 leaky=downstream ! videoconvert ! autovideosink sync=false '
    'v. ! queue max-size-buffers=1 leaky=downstream ! video/x-raw,width=1200,height=1718 ! videoscale ! '
    f'video/x-raw,width={WIDTH},height={HEIGHT},pixel-aspect-ratio=1/1 ! videoconvert ! '
    f'video/x-raw,format=RGB,width={WIDTH},height={HEIGHT},pixel-aspect-ratio=1/1 ! '
    'fdsink sync=false async=false fd={fd}'
)


class Frames:
    latest = None

    def sample(self):
        return self.latest

    def connected(self):
        return self.latest is not None

    def read(self, sock, ready):
        try:
            with sock:
                while True:
                    frame = np.empty((HEIGHT, WIDTH, 3), np.uint8)
                    buf = memoryview(frame).cast('B')
                    while buf:
                        n = sock.recv_into(buf)
                        if not n:
                            return
                        buf = buf[n:]
                    self.latest = time.monotonic(), frame
                    ready.set()
        finally:
            self.latest = None
            ready.set()


@contextmanager
def mirror_stream():
    devices = subprocess.check_output(['idevice_id', '-l'], text=True, timeout=5).splitlines()
    if len(devices) != 1:
        raise OSError('Connect exactly one unlocked, trusted iPad over USB.')
    if subprocess.run(['pgrep', '-x', 'qvh|[.]qvh-wrapped'], stdout=subprocess.DEVNULL).returncode != 1:
        raise OSError('qvh is running but its window is unavailable. Wait for the mirror, then reopen the helper.')
    frames, ready = Frames(), threading.Event()

    reader, writer = socket.socketpair()
    with reader, writer:
        fd = writer.fileno()
        cmd = ['mirror-ipad', '--pipeline', PIPELINE.format(fd=fd), str(fd)]
        with subprocess.Popen(cmd, pass_fds=(fd,)) as proc:
            writer.close()
            threading.Thread(target=frames.read, args=(reader, ready), daemon=True).start()
            try:
                if not ready.wait(24) or frames.latest is None:
                    raise OSError('No USB frames. Check the cable and use the pipeline-enabled mirror-ipad.')
                yield frames
            finally:
                proc.terminate()
                proc.wait()
