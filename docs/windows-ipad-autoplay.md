# Block Blast autoplay on Windows only

Use one Windows 10 or 11 PC, one iPad with the game installed (iPadOS 17 or later for the SideTap route), and a USB cable that carries data. No Mac, Xcode, Linux, or Git is needed. WebDriverAgent (WDA) runs on the iPad so the helper can read the screen and drag pieces. SideTap helps install and start WDA; the Block Blast helper is a separate program.

## 1. Download the helper and install the Windows tools

1. If you don't already have the project folder, open the [Block Blast project on GitHub](https://github.com/twempi/block-blast). Click the green **Code** button, then **Download ZIP**. In File Explorer → **Downloads**, right-click the ZIP → **Extract All** → **Extract**. Find the extracted folder containing both `blockblast.py` and `blockblast_windows.py`.
2. Install [Apple Devices](https://apps.microsoft.com/detail/9np83lwlpz9k) from the Microsoft Store, [Python for Windows](https://www.python.org/downloads/windows/), [Node.js LTS](https://nodejs.org/), and [Sideloadly](https://sideloadly.io/). If the Python installer offers **Add Python to PATH**, select it. The SideTap commands below require `python` to work by name.
3. Plug the unlocked iPad into the PC. Tap **Trust** on the iPad if prompted. Open Apple Devices and check that it lists the iPad. If not, try another USB port or data cable before continuing.
4. Open **PowerShell** from the Start menu. Copy one line at a time and press Enter; don't copy the surrounding code fence:

   ```powershell
   python --version
   npm.cmd install -g go-ios
   ios list
   ios devmode reveal
   ```

   If Python or `npm.cmd` isn't found, close and reopen PowerShell after installation. `ios list` must show your iPad; if it doesn't, recheck Apple Devices and Trust. On the iPad, go to **Settings → Privacy & Security → Developer Mode**, turn it on, restart, and confirm on the iPad.

## 2. Prepare SideTap and protect its USB connection

1. Open [SideTap on GitHub](https://github.com/ucsandman/SideTap), click **Code → Download ZIP**, then **Extract All** in File Explorer. Keep SideTap and Block Blast in **separate folders**.
2. In File Explorer, open the extracted **SideTap** folder that contains `phone-harness.cmd` and `requirements.txt`. Click the address bar, type `powershell`, and press Enter to open PowerShell in that folder. Run:

   ```powershell
   python -m pip install -r requirements.txt
   ```

3. Before starting the USB bridge, open a **separate** PowerShell as administrator: search for **PowerShell** in Start, right-click it, and choose **Run as administrator**. Run this once, then close the administrator window. It blocks network access to the unauthenticated WDA ports while allowing local use. Keep Windows Firewall on. If you can't add the rule on this PC, don't start the bridge on a shared network.

   ```powershell
   New-NetFirewallRule -DisplayName "Block WDA from network" -Direction Inbound -Action Block -Protocol TCP -LocalPort 8100,9100 -Profile Any
   ```

## 3. Install the WDA test app on the iPad

1. Open [Appium's releases](https://github.com/appium/appium-ios/releases). Open an `appium-webdriveragent@…` release and under **Assets** download **`WebDriverAgentRunner-Runner.zip`**. Use the real-device build, not **Source code**, **Build-Sim**, tvOS, or watchOS. If you need an older version, see the [SideTap signing guide](https://github.com/ucsandman/SideTap/blob/main/docs/setup-windows.md#step-3--sideload-webdriveragent-free-apple-id).
2. In File Explorer, turn on **File name extensions** (Windows 11: **View → Show → File name extensions**; Windows 10: **View → File name extensions**). Extract the runner ZIP with **Extract All**. Create an empty folder named `Payload` and copy the entire `WebDriverAgentRunner-Runner.app` folder into it. Right-click **`Payload` itself**, choose **Compress to ZIP file** (or **Send to → Compressed (zipped) folder**), and rename the new ZIP to `WebDriverAgent.ipa`. The archive must open to `Payload`, which contains `WebDriverAgentRunner-Runner.app`; the app contains `Info.plist`. Don't just rename Appium's original ZIP. Put the IPA in SideTap's `wda` folder; create `wda` if it isn't there.
3. Open Sideloadly. Select your unlocked iPad and `WebDriverAgent.ipa`. Sign in with your Apple Account in Sideloadly and click **Start**. On the iPad, trust the developer profile in **Settings → General → VPN & Device Management** if prompted. If Sideloadly fails before installing the app, stop and troubleshoot that first: [SideTap documents a version-specific signing issue](https://github.com/ucsandman/SideTap/blob/main/docs/setup-windows.md#if-sideloadly-fails-before-installation). Don't replace the app with a random IPA or delete its `.xctest` bundle.
4. In the regular **SideTap** PowerShell window, run the first line below. If it asks for a new profile, leave it waiting and click **Start** again in Sideloadly with the iPad unlocked. This step signs the nested test bundle needed for touch input. Then run the remaining lines:

   ```powershell
   .\phone-harness.cmd fix-input
   .\phone-harness.cmd up
   .\phone-harness.cmd doctor
   (Invoke-RestMethod http://127.0.0.1:8100/status).value.ready
   ```

   The final command should print `True`. If not, fix the first relevant `FAIL` shown by `doctor` before continuing. For USB or tunnel errors, use [SideTap's Windows troubleshooting steps](https://github.com/ucsandman/SideTap/blob/main/docs/setup-windows.md). Only install extra tunnel drivers if the diagnostic calls for them. `True` means WDA answers; it doesn't prove drags work yet.

## 4. Start the game helper

1. Open the extracted **Block Blast** folder in File Explorer. Click the address bar, type `powershell`, and press Enter. Run these commands once. They install dependencies into a private folder, and don't require changing PowerShell's script policy:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install numpy scipy pillow
   ```

2. Open an actual round on the iPad in **full-screen portrait**. Run:

   ```powershell
   .\.venv\Scripts\python.exe .\blockblast_windows.py --identify
   ```

   The last line is the game app's identifier. This command doesn't touch the iPad. Keep the game in front and replace `PASTE_ID_HERE` below with the printed value (keep the quotes):

   ```powershell
   .\.venv\Scripts\python.exe .\blockblast_windows.py --bundle-id "PASTE_ID_HERE"
   ```

3. The helper starts **paused**. Wait until it shows a plan, then click **Pause / resume** or press **Space** with the helper window focused. Watch the first few moves. `C solver unavailable` isn't fatal; the helper uses Python instead. If it reads the board but never moves a piece, confirm the game is still in front and check SideTap's **Fix input** step.

## Next time and how to stop

Plug in and unlock the iPad, run `.\phone-harness.cmd up` from SideTap, open a round, and run the same `--bundle-id` command from Block Blast. To stop, pause and close the helper, then run `.\phone-harness.cmd down` from SideTap. [Free Apple signing expires after seven days](https://developer.apple.com/help/account/basics/about-your-developer-account/); run `fix-input` again and repeat the Sideloadly signing when prompted.

The helper was checked locally. SideTap documents the Windows signing route for iPhone; signing, touch input, and a full round on an iPad from Windows still need a live check.
