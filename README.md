# Block Blast helper

Reads the board and pieces, finds a placement plan, and can play it on a connected iPad through WebDriverAgent.

## Setup

Choose the guide for the computer connected to your iPad. Both start from scratch and use browser downloads—no Git, Linux, or second computer required.

- [macOS only: set up and run iPad autoplay](docs/macos-ipad-autoplay.md)
- [Windows only: set up and run iPad autoplay](docs/windows-ipad-autoplay.md)

## Linux: play on a hidden workspace

Open **Block Blast helper** from your app launcher (installed through [nix-inputs](https://github.com/twempi/nix-inputs)), or run `./blockblast.py` from a checkout. Click **Open iPad mirror** and wait for "iPad mirror is open", or start `mirror-ipad` yourself first. In Autoplay, **Launch mirror-ipad** at the bottom right does the same: it pauses autoplay, so press Space once the mirror is open. A mirror opened from the helper closes with it. Pick Manual to check the plan without touches, or Autoplay with WDA running. Once you see a plan, switch workspaces. Keep the game open on the iPad. Return to the helper to pause with Space.

With Sway window capture (`grim -T`), both normal startup and `--background` attach to the existing qvh window by ID. Closing the helper leaves a mirror you started yourself running. Restart the helper if you replace the mirror window.

With no existing mirror, `--background` requires the pipeline-enabled `mirror-ipad` launcher. It starts its own mirror, uses USB input, and stops that mirror on exit. This direct feed requires the 1200 × 1718 stream and 834 × 1194 point iPad.

## Investigating a hang

After the helper starts, it automatically saves timestamped incidents in `~/.local/state/blockblast/incidents.log` (`~` is your home folder). It keeps two rotated backups, about 1 MiB each. No screenshots are saved.

A blocked loop gets a stack trace after 15 seconds. If the loop is still running but autoplay makes no progress for 15 seconds, look for `Autoplay idle` and the last board and tray it saw. Waiting for the game to appear can trigger this too. Misses, unexpected landings and frame errors are logged separately.

The idle report includes the wait reason, board box, expected board, current capture and detection times, and last solve and input completion times in milliseconds. `None` means no measurement. `Clear pending` flags an unexplained frame after a planned clear. `Stale plan recovered` means a fresh scan confirmed a different tray on the same board; the helper replanned without sending a touch on that frame.

`Clear timeout` means a clear stayed unconfirmed for 3 seconds. The helper discards its cached grid and tray, then waits for two clean frames with matching board, shapes and pickup locations. `Clear recovered` records the result. If the board stays obscured, uncover it; no manual move is needed to trigger a new scan. `Rejected small board` flags a likely false grid during a transition.

In Linux screenshot mode, autoplay only searches visible qvh and UxPlay mirrors or an mpv window titled exactly `iPad — WDA MJPEG`. Manual mode prioritizes these mirrors and still searches browser windows. Autoplay captures just the board and tray on validated 1:1 windows, keeping the menu strip in continuous mode. A failed grid check, scale change or recovery switches back to full-window capture.

## Comparing input routes

`WDA_PROFILE=1` (enabled by the Linux Autoplay menu) adds one `Move:` record to the incident log when a drag resolves. Compare `route=w3c` with `route=direct` only on a runner that supports the optional `WDA_DIRECT=1` route. The default remains W3C. Set `WDA_PROFILE=0` to disable profiling.

`roundtrip_ms` measures the HTTP request. `resolve_ms` measures dispatch to the board observation used to decide the result, including any wait. `frame_ms` is the processing time through the mirror check for that observation, not an extra delay to add. Count `target`, `off-target`, `unknown` and `miss` separately. These are inferred from the board, not proof of pickup. Menu taps, transport errors and unresolved drags aren't completed moves.
