# Block Blast autoplay on macOS only

Use one Mac, one iPad with the game installed, and a USB cable that carries data. You don't need Windows, Linux, Git, or a separate screen-mirroring app. WebDriverAgent (WDA) is a small test app that runs on the iPad; the Block Blast helper uses it to see the game and drag pieces.

## 1. Get the helper and install the Mac tools

1. If you don't already have this project folder, open the [Block Blast project on GitHub](https://github.com/twempi/block-blast) in your browser. Click the green **Code** button, then **Download ZIP**. In Finder → **Downloads**, double-click the ZIP to unpack it if Safari hasn't already. Open the folder and check that `blockblast.py` and `blockblast_windows.py` are side by side. The latter is also the Mac launcher despite its name.
2. Install **Xcode** from the Mac App Store. Open it once and let it install any requested components. In **Xcode → Settings → Accounts**, add your Apple Account. A free account is enough for this setup.
3. Install [Python for macOS](https://www.python.org/downloads/macos/) using the macOS installer, which includes the window toolkit. Install [Node.js LTS](https://nodejs.org/) for the Appium source tools.
4. Open **Terminal**: press **⌘Space**, type `Terminal`, then press Return. Install [Homebrew](https://brew.sh/) using the command on its homepage. Follow the installer's **Next steps** if it prints any, then check the setup by running the commands below. Paste one line at a time and press Return; don't copy the surrounding code fence. When a password prompt doesn't show what you type, that's normal.

```sh
brew --version
python3 --version
node --version
```

## 2. Open and sign WebDriverAgent in Xcode

1. If you already have a working `WebDriverAgent.xcodeproj`, open it and keep its existing signing settings. Otherwise, go to [Appium's releases](https://github.com/appium/appium-ios/releases), open a release whose title starts with `appium-webdriveragent@`, and under **Assets** download **Source code (zip)**. Unpack it in Finder. Open `packages` → `webdriveragent` → `WebDriverAgent.xcodeproj` inside the extracted folder. You are using the source ZIP for this Mac setup, not the prebuilt runner ZIP.
2. Plug in the unlocked iPad. Tap **Trust** on the iPad if asked. In Xcode, select your iPad as the run destination in the top toolbar; don't choose a simulator. On the iPad, turn on **Settings → Privacy & Security → Developer Mode**, then confirm after the restart. If the switch is missing, let Xcode finish pairing with the iPad first; see [Apple's Developer Mode instructions](https://developer.apple.com/documentation/xcode/enabling-developer-mode-on-a-device).
3. For a fresh project: click the blue **WebDriverAgent** project icon in Xcode's left sidebar. Under **TARGETS**, select **WebDriverAgentRunner**, then open **Signing & Capabilities**. Check **Automatically manage signing** and choose your **Personal Team** (or your paid team). If Xcode says the bundle identifier is taken, change it to something unique, such as `com.yourname.WebDriverAgentRunner` with `yourname` replaced. If Xcode flags another target, select that target and follow the signing message there too.
4. In the top toolbar select the **WebDriverAgentRunner** scheme and the physical iPad. Press **⌘U** (**Product → Test**, not Run). If the iPad asks you to trust the developer, go to **Settings → General → VPN & Device Management**, trust your profile, then press **⌘U** again. Leave Xcode testing; the test keeps WDA running.

## 3. Open the USB connection

In Terminal, run these two commands. The first installs the USB bridge; the second starts it and stays running. Leave that Terminal window open.

```sh
brew install libusbmuxd
iproxy -s 127.0.0.1 8100:8100
```

Open a second Terminal window with **⌘N**. Run:

```sh
curl -fsS http://127.0.0.1:8100/status
```

You should see JSON containing `"ready": true`. If the connection fails, check that Xcode is still testing on the iPad and `iproxy` is still running. Keep the bridge on `127.0.0.1`; WDA has no password, so avoid leaving it running on untrusted Wi-Fi.

## 4. Start the game helper

1. In the second Terminal window, type `cd` followed by a space. Drag the **project folder** from Finder into Terminal, then press Return. Run `ls` to check that you can see both `.py` files.
2. Run the following once. This creates a private Python environment for the helper and installs its dependencies:

   ```sh
   python3 -m venv .venv
   .venv/bin/python -m pip install numpy scipy pillow
   ```

3. On the iPad, open an actual round in **full-screen portrait**. Back in Terminal, run:

   ```sh
   .venv/bin/python blockblast_windows.py --identify
   ```

   The last line is the game app's identifier. This command doesn't touch the iPad. Keep the game in front and copy that identifier in place of `PASTE_ID_HERE` below (keep the quotes):

   ```sh
   .venv/bin/python blockblast_windows.py --bundle-id 'PASTE_ID_HERE'
   ```

4. The helper starts **paused**. Wait until it shows a plan, then click **Pause / resume** or press **Space** with its window focused. Watch the first few moves. If you see `C solver unavailable`, it can still play using the Python solver. If no plan appears, dismiss any menu or tutorial and make sure the whole board and tray are visible.

## Next time and how to stop

Reconnect the iPad, restart the Xcode test and `iproxy`, open a round, and run the same `--bundle-id` command from the project folder. You don't need to install the tools again. To stop, pause and close the helper, stop the test in Xcode, then press **Control+C** in the `iproxy` window. [Free Apple signing expires after seven days](https://developer.apple.com/help/account/basics/about-your-developer-account/); run the test again from Xcode to renew and reinstall if it has expired.

This version uses screenshots and standard drags, not the Linux wired-mirror path. The helper has been checked locally; the full workflow has not been tested live on macOS with an iPad.
