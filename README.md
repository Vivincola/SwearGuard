# StopSwearing — SwearGuard

**A tiny Windows app that helps you clean up the way you speak.**
It listens to your microphone and, every time you swear, flashes a big red ⚠ triangle on your
screen for one second and plays a short "bleep". After a few days you start catching yourself
before the word comes out.

- 🔒 **100% offline.** Speech recognition runs on your PC (Vosk). No audio is ever recorded, saved or sent anywhere.
- 🎮 **Gamer-friendly.** Uses about 1–3 % of one CPU core, runs at low priority, and the triangle can't be clicked and never takes focus from your game.
- 🌍 **Ukrainian, Russian, English and French** included. Pick one or several.
- 📊 Counts how many times you swore today and in total.

## Download & run

1. Go to [**Releases**](../../releases/latest) and download **`SwearGuard-windows.zip`**.
2. Unzip it anywhere (e.g. `Documents\SwearGuard`) and run **`SwearGuard.exe`**.
   Windows may say *"Windows protected your PC"*, because the app isn't code-signed: click **More info → Run anyway**.
3. A red triangle icon appears in the system tray (bottom-right, maybe under the **^** arrow).
   **Right-click** it for *Settings*, *Test alert*, *Pause*, *Start with Windows* and *Quit*.

That's it. No installation, no Python, no internet connection needed.
On first launch, the language matching your Windows display language is switched on. Change it in *Settings → Languages*.

## Settings

| Setting | What it does |
|---|---|
| **Languages** | Tick every language you swear in. Each extra language costs a bit more CPU. *fast* models are built in; *accurate*/*best (heavy)* are downloaded on demand (best = more accurate but much more RAM). |
| **Keyword / Free mode** | *Keyword* only listens for your words: very light. *Free* transcribes everything and then looks for your words: usually fewer false alarms, and `stem*` entries catch every word form. **Try both and keep the one that works best for your voice.** |
| **Instant reaction** | Flashes while you're still talking. Turn it off if you get false alarms: it reacts ~0.5 s later but is more careful. |
| **Strictness** | Higher = only flash when the recogniser is sure. |
| **Alert** | Triangle size, duration, opacity, and sound (TV censor bleep, alarm, buzzer, ding, Windows sound, your own `.wav`, or none) with its volume. |
| **Words** | One word per line. `word` = exact match, `stem*` = any word starting with it (e.g. `fuck*`). Lines starting with `#` are ignored. Click **Check which words the model knows**: a word the model doesn't know can't be detected. |

## Tips

- **Games must run in "Borderless windowed"** mode to show the triangle. In exclusive fullscreen you'll only hear the sound.
- **Use a headset.** With speakers, the mic can hear swearing from the game or your friends on Discord.
- **False alarm?** Right-click the tray icon: the menu shows the last word it heard. Remove that word, raise *Strictness*, turn off *Instant reaction*, or switch mode.
- Settings, stats and downloaded models live in `%APPDATA%\SwearGuard`.

## Run from source / build it yourself

Requires Python 3.10+.

```bat
:: run
Start SwearGuard.bat
:: or build dist\SwearGuard\SwearGuard.exe
Build exe.bat
```

When run from source, models are downloaded automatically on first use.
The official release zip is built by [GitHub Actions](.github/workflows/build.yml): push a tag like `v1.0.1` and a new release appears with the fast models bundled.

### Adding a language

Add an entry to `LANGUAGES` at the top of [`swearguard.pyw`](swearguard.pyw) with a *small* model name from
the [Vosk model list](https://alphacephei.com/vosk/models) and a default word list, then add the model to the
workflow so it's bundled. Pull requests are welcome!

## How it works

Microphone → [Vosk](https://alphacephei.com/vosk/) speech recognition (offline, small CPU models) → word list
matching → a click-through, always-on-top window shows the triangle for one second.

See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for the libraries and models used.
