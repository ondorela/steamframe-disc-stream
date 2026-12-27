# Disc Theater (steamframe-disc-stream)

[日本語](README.md) | **English**

![Video from a DVD or Blu-ray in a Windows PC is sent over the home network to a Steam Frame and watched on a big screen](docs/overview.en.svg)

Watch the **DVDs and Blu-rays in your Windows PC's optical drive inside your Steam Frame**.
Once it is set up, you control everything from the Frame and never have to touch the PC.

- Opens the main title directly, so you skip the warnings, logos and menus at the start of the disc.
- A slim, translucent control panel that hides itself after 3 seconds.
- **Focus mode**: darken everything around the screen, or replace it with an aurora or a mountain night sky.
- Skip 10 seconds back or forward with the controller stick. Put the controller down, and it and its laser beam disappear.
- Remembers where you stopped, and your audio, subtitle and quality choices.

> **The app is available in English and Japanese.** Switch with the button at the top right of the first screen, or in Settings during playback.
> The server's console messages on Windows, the setup scripts and the browser fallback are still in Japanese.

## How it works

```
[Disc] -> Windows PC                                -> home LAN -> Steam Frame
          VLC reads it and converts to H.264 / AAC                 dedicated app (GTK3 + mpv)
          Node.js (server.js) serves it on port 8787               launched from the Steam library
```

| Location | Role |
|---|---|
| `server.js`, `dvd.js` | The Windows server. No npm packages needed |
| `frame/` | The app for the Steam Frame |
| `public/` | A browser player, kept as a fallback |

## Requirements

**Windows PC**
- Windows 10 or 11 with a DVD or Blu-ray drive
- [VLC media player](https://www.videolan.org/vlc/) (tested with 3.0.11)
- [Node.js](https://nodejs.org/) 18 or later (tested with 24)

**Steam Frame**
- SteamOS (tested with 0.5.12)
- Connected to the same LAN as the PC

---

## Setup 1: Windows

1. Put this repository in any folder.

   ```
   git clone https://github.com/ondorela/steamframe-disc-stream.git
   cd steamframe-disc-stream
   ```

2. Copy `config.example.json` to `config.json`.

   ```
   copy config.example.json config.json
   ```

3. Open `config.json` in a text editor and set `allow` to the **IP address of your Steam Frame**.
   You can find it in the Frame's network settings.

   | Key | Meaning |
   |---|---|
   | `port` | Port to serve on. Normally leave it at 8787 |
   | `allow` | IP addresses that may connect. You can list several: `["192.168.1.20", "192.168.1.21"]` |
   | `vlc` | Path to `vlc.exe`, written with `/` |

4. Try it. If you see `disc-stream 起動中` ("running"), it works. Press `Ctrl + C` to stop.

   ```
   node server.js
   ```

5. Double-click `install-autostart.bat`. From your next logon, the server starts by itself with no window.
   To start it right away, double-click `autostart.vbs`.

6. Only if the Frame can't reach the PC, run `allow-firewall.bat` (it asks for administrator rights).
   It opens the port only for the addresses in `allow`.

> To find the PC's IP address, run `ipconfig` in PowerShell and look for "IPv4 Address". You need it in Setup 2.
> The connection breaks if an address changes, so it is a good idea to reserve both addresses in your router.

## Setup 2: Steam Frame

Switch the Frame to desktop mode and run these in a terminal (Konsole). SSH works too.

1. Get the same repository and enter the `frame` folder.

   ```
   git clone https://github.com/ondorela/steamframe-disc-stream.git
   cd steamframe-disc-stream/frame
   ```

   You can also copy the `frame` folder from the PC, for example with `scp -r`.

2. Write the PC's IP address to `servers.txt` (use your own PC's address).

   ```
   echo 192.168.1.10 > servers.txt
   ```

   If you have several PCs, write one per line and all their discs appear in a single list. You can add a name after the address (for example `192.168.1.11 Study`).
   Do Setup 1 on every PC that holds a disc. PCs that are off are skipped.

3. Get mpv, the video player. This only unpacks official SteamOS packages into `vendor/`; nothing is installed on the system.

   ```
   bash fetch-mpv.sh
   ```

4. Create the focus mode backgrounds. They are made from images that come with SteamVR and saved in `rooms/`.

   ```
   bash make-rooms.sh
   ```

5. Add the app to your Steam library. **Steam must be running.**

   ```
   bash install-vr-menu.sh
   ```

   If the folder belongs to a user other than `steamos`, use `sudo bash install-vr-menu.sh` instead.
   It is done when you see `DISC_THEATER_READY`.

"**ディスクシアター**" (Disc Theater) now appears among the non-Steam games in your library.

### Optional: turning the controller off automatically

Hiding the controller when you put it down uses the debugging port of the SteamVR dashboard (port 8089, reachable only from inside the Frame).
[controller.py](frame/controller.py) uses it to call the same "turn off controller" function as SteamVR's power menu.
If the port is not enabled, only this feature is unavailable. To enable it, run this as the `steamos` user, then restart SteamVR.

```
export LD_LIBRARY_PATH=/opt/steamvr/bin/linuxarm64
/opt/steamvr/bin/linuxarm64/vrcmd --set-settings-bool VRWebHelper.DebuggerEnabled 1
/opt/steamvr/bin/linuxarm64/vrcmd --set-settings-int VRWebHelper.DebuggerPort 8089
```

Once enabled, other programs running on the Frame can use the port too. Leave it off if that worries you.
To undo it, run the `DebuggerEnabled` line with `0` instead of `1` (`true` and `false` don't work correctly).

---

## Using it

1. Insert a disc in the PC.
2. Launch "ディスクシアター" from the Steam library on the Frame.
3. Pick a title. The longest one is the main feature. Clips under 2 minutes are grouped under "Short clips".

A new disc shows up in the list within 15 seconds. You can also eject the disc with "Eject".

### During playback

| To | Do this |
|---|---|
| Show the panel | Move the pointer clearly, or click the video |
| Hide the panel | Wait 3 seconds, or click the video |
| Jump to a point | Click or drag the bar in the panel |
| Skip 10 seconds forward / back | Push the stick right / left. Hold it to add up to 20, 30 seconds and so on |
| Choose audio, subtitles or a chapter | Use the buttons on the right of the panel |
| Focus mode | "Focus": dim, pitch black, aurora sky, or mountains at night |
| Quality, deinterlacing, title, language | "Settings" |
| Return to the list | The arrow at the left end of the panel. Your position is saved |

Keyboard: `Space` play / pause, `←` `→` skip 10 seconds, `S` subtitles, `A` audio, `C` chapters, `F` focus mode, `Esc` back

The first time, audio in the app's language is chosen if the disc has it, and subtitles are off. After that, your own choice is used.

### When you put the controller down

If you don't touch the controller for 15 seconds during playback, it is turned off. Turn it back on when you want to use it again.

### Language

On first launch the app follows the language of Steam, or of the system if that can't be read: Japanese if it is set to Japanese, English otherwise.
To change it, use the 「日本語」 / "English" button at the top right of the first screen, or "Settings" → "Language / 言語" during playback. Your choice is remembered.

---

## Troubleshooting

| Problem | What to check |
|---|---|
| "Can't connect to the PC" | Is the PC on and logged in? Is the address in `servers.txt` right? If so, try `allow-firewall.bat` |
| "This device (…) is not allowed" | Add the IP address shown to `allow` in `config.json`, then restart the server |
| Playback stutters | Lower "Settings" → "Quality" |
| Horizontal lines on moving objects | Set "Settings" → "Deinterlacing" to "On" |
| Subtitles don't appear | If a language is listed twice, the second one may only cover signs and on-screen text. Choose the first |
| A Blu-ray won't open | Copy-protected discs can't be played (see Limitations) |
| Playback fails after a SteamOS update | Run `fetch-mpv.sh` again |

**Restarting the server**: run `stop.bat`, then double-click `autostart.vbs`.

**Logs**
- Windows: `%LOCALAPPDATA%\disc-stream.log`
- Frame: `/tmp/disc-theater-1000.log`

**Turning off autostart**: press `Win + R`, open `shell:startup` and delete `disc-stream`.

**Updating**: run `git pull` on both sides, then restart the server on Windows and the app on the Frame. `config.json` and `servers.txt` are left alone.

## Limitations

- **Commercial Blu-rays with copy protection (AACS / BD+) can't be played.** There is no function to remove the protection. Unprotected Blu-rays have not been tested with a real disc yet.
- Audio is converted to stereo.
- DVD and Blu-ray menus are not available.
- Only one device can watch at a time.
- On DVDs with several episodes, loading takes about 3 seconds between episodes.
- Some features rely on unofficial parts of SteamVR, so an update may break the stick controls or the automatic power-off. Playback and the panel are not affected.

## Security

- Traffic is not encrypted. **Use it only inside your home LAN and never expose it to the internet.**
- The server accepts connections only from the PC itself and the addresses in `allow`.
- Converted video is kept in the PC's temporary folder only briefly and is deleted when playback stops.
- `config.json` and `servers.txt` contain your home IP addresses, so git ignores them.

## Disclaimer

- **Tested only on the author's own PC and Steam Frame.** Other setups may need some adjustments.
- This is an unofficial personal project. It is not affiliated with Valve, VideoLAN or the mpv project.
- It contains no function to remove copy protection. Reading the disc is left to the copy of VLC you installed.
- The rules on playing and copying protected discs differ by country. Follow the laws where you live.

Notes for developers are in the [Japanese README](README.md#開発メモ).

## License

This app is released under the [MIT License](LICENSE). Bundled and referenced software keeps its own license.

- [Frametop](https://github.com/Frametop/frametop) — MIT License, Copyright (c) 2026 DeeJanuz.
  The way `frame/controller.py` talks to SteamVR is based on Frametop's `input/vrws.py` and related files.
- [hls.js](https://github.com/video-dev/hls.js) 1.7.5 (bundled as `public/hls.min.js`) — Apache License 2.0. Full text in `public/hls.js-LICENSE.txt`.

mpv and the SteamVR background images are not bundled. They are prepared on the Frame during setup.
