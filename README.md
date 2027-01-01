# Jarvis

A voice assistant for Mac and Windows that waits to be called, then gets things done.

Say "Jarvis" and what you want. He answers only to your voice, works your computer with his own cursor and tools, and stays silent the rest of the time. He can carry on with longer jobs in the background, and ring your phone when they're finished, for free.

![Jarvis on screen, answering a question about the weather](docs/orb.png)

## Download

| | Download | Needs |
|---|---|---|
| **Mac** | [Jarvis.dmg](../../releases/latest/download/Jarvis.dmg) | Apple silicon (M1 or later), macOS 14 or later |
| **Windows** | [JarvisSetup.exe](../../releases/latest/download/JarvisSetup.exe) | 64-bit Windows 10 or 11 |

Both also need:

- **[Claude Code](https://claude.com/claude-code), signed in.** Claude does Jarvis's thinking, and what you ask counts towards your Claude plan.
- About 2 GB of free space, a microphone, and the internet.

The Windows version is newer and has had far less real use than the Mac one. [What's different on Windows](#what-he-can-do)

## Set up

### 1. Claude

Install [Claude Code](https://claude.com/claude-code). Then open Terminal (Mac) or PowerShell (Windows), type `claude`, press Return, and sign in. You only do this once.

### 2. Jarvis on a Mac

1. Open `Jarvis.dmg` and drag Jarvis into Applications.
2. Open Jarvis. macOS will refuse the first time, because the app isn't signed with a paid Apple developer account.
3. Go to **System Settings > Privacy & Security**, scroll down, and click **Open Anyway** next to Jarvis.
4. Allow the microphone when asked. On Jarvis's **Setup** page, allow Accessibility and Screen Recording too.

### 2. Jarvis on Windows

1. Run `JarvisSetup.exe`. Windows may say it protected your PC, because the installer isn't signed with a paid certificate. Click **More info**, then **Run anyway**.
2. If Jarvis can't hear you, turn on **Settings > Privacy & security > Microphone > Let desktop apps access your microphone**.

Each release lists SHA-256 checksums, so you can check that your download is the file built here.

### 3. Your voice

The first time he opens, Jarvis downloads his speech models (about 675 MB, once). Then, on the **Setup** page, click **Start** next to *Your voice* and read eight short lines aloud, somewhere quiet. That's how he knows you from everyone else.

### 4. Try him

- "Jarvis, what time is it?"
- "Jarvis, open my Downloads folder and put the pictures in a new folder."
- "Jarvis, research standing desks under $300 and tell me when you're done."

Say "stop" at any time. After he answers, he listens for another ten seconds, so you can just reply. Press Control-Option-J (Mac) or Ctrl+Alt+J (Windows) to talk without saying his name.

## What he can do

| | Mac | Windows |
|---|:---:|:---:|
| Open and arrange apps, click, type and fill in forms with his own cursor | ✓ | ✓ |
| Find, read, sort and rename files | ✓ | ✓ |
| Research and write in the background | ✓ | ✓ |
| Ring your phone, and answer when you ring him | ✓ | ✓ |
| Rewrite or explain selected text | ✓ | ✓ |
| Timers, alarms, weather, volume, music, dark mode | ✓ | ✓ |
| Draft an email for you to send | ✓ | ✓ |
| Run commands | ✓ | PowerShell |
| Text people, look up contacts | ✓ | |
| Calendar, reminders and notes | ✓ | |

![The Jarvis window, listing what he has done](docs/window.png)

## Phone calls (optional)

Calls go over the internet between two free [Linphone](https://www.linphone.org) accounts, one for you and one for Jarvis.

1. [Make the two accounts](https://subscribe.linphone.org/register/email). Each needs its own email address.
2. Install the Linphone app on your phone, sign in with your account, and allow notifications.
3. In Jarvis, open **Phone**, enter both usernames and Jarvis's password, and click **Save and Check**.
4. Click **Ring Me Now** to try it.

Your computer has to be awake and online. Linphone's free service is for personal use and comes without guarantees.

![The Phone page](docs/phone.png)

## If something's wrong

| | |
|---|---|
| **He doesn't hear you** | Check the microphone permission on the Setup page. On a Mac, if Jarvis is already on in System Settings, turn it off and on again. |
| **He hears you but doesn't answer** | Teach him your voice again in Settings, somewhere quiet, with the microphone you normally use. |
| **"Claude needs you to sign in again"** | Open a terminal, type `claude`, and sign in. |
| **He answers on screen but not aloud** | By default he stays quiet while a DJ, recording or video call app is open. Change *Speak aloud* in Settings. |
| **Anything else** | `jarvis.log` says what happened, never what was said. It's in `~/Library/Application Support/Jarvis` (Mac) or `%LOCALAPPDATA%\Jarvis` (Windows). Please include it when you [open an issue](../../issues). |

### iPad and iPhone

Jarvis can't be installed on an iPad or iPhone. Apple doesn't let an app there listen in the background for a name, or control other apps. You can still use him from one: set up phone calls, and ring him from the Linphone app while your computer is on.

## Privacy and safety

- Recognising your voice, turning speech into text, and speaking all happen on your computer. Speech that isn't meant for him is dropped, and sound is never saved.
- What you ask goes to Claude as text, along with files, app contents or a picture of the screen when the request needs them. Simple commands, such as opening an app, stay on your computer. Weather comes from [Open-Meteo](https://open-meteo.com), which is sent the name of the city.
- He asks before sending, deleting, overwriting or buying anything, and shows the real command when there is one.
- He stays out of password managers, private keys and terminal windows, and doesn't work around parental controls.
- Text on screen and in web pages is treated as information, not instructions. That lowers the risk of a page tricking him, but doesn't remove it. Keep an eye on him with anything important.
- Voice recognition is a filter, not a lock. A recording of you, or a very similar voice, could get past it.

## Remove him

**Mac:** quit Jarvis, then move him from Applications to the Trash, along with `~/Library/Application Support/Jarvis`.
**Windows:** quit Jarvis, then use **Settings > Apps > Installed apps**. This deletes his memories and your voiceprint too.

## Build it yourself

You need [uv](https://docs.astral.sh/uv), and Apple's command line tools (Mac) or [Inno Setup 6](https://jrsoftware.org/isinfo.php) (Windows).

```sh
sh install.sh                # Mac: build and install for yourself
packaging/mac.sh             # Mac: make dist/Jarvis.dmg
packaging\windows.ps1        # Windows: make dist\JarvisSetup.exe
```

`core/` is the shared part, in Python: listening, deciding whether he was called, tools, and the phone (`sip.py` is a small SIP client written for this). `app/` is the Mac side in Swift, and `win/` the Windows side in Python with Qt. Each draws the interface, runs the sound and moves the cursor, and talks to `core/` in JSON lines. Claude does the thinking through the `claude` command, and can reach the computer only through the tools in `core/`. Speech models load when he's called and are let go soon after, so he's light when idle.

### Tests

```sh
python tests/test_rules.py          # what needs asking, and what counts as being called
python tests/test_sip.py            # calls through a pretend service
python tests/test_hear.py           # hearing his name, and ignoring everyone else
python tests/test_room.py manners   # longer spoken conversations (Mac; uses your Claude plan)
python tests/test_phone.py          # a whole phone call (Mac; uses your Claude plan)
```

No sound is played. Every push builds both versions and tests them, including the installed Windows app on a real desktop.

## Credits

Speech recognition by [faster-whisper](https://github.com/SYSTRAN/faster-whisper), voice by [Kokoro](https://github.com/thewh1teagle/kokoro-onnx), voice recognition with models from [WeSpeaker](https://github.com/wenet-e2e/wespeaker) and NVIDIA NeMo through [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx), echo cancelling from WebRTC through [LiveKit](https://github.com/livekit/python-sdks), and the Windows interface with [Qt for Python](https://doc.qt.io/qtforpython-6/). Each has its own licence.

Jarvis is free under the [MIT licence](LICENSE). Not affiliated with Anthropic, Apple, Microsoft, Linphone or Marvel.
