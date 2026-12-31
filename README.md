# Jarvis

A voice helper for Windows. Talk to him and Claude works the desktop: opens apps, clicks, types, finds files, sets reminders, and answers out loud in a dry British butler's voice.

He shows as one small ring on the screen. Green means he can hear you, red means the microphone is off.

## What he needs

- Windows 11 and Python 3.12
- [Claude Code](https://claude.com/claude-code), installed and signed in (`claude` does the thinking)
- `pip install -r requirements.txt`
- The Kokoro voice, looked for in `~/.faceless-videos` (`KOKORO` in `jarvis.py`)
- The speech models, downloaded once:

  ```powershell
  python -c "from faster_whisper.utils import download_model as d; d('medium.en'); d('base.en')"
  ```

  For other languages also get `medium` and `small`.
- Optional, for faster hearing: an NVIDIA card and Ollama, whose CUDA files are borrowed (`CUDA` in `jarvis.py`). Without them he uses the processor.

## Start

```powershell
pythonw jarvis.py
```

Starting him again closes him. `--muted` starts him with the microphone off. `startup.ps1` makes him start with Windows, `startup.ps1 -Remove` undoes it; it needs a desktop shortcut called "Jarvis".

| Do this | To |
|---|---|
| Just talk | Give him a task or ask a question |
| Ctrl+Alt+J, or click the ring | Mute or unmute |
| Ctrl+Alt+S | Stop what he is doing |
| "Learn my voice" | Make him ignore other people |
| "Start dictation" ... "done" | Type your words where the cursor is |
| "Read this" | Hear the highlighted text |
| "Jarvis, go to sleep" | Close him |

## Files

| File | What it does |
|---|---|
| `jarvis.py` | Listening, speaking, and the main loop |
| `hands.py` | The desktop tools Claude uses, and the programs he may never touch |
| `prompt.md` | His character and the rules for asking first |
| `look.py`, `pointer.py` | The ring and his own pointer |
| `extras.py` | Memory, routines, reminders, file search |
| `voice_id.py` | Tells your voice from others, on this PC only |
| `speaker.py` | Keeps him from hearing himself |
| `selection.py` | Reads highlighted text |
| `claude_alert.py` | Tells you when Claude Code finishes (add it as a hook in `~/.claude/settings.json`) |
| `names.txt` | App and site names to listen for, one per line |

Your own data (`about.md`, `memory.json`, `my_voice.npz`, `settings.json`, `reminders/`) stays on your PC and is ignored by git. `about.md` is optional: write in it how you work and what you like.

## Checks

```powershell
python extras_test.py
python hands_test.py
python jarvis.py --test
```

## License

[MIT](LICENSE), except `voice_id.onnx`: that is the speaker part of [Qwen3-TTS](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base), converted to ONNX, and stays under [Apache 2.0](voice_id.onnx.license.txt).
