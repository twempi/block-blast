"""Windows companion for blockblast.py: read the iPad over local WebDriverAgent."""
import argparse
import base64
import io
import json
import os
import random
import sys
from urllib.request import urlopen

import blockblast as bb
import numpy as np
from PIL import Image

URL = 'http://127.0.0.1:8100'
FRAME = 'WDA screenshot'


def capture(url, points):
    with urlopen(url + '/screenshot', timeout=3) as response:
        encoded = json.load(response)['value']
    with Image.open(io.BytesIO(base64.b64decode(encoded, validate=True))) as image:
        w, h = image.size
        pw, ph = points
        if not (0 < pw < ph and 0 < w < h and .98 < w * ph / (h * pw) < 1.02):
            raise ValueError('Keep the iPad upright in full-screen portrait; restart if rotated.')
        return np.array(image.convert('RGB'))


class GuardedAutoplay(bb.Autoplay):
    def __init__(self, url, bundle):
        self.bundle = bundle
        super().__init__(url)

    def active_bundle(self):
        return self.wda(f'/session/{self.sid}/wda/activeAppInfo')['value']['bundleId']

    def wda(self, path, body=None):
        if path.endswith('/actions') and body is not None:
            if self.active_bundle() != self.bundle or self.paused:
                self.paused = True
                raise ValueError('No touch sent: paused or the selected game is not in front.')
        return super().wda(path, body)


def run(auto):
    import tkinter as tk

    class Window(bb.App):
        def send(self, **msg):
            if 'status' in msg:
                status.set(msg['status'][0])
            if 'paused' in msg:
                state.set('PAUSED' if msg['paused'] else 'PLAYING')
            if 'plan' in msg:
                count.set(f"Plan: {len(msg['plan'])} placement(s)")

    root = tk.Tk()
    root.title('Block Blast autoplay')
    state = tk.StringVar(value='PAUSED')
    status = tk.StringVar(value='Waiting for the board…')
    count = tk.StringVar()
    for value in (state, status, count):
        tk.Label(root, textvariable=value, padx=16, pady=6, wraplength=400).pack()
    app = Window(False, None, None, None)
    app.auto = auto
    auto.paused = True

    def get_frame(mirrors_only=False):
        frame = capture(URL, auto.pts)
        h, w = frame.shape[:2]
        client = {'title': FRAME, 'class': '', 'at': [0, 0], 'size': [w, h]}
        bb.visible_clients = lambda: [client]
        bb.grab = lambda *rect: frame
        return [[0, 0, w, h]]

    bb.game_windows = get_frame
    bb.mirror = lambda client: client['title'] == FRAME

    def toggle(event=None):
        if auto.paused and (app.lost or app.box is None):
            status.set('Open a fresh game and wait for the board to be detected.')
            return
        app.toggle_pause()

    def tick():
        app.tick()
        root.after(random.randint(45, 70), tick)

    root.bind('<space>', toggle)
    tk.Button(root, text='Pause / resume', command=toggle).pack(pady=8)
    root.after(random.randint(45, 70), tick)
    with bb.diagnostics(app=app):
        root.mainloop()
    auto.paused = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--identify', action='store_true', help='Print the foreground app ID; no touches')
    mode.add_argument('--bundle-id', help='Only send touches to this game app')
    args = parser.parse_args()
    # Stock WDA only; do not inherit options for a custom runner.
    os.environ.pop('WDA_DIRECT', None)
    os.environ.pop('WDA_PROFILE', None)
    try:
        auto = GuardedAutoplay(URL, args.bundle_id)
        if args.identify:
            print(auto.active_bundle())
        else:
            if auto.active_bundle() != args.bundle_id:
                raise ValueError('Open the specified game on the iPad first.')
            capture(URL, auto.pts)
            run(auto)
    except Exception as exc:
        sys.exit(f'Block Blast: {exc}')


if __name__ == '__main__':
    main()
