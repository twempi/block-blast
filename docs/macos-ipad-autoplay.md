# Run iPad autoplay on a MacBook

You need a MacBook with Xcode, an iPad, a USB data cable, and the two-file Block Blast launcher bundle (`blockblast.py` and `blockblast_windows.py`). Keep both files together. Despite its name, `blockblast_windows.py` also uses cross-platform Python and reads screenshots from WebDriverAgent (WDA). Run that launcher, not the Linux entry point `blockblast.py`. You don't need SideTap, Sideloadly, or a separate mirroring app.

## 1. Start WebDriverAgent

1. Plug the unlocked iPad into the MacBook and tap **Trust** if prompted. Enable **Settings → Privacy & Security → Developer Mode** on the iPad if it isn't already on.
2. Open `~/Projects/WebDriverAgent/WebDriverAgent.xcodeproj` in Xcode. If you don't have it yet, get [Appium WebDriverAgent](https://github.com/appium/WebDriverAgent). For a fresh checkout, add your Apple Account under **Xcode → Settings → Accounts**, then select your team and enable **Automatically manage signing** in the runner target's **Signing & Capabilities**. Use a unique bundle identifier if Xcode reports a conflict.
3. Select the **WebDriverAgentRunner** scheme and your **physical iPad**, not a simulator. Press **⌘U** (**Product → Test**, not Run). If prompted, trust the developer profile on the iPad under **Settings → General → VPN & Device Management**, then retry.
4. Leave Xcode testing while you play.

## 2. Forward WebDriverAgent over USB

In Terminal, with [Homebrew](https://brew.sh/) installed:

```sh
brew install libusbmuxd
iproxy -s 127.0.0.1 8100:8100
```

Leave `iproxy` running. In a second Terminal window, check that WDA answers:

```sh
curl -fsS http://127.0.0.1:8100/status
```

Look for `"ready": true`. If it doesn't answer, check the cable and Xcode's test log before starting the helper. The proxy doesn't launch WDA. Keep the proxy bound to `127.0.0.1`; WDA is unauthenticated, so avoid running it on an untrusted network.

## 3. Run autoplay

Install [Python for macOS from python.org](https://www.python.org/downloads/macos/) so you have Tk. Open Terminal in the extracted launcher bundle folder and run:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install numpy scipy pillow
```

Open a live round on the iPad in **full-screen portrait**. With the game in front, identify it without sending touches:

```sh
.venv/bin/python blockblast_windows.py --identify
```

Copy the printed game bundle ID into this command:

```sh
.venv/bin/python blockblast_windows.py --bundle-id 'PASTE_THE_PRINTED_ID_HERE'
```

The helper starts **paused**. Wait for a plan, then click **Pause / resume** or press **Space** with the helper window focused. Watch the first few placements. A `C solver unavailable` notice is expected with the two-file bundle; it falls back to Python.

## Next time

Restart the Xcode test and `iproxy`, open the game, and run the launcher with the same bundle ID. [Free Apple Personal Team profiles expire after seven days](https://developer.apple.com/help/account/basics/about-your-developer-account/); rebuild and reinstall the runner in Xcode if the profile expires.

This route uses WebDriverAgent screenshots and standard drags, not the faster Linux wired-mirror setup. The launcher passed local checks, but the full macOS/iPad workflow has not been tested live.
