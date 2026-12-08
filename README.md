# CreamyKeys

CreamyKeys is a small Windows tray app that plays the satisfying keyboard sound effects found in the Opera GX browser, system-wide, as you type.

> **Project status:** CreamyKeys is no longer actively maintained. v2.0.0 is a final cleanup release and will most likely be the last update.

**[Download the latest version (v2.0.0)](https://github.com/MeepCastana/CreamyKeys/releases/latest)**: get `CreamyKeys-v2.0.0-windows.zip`, extract it anywhere and run `CreamyKeys.exe`. If you used v1, quit it from the tray first.

It lives in the system tray. Left-click the tray icon for settings, right-click for quick options.

## Features

- **Faster clicks**: sounds are decoded once at startup (not from disk on every keypress like v1) and trimmed to start right at the click. v1 had ~60 ms of silence at the start of every sound.
- **Natural variation**: each press gets a tiny random pitch and loudness change, so fast typing sounds organic instead of robotic. Can be turned off.
- **Doesn't go silent anymore**: the keyboard hook is tiny and re-installed periodically (Windows silently removes slow hooks, which is what killed v1). Keys can't get stuck after a lost key-up (lock screen, UAC prompt, Shift released first), and the audio engine re-initialises itself after audio errors.
- Volume (remembered), mute, start with Windows, single instance.
- Distinct sounds for normal keys, space, backspace/delete, Enter and modifiers.

> Antivirus tools may flag it because it has to listen to key presses to play the sound.
> **Nothing you type is stored or sent anywhere.** Only "a key went down/up" and its key code are used, to pick which sound to play. See `creamykeys/hook.py`.

## Run from source

```
pip install -r requirements.txt
python keyboard_sounds.py
```

## Build the exe

```
build.bat
```

The result is in `dist\CreamyKeys\` (zip that folder to share it). It's a folder build, not `--onefile`, because a onefile exe unpacks itself on every launch, which caused the old 3-5 second startup delay. It now starts in under a second.

## Custom sounds

Put `.wav`, `.ogg` or `.mp3` files in `sounds/key`, `sounds/space`, `sounds/backspace` or `sounds/enter`. Every file in a folder joins that key type's random pool, and the file named `classic.*` is used when "Natural variation" is off. If there's no `enter` folder, Enter uses a deeper version of the space sound.

## Tests

```
python -m pytest tests
```

## Layout

| File | What |
|---|---|
| `creamykeys/hook.py` | Windows low-level keyboard hook (ctypes); the callback only queues the key |
| `creamykeys/keystate.py` | Auto-repeat filtering that self-heals stuck keys |
| `creamykeys/audio.py` | Sound loading/trimming/variation; pygame mixer on its own thread with auto-recovery |
| `creamykeys/ui.py` | Settings window |
| `creamykeys/app.py` | Wires the hook, audio, tray and window together |
