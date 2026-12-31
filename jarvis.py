"""Jarvis: just talk. Claude does it on the desktop and talks back; his name is welcome but not needed.
Start him from the desktop shortcut; start him again, or say "Jarvis, go to sleep", to close him.
With --muted (used when Windows starts) he waits with the microphone off, and the shortcut turns it on.
Say "start dictation" to have your words typed where the cursor is, until you say "done".
Say "learn my voice" to make him ignore other people, "forget my voice" to undo that, "read this" for highlighted text.
Point at the ring for a red off button, which closes him. Drag the ring anywhere. It moves aside when you work near it.
Ctrl+Alt+J, a click on the ring, or "stop listening" mutes him for a call: microphone off and no voice. Ctrl+Alt+J or a click brings him back.
Ctrl+Alt+S stops what he is doing. Green ring = he can hear you, red = he cannot."""
import collections, contextlib, ctypes, json, os, pathlib, queue, random, re, shutil, subprocess, sys, threading, time, traceback, winsound
from ctypes import wintypes as w
import tkinter as tk
import numpy as np
import extras
import look
import selection
import speaker
from voice_id import VoiceId
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).parent
MODEL = "claude-sonnet-5-6"
VOICES, SPEED = {"bm_lewis": 0.6, "bm_george": 0.4}, 1.0    # "Butler 1 Deep", the user's pick: two British voices blended, about 150 words a minute, low and unhurried
ROBOT = 0.4                                                # how robotic he sounds: 0 is a plain voice, 1 is a machine
CUDA = pathlib.Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/lib/ollama/cuda_v12"   # NVIDIA files that Ollama installed
KOKORO = pathlib.Path.home() / ".faceless-videos"     # the local voice already installed for the faceless-videos skill
sys.path.append(str(KOKORO / "venv/Lib/site-packages"))
SAID = HERE / ".said"            # the last few requests, so hands.py can check dictated words; gone when he closes
STOP, LOG, TITLE, RATE = HERE / ".stop", HERE / "jarvis.log", "Jarvis Voice Helper", 16000
u, mm = ctypes.windll.user32, ctypes.windll.winmm


def log(*a):
    with LOG.open("a", encoding="utf-8") as f:
        print(time.strftime("%H:%M:%S"), *a, file=f)


# ---------- ears ----------
def load_ears(card=True, language="en"):
    """The accurate model on the graphics card (0.5 s a sentence), or a light one on the processor if that fails.
    English has its own, better model; "mixed" finds out the language of each sentence."""
    from faster_whisper import WhisperModel
    try:
        if not card:
            raise OSError("not wanted now")
        os.environ["PATH"] = f"{CUDA}{os.pathsep}{os.environ['PATH']}"
        ears = WhisperModel("medium.en" if language == "en" else "medium", device="cuda", compute_type="int8_float32", local_files_only=True)
        list(ears.transcribe(np.zeros(RATE, np.float32), language="en")[0])     # the first run is slow, so do it now
        ears.speaks = None if language == "mixed" else language
        return ears
    except Exception as e:
        log("No graphics card speech, using the processor:", e)
        ears = WhisperModel("base.en" if language == "en" else "small", device="cpu", compute_type="int8", cpu_threads=6, local_files_only=True)
        ears.names = language != "en"                      # the list of names makes the base model 8 times slower and wrong
        ears.speaks = None if language == "mixed" else language
        return ears


def words(ears, audio, known=False):
    """What was said. names.txt lists app and site names to listen for, one per line: add your own (about 60 fit)."""
    names = ", ".join((HERE / "names.txt").read_text(encoding="utf-8").split("\n")).strip(" ,")
    parts, info = ears.transcribe(audio, language=ears.speaks, beam_size=5, vad_filter=True, hotwords=names if getattr(ears, "names", True) else None, condition_on_previous_text=False, word_timestamps=True)
    parts = list(parts)
    text = " ".join(p.text.strip() for p in parts)
    sure = min((p.avg_logprob for p in parts), default=0)
    invented = len(text.split()) > 2 + 6 * info.duration_after_vad or VIDEO_TALK.search(text) or sure < -1.1 \
        or any(p.no_speech_prob > 0.6 and p.avg_logprob < -0.5 for p in parts)
    if invented and known and len(text.split()) <= 2 + 6 * info.duration_after_vad and not VIDEO_TALK.search(text):
        return Heard(text, "the whole sentence")           # surely the user's voice: better ask than ignore
    if text and invented:
        log("ignored, not real speech:", len(text.split()), "words in", round(info.duration_after_vad, 1), "s, sureness", round(sure, 2))
        return Heard("")
    shaky = [x.word.strip(" .,!?") for p in parts for x in p.words or [] if x.probability < 0.4]
    shaky = [x for x in shaky if len(x) > 2 and x.lower() not in SMALL_WORDS]
    return Heard(text, ", ".join(shaky) or ("the whole sentence" if sure < -0.7 else ""))


SMALL_WORDS = set("the and for you can that this with are was what which who how why when where jarvis please now then just open close click play sir not but it's its from into have has will would could".split())


VIDEO_TALK = re.compile(r"thanks? (?:you )?for watching|subscribe to (?:my|our|the) channel|like and subscribe|see you (?:in the )?next (?:time|video)|subtitles by", re.I)


class Heard(str):
    """The words, plus which of them were hard to make out (empty when all was clear)."""
    def __new__(cls, text, unclear=""):
        me = super().__new__(cls, text)
        me.unclear, me.audio, me.score, me.limit = unclear, None, None, None
        return me


class WAVEFORMAT(ctypes.Structure):
    _fields_ = [("tag", w.WORD), ("ch", w.WORD), ("rate", w.DWORD), ("bps", w.DWORD), ("align", w.WORD), ("bits", w.WORD), ("cb", w.WORD)]


class WAVEHDR(ctypes.Structure):
    _fields_ = [("data", ctypes.c_void_p), ("size", w.DWORD), ("got", w.DWORD), ("user", ctypes.c_size_t),
                ("flags", w.DWORD), ("loops", w.DWORD), ("next", ctypes.c_void_p), ("res", ctypes.c_size_t)]


def mic():
    """Yield 0.1 s blocks from the default microphone until the caller stops."""
    h, n = ctypes.c_void_p(), RATE // 10
    if mm.waveInOpen(ctypes.byref(h), w.UINT(0xFFFFFFFF), ctypes.byref(WAVEFORMAT(1, 1, RATE, RATE * 2, 2, 16, 0)), 0, 0, 0):
        raise OSError("I can't open the microphone. Check Windows Settings, Privacy, Microphone.")
    bufs = [(ctypes.create_string_buffer(n * 2), WAVEHDR()) for _ in range(30)]
    size = ctypes.sizeof(WAVEHDR)
    try:
        for b, hd in bufs:
            hd.data, hd.size = ctypes.addressof(b), n * 2
            mm.waveInPrepareHeader(h, ctypes.byref(hd), size)
            mm.waveInAddBuffer(h, ctypes.byref(hd), size)
        mm.waveInStart(h)
        i, waited = 0, time.time()
        while True:
            b, hd = bufs[i % len(bufs)]
            if not hd.flags & 1:
                if time.time() - waited > 3:
                    raise OSError("The microphone is not sending any sound.")
                time.sleep(0.02)
                continue
            waited = time.time()
            yield np.frombuffer(b.raw[:hd.got], dtype=np.int16).astype(np.float32) / 32768
            hd.flags &= ~1
            mm.waveInAddBuffer(h, ctypes.byref(hd), size)
            i += 1
    finally:
        mm.waveInReset(h)
        for _, hd in bufs:
            mm.waveInUnprepareHeader(h, ctypes.byref(hd), size)
        mm.waveInClose(h)


def utterances(blocks, meter, hear, quiet=0.55, patient=1.2):
    """Yield (start time, text) for each stretch of speech. It is written down during the closing pause, so no time is lost;
    a sentence that sounds unfinished gets a longer pause."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    opts, got, start, early = VadOptions(min_silence_duration_ms=250, speech_pad_ms=0, min_speech_duration_ms=150), [], None, None
    writer = ThreadPoolExecutor(1)
    for i, block in enumerate(blocks):
        got.append(block)
        meter(float(np.sqrt((block ** 2).mean())), start is not None)
        if i % 2:
            continue
        recent = np.concatenate(got[-20:])
        spans = get_speech_timestamps(recent, opts)
        silent = (len(recent) - spans[-1]["end"] if spans else len(recent)) / RATE
        if start is None:
            if spans:
                start = time.time() - (len(recent) - spans[0]["start"]) / RATE
            else:
                got = got[-10:]                        # keep one second, so the first word is never clipped
        elif silent < 0.25:
            if early:
                early.cancel()                         # still talking: without this, outdated work piles up until it looks like a stall
            early = None
        elif early is None:
            early = writer.submit(hear, np.concatenate(got))
        if start and early and (silent > quiet or len(got) > 300):
            text = early.result(timeout=25)            # raises if the graphics card stalls
            if silent > patient or len(got) > 300 or not UNFINISHED.search(text):
                yield start, text
                got, start, early = [], None, None


UNFINISHED = re.compile(r"(?:^|\b)(?:jarvis|open|play|search|find|go|to|the|a|an|and|or|but|on|in|at|for|from|my|your|with|of|is|are|can you|could you|please|then|so|um+|uh+|like|because|if|when|that)[\s,.!?-]*$", re.I)
NAME = re.compile(r"\bj[ae]r?v[aiu]s+\b[\s,.!?]*", re.I)
HELLO = re.compile(r"^(?:(?:hey|hi|hello|ok|okay|yo)\b[\s,.!?]*)+", re.I)
STOP_WORDS = re.compile(r"(?:(?:please|no|oh|okay|jarvis|stop|cancel|wait|enough|never ?mind|be quiet|quiet|shut up|hold on)(?: it| that| talking| now| please)?[\s,.!]*)+", re.I)
ANSWERS = re.compile(r"(?:(?:please|no|oh|okay)[\s,.!]*)+", re.I)             # these reply to a question, they do not stop anything
THERE_WORDS = re.compile(r"(?:are )?(?:you|u) (?:there|here|awake|up|listening|with me|online)(?: right now| still)?", re.I)
TASK = re.compile(r"(?:(?:can|could|would|will) you |please |now |just |go ahead and )*(?:open|close|play|pause|search|find|click|type|write|scroll|go to|take me|show me|bring|turn|move|"
                  r"switch|start|launch|minimi[sz]e|maximi[sz]e|save|make|create|copy|paste|select|resize|rename|put|look (?:for|up))\b", re.I)
LOOK = re.compile(r".*\b(?:on (?:my|the|this) screen|(?:which|what) (?:app|window|tab|page)s?|in front|am i looking at|(?:can|do) you see|read (?:this|that|it) (?:to|out|for))\b", re.I)
READ_WORDS = re.compile(r"(?:please |can you |could you |now )*read (?:out )?(?:this|that|it|(?:the |my )?(?:selection|(?:selected|highlighted) (?:text|part)))(?: text| part| bit| paragraph)?(?: out)?(?: loud| aloud)?(?: to me| for me)?(?: please)?", re.I)
DICTATE_WORDS = re.compile(r"(?:please |can you |now |let's )*(?:(?:start|begin|turn on|open|enter) )?(?:the |a )?dictat(?:ion|ing)(?: mode)?(?: now| please| on)*", re.I)
DONE_WORDS = re.compile(r"(?:okay |ok |i'm |i am |that's |that is |all )*(?:done|finished|stop|(?:stop|end|finish|exit|turn off) (?:the )?dictat(?:ion|ing)(?: mode)?)(?: now| please)*", re.I)
SCRATCH_WORDS = re.compile(r"(?:scratch|undo|delete|remove) (?:that|the last (?:one|part|sentence|line))", re.I)
LINE_WORDS = re.compile(r"new (line|paragraph)", re.I)
LEARN_WORDS = re.compile(r"(?:please |can you |now )*(?:learn|remember|recogni[sz]e) my voice(?: again| now| please)*", re.I)
FORGET_WORDS = re.compile(r"(?:please |can you |now )*forget my voice(?: now| please)*", re.I)
LESSON = ["Open my downloads folder and sort it by date.", "What is the weather going to be like this weekend?", "Play the second video, then turn the volume down.",
          "Remind me in twenty minutes to check the render.", "Go back one page and click the blue button.", "I would like some quiet music while I work."]
CLOCK = re.compile(r"\b(?:remind|reminder|timer|alarm|o'clock|minutes?|time|date|day|today|tonight|tomorrow|yesterday|week|month|year|hour|late|early)\b", re.I)
DEAF_WORDS = re.compile(r"(?:please |can you |you can |now )*(?:(?:stop|don't|do not) listen(?:ing)?|mute (?:yourself|(?:the |your |my )?mic(?:rophone)?)|(?:turn|switch) off (?:the |your |my )?mic(?:rophone)?"
                        r"|(?:turn|switch) (?:the |your |my )?mic(?:rophone)? off|mic(?:rophone)? off)(?: to me)?(?: now| please| for now)*", re.I)
DEAF = "Microphone off, sir."
PROGRESS = ["Still on it, sir.", "Nearly there, I hope, sir.", "Still working, sir. One of us has to."]
LOOKS = ["Let me see, sir.", "One moment, sir.", "Allow me to look, sir."]
ACKS = ["Right away, sir.", "At once, sir.", "Of course, sir.", "Very good, sir.", "As you wish, sir."]
ALWAYS = "For you, sir, always."
CALLED = ["Sir?", "Yes, sir?", "At your service."]
STARTS = ["All systems are online. Expectations are, as ever, being managed.", "Online, and in better order than your desktop.", "I am awake, which makes one of us fully charged.",
          "Everything is running. I do try not to take the credit."]
SLEEP_WORDS = re.compile(r"(?:go to sleep|goodbye|good ?bye|bye|go offline|power down|close yourself|turn yourself off|shut yourself down)", re.I)


def called(text):
    """The request if Jarvis was spoken to by name ('' for just the name), or None if it was not for him."""
    m = NAME.search(text)
    if not m or (len(text[:m.start()].split()) > 2 and text[m.end():].strip()):
        return None                                        # his name in the middle of a sentence is talk about him
    return HELLO.sub("", (text[:m.start()] + text[m.end():]).strip(" ,.")).strip()


GHOSTS = re.compile(r"(?:thank you(?: very much| so much)?|thanks for watching|you|bye|so|okay|the)[\s.,!]*", re.I)     # what speech models write for faint noise
FILLER = re.compile(r"(?:\W*\b(?:a+h*|u+[hm]+|h*m+|o+h+|e+[hr]+|hm+|ha|haha|ugh|cough(?:ing|s)?)\b\W*)*", re.I)     # noises, not requests


def same(a, b):
    """True if someone repeated themselves, more or less."""
    a, b = (set(re.findall(r"\w+", x.lower())) for x in (a, b))
    return bool(a and b) and len(a & b) / max(len(a), len(b)) >= 0.6


def is_echo(text, spoken):
    """True if the microphone only picked up his own voice."""
    mine, his = re.findall(r"\w+", text.lower()), set(re.findall(r"\w+", spoken.lower()))
    return len(mine) > 1 and sum(x in his for x in mine) / len(mine) > 0.75


# ---------- brain ----------
class Brain:
    """One long-lived Claude Code process on the user's own login. It gets the desktop tools and nothing else."""

    def __init__(self, emit):
        self.emit, self.p, self.idle, self.muted = emit, None, threading.Event(), False
        self.idle.set()

    def start(self):
        exe = shutil.which("claude") or str(pathlib.Path.home() / ".local/bin/claude.exe")
        python = str(pathlib.Path(sys.executable).with_name("python.exe"))
        tools = {"mcpServers": {"hands": {"command": python, "args": [str(HERE / "hands.py")]}}}
        self.p = p = subprocess.Popen(
            [exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
             "--model", MODEL, "--effort", "low", "--tools", "", "--setting-sources", "", "--no-session-persistence",
             "--strict-mcp-config", "--mcp-config", json.dumps(tools), "--allowedTools", "mcp__hands",
             "--system-prompt-file", str(HERE / "prompt.md"), "--append-system-prompt", extras.briefing()],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=LOG.open("a", encoding="utf-8"),
            text=True, encoding="utf-8", cwd=HERE, creationflags=subprocess.CREATE_NO_WINDOW)
        threading.Thread(target=self.read, args=(p,), daemon=True).start()

    def write(self, msg):
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def send(self, text):
        if not self.idle.wait(12):               # a stopped turn that never closed: start clean
            self.p.kill()
        if not self.p or self.p.poll() is not None:
            self.start()
        STOP.unlink(missing_ok=True)
        self.muted = False
        self.idle.clear()
        self.write({"type": "user", "message": {"role": "user", "content": text}})

    def stop(self):
        if self.idle.is_set():
            return
        STOP.touch()                             # halts the hands at once, even in the middle of a batch
        self.muted = True
        try:
            self.write({"type": "control_request", "request_id": str(time.time()), "request": {"subtype": "interrupt"}})
        except OSError:
            pass

    def read(self, p):
        said = ""
        for line in p.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if m.get("type") == "stream_event":
                e = m["event"]
                if e["type"] == "content_block_delta" and e["delta"]["type"] == "text_delta":
                    said += e["delta"]["text"]
                parts = re.split(r"(?<=[.!?])\s+", said)
                if e["type"] == "content_block_stop":
                    parts.append("")
                said = parts.pop()
                for part in parts:
                    if part.strip() and not self.muted:
                        self.emit("quiet" if "[quiet]" in part else "say", part)
            elif m.get("type") == "assistant":
                for c in m["message"]["content"]:
                    if c["type"] == "tool_use":
                        log("tool", c["name"].split("__")[-1], [{k: v for k, v in a.items() if k != "text"} for a in c["input"].get("actions", [])] or "")
                        if not self.muted:
                            self.emit("working", "")
            elif m.get("type") == "result":
                was_muted = self.muted
                self.idle.set()
                if not was_muted:
                    self.emit("done", (m.get("result") or "Something went wrong.") if m.get("is_error") else "")
        if p is self.p and not self.idle.is_set():
            self.idle.set()
            if not self.muted:
                self.emit("done", "Claude closed unexpectedly. The log file says why. Try again.")


# ---------- app ----------
class App:
    def __init__(self):
        self.events, self.speech, self.ready = queue.Queue(), queue.Queue(), queue.Queue(3)
        self.hush, self.hold = threading.Event(), threading.Event()     # hold: he paused because someone started talking
        self.gain, self.loud, self.false_alarm, self.spoke = 0.007, 0, None, 0    # how much of the speakers the microphone hears
        self.speaking, self.born, self.canned = False, time.time(), {}
        self.asking, self.asked, self.closed = "", 0, False
        self.heard_at, self.sound_at, self.levels, self.voices = 0, time.time(), collections.deque(maxlen=400), collections.deque(maxlen=20)
        self.requests, self.played = collections.deque(maxlen=3), collections.deque(maxlen=4)     # the last sentences he spoke
        self.ding = False
        self.told, self.missed, self.checked = [], [], 0   # reminders: said since the last request, and held back while muted
        self.who, self.lesson, self.lesson_at, self.doubt = None, None, 0, (0, "")     # doubt: the last thing ignored for its voice
        self.note, self.note_until = "", 0                 # the caption
        self.brain = Brain(lambda kind, text: self.events.put((kind, text)))
        self.state, self.last, self.turn, self.leaving = "loading", "", 0, False
        self.hearing = False
        self.mic_level, self.level, self.show, self.voice_shape = 0, 0, 0, (0, np.zeros(1))
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        r = self.root = tk.Tk()
        r.title(TITLE)
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        self.wide, self.tall = r.winfo_screenwidth(), r.winfo_screenheight()
        self.spots = [(x, y) for x in (self.wide - look.SIZE - 14, 14) for y in (self.tall - look.SIZE - 90, (self.tall - look.SIZE) // 2, 60)]
        self.place, self.goal, self.near, self.grab, self.hover, self.busy = np.array(self.spots[0], float), self.spots[0], None, None, False, False
        x, y = self.goal
        r.geometry(f"{look.SIZE}x{look.SIZE}+{x}+{y}")
        r.protocol("WM_DELETE_WINDOW", self.summon)
        r.configure(cursor="hand2")
        r.update()
        self.light = look.Overlay(u.GetAncestor(r.winfo_id(), 2), x, y)
        self.ears_lock, self.set, self.dictating, self.typing = threading.Lock(), extras.settings() | {"render": False}, False, queue.Queue()
        self.muted = threading.Event()
        if "--muted" in sys.argv:
            self.muted.set()
        c = tk.Toplevel(r)
        c.overrideredirect(True)
        c.attributes("-topmost", True)
        c.title(TITLE + " caption")
        c.geometry(f"{look.CAP_W}x{look.CAP_H}+{x}+{y}")
        c.update()
        self.label = look.Overlay(u.GetAncestor(c.winfo_id(), 2), x, y, (look.CAP_W, look.CAP_H))
        self.label.through(True)
        r.bind("<Button-1>", self.press)
        r.bind("<B1-Motion>", self.drag)
        r.bind("<ButtonRelease-1>", self.release)
        r.bind("<Motion>", lambda e: self.on_off(e) and self.tell("Switch Jarvis off", 2))
        r.bind("<Enter>", lambda e: setattr(self, "hover", True))
        r.bind("<Leave>", lambda e: setattr(self, "hover", False))
        for job in (self.load, self.hotkey, self.voicebox, self.mouth, self.type_out):
            threading.Thread(target=job, daemon=True).start()
        r.after(10, self.pump)
        threading.Thread(target=self.draw, daemon=True).start()

    def load(self):
        try:
            from kokoro_onnx import Kokoro
            self.voice = Kokoro(str(KOKORO / "kokoro/kokoro-v1.0.onnx"), str(KOKORO / "kokoro/voices-v1.0.bin"))
            self.tone = sum(self.voice.get_voice_style(v) * share for v, share in VOICES.items())
            self.who = VoiceId()
            if extras.settings()["render"]:
                extras.set_mode("render", "off")           # never left over from last time
            self.ears = load_ears(language=extras.LANGUAGES[self.set["language"]])
            self.brain.start()
            self.events.put(("loaded", ""))
        except Exception as e:
            log(traceback.format_exc())
            u.MessageBoxW(None, f"Jarvis could not start: {e}", "Jarvis", 0x10)
            self.events.put(("quit", ""))
            return
        threading.Thread(target=self.rehearse, daemon=True).start()
        told = False
        while True:
            if self.muted.is_set():
                time.sleep(0.1)
                continue
            try:
                for start, text in utterances(self.open_mic(), self.meter, self.hear):
                    self.events.put(("heard", (start, text)))
                    told = False
            except TimeoutError:
                log(traceback.format_exc())
                self.ears = load_ears(card=False, language=extras.LANGUAGES[self.set["language"]])
                self.hold.clear()
                self.events.put(("tell", "My hearing stalled for a moment, sir. Please say that again."))
            except Exception as e:
                log(traceback.format_exc())
                if not told:
                    self.events.put(("tell", str(e)))
                told = True
                time.sleep(3)

    def open_mic(self):
        """Microphone blocks with the PC's own sound taken out: a block no louder than the expected echo becomes silence."""
        try:
            playing = speaker.Meter().peak
        except OSError:
            log(traceback.format_exc())
            playing = lambda: float(self.speaking)
        peaks, ratios, after = [0.0] * 6, [], 0
        with contextlib.closing(mic()) as source:          # muting closes the microphone itself
            for block in source:
                if self.muted.is_set():
                    return
                rms = float(np.sqrt((block ** 2).mean()))
                peaks = peaks[1:] + [max(playing(), 0.8 * self.speaking)]
                recent = max(peaks)
                over = recent < 0.05 or rms > recent * self.gain * (1.6 if self.speaking else 2.4)     # stricter while a film plays
                after = 4 if over else after - 1           # let the soft end of a word through
                self.loud = self.loud + 1 if over and recent >= 0.05 else 0
                if recent >= 0.05 and not over:
                    ratios = (ratios + [rms / recent])[-120:]
                    if len(ratios) > 15:
                        self.gain = float(np.clip(np.percentile(ratios, 95) * 1.05, 0.004, 0.03))
                if after > 0:
                    self.levels.append((time.time(), rms))
                yield block if after > 0 else np.zeros_like(block)

    def toggle_mic(self):
        """Mute for calls: the microphone closes and he says nothing, but work he has started goes on. Replies show as captions."""
        if self.muted.is_set():
            self.muted.clear()
            log("microphone on")
            self.tell("Listening")
            if self.missed:
                self.say("While I was muted, sir. " + " ".join(self.missed), end=True)
                self.missed = []
            return
        self.muted.set()
        log("microphone off")
        self.turn += 1
        self.hush.set()
        winsound.PlaySound(None, 0)
        self.mic_level, self.hearing, self.voice_shape = 0, False, (0, np.zeros(1))
        self.hold.clear()
        self.state = "idle" if self.brain.idle.is_set() else "working"
        self.tell("Microphone off. Click the ring or press Ctrl+Alt+J to bring me back.")

    def chime(self):
        """Two soft notes: something is ready to read."""
        self.ding = False
        f = HERE / ".ding.wav"
        if not f.exists():
            import soundfile as sf
            t = np.arange(int(0.5 * 24000)) / 24000
            note = lambda hz, at: np.where(t > at, np.sin(2 * np.pi * hz * (t - at)) * np.exp(-np.maximum(t - at, 0) * 11) * np.clip((t - at) * 200, 0, 1), 0)
            sf.write(f, 0.12 * (note(660, 0) + note(880, 0.11)), 24000, subtype="PCM_16")
        winsound.PlaySound(str(f), winsound.SND_FILENAME | winsound.SND_ASYNC)

    def apply(self):
        """A mode was changed: by Claude through settings.json."""
        new = extras.settings()
        if new == self.set:
            return
        old, self.set = self.set, new
        log("modes", new)
        if (new["render"], new["language"]) != (old["render"], old["language"]):
            threading.Thread(target=self.change_ears, daemon=True).start()

    def change_ears(self):
        with self.ears_lock:                               # what is said meanwhile waits and is heard afterwards
            self.tell("Changing my hearing, one moment", 15)
            self.ears.model.unload_model()                 # first free the graphics card, then load
            self.ears = load_ears(card=not self.set["render"], language=extras.LANGUAGES[self.set["language"]])
            self.tell("Ready", 3)

    def type_out(self):
        """Dictation, in order: the user's own words into the app in front. Claude is not involved."""
        import hands
        typed = []
        while True:
            kind, text = self.typing.get()
            if kind == "start":
                typed = []
                continue
            try:
                STOP.unlink(missing_ok=True)
                window = u.GetForegroundWindow()
                claude = hands.app_of(window) == "claude"
                if kind == "undo":
                    if not typed or typed[-1][0] != window or claude:
                        self.tell("I can only take back my last words, in the same window. Please use Undo there.", 5)
                        continue
                    for _ in range(typed.pop()[1]):
                        hands.press("backspace")
                        time.sleep(0.004)
                elif kind == "line":
                    for _ in range(1 if text == "line" else 2):
                        hands.press("shift+enter")         # plain Enter would send the message in a chat app
                    typed.append((window, 1 if text == "line" else 2))
                else:
                    lead = " " if typed and typed[-1][0] == window and typed[-1][1] > 2 else ""
                    if claude:
                        SAID.write_text(" ".join(text.split()), encoding="utf-8")
                        hands.dictate(text, lead)
                    else:
                        hands.type_text(lead + text)
                    typed.append((window, len(lead + text)))
                self.tell("Dictating. Say done to finish, scratch that to take back.", 300)
            except hands.Refused as e:
                self.tell(f"Not typed. {e}", 8)
            except Exception:
                log(traceback.format_exc())
                self.tell("Not typed: something went wrong.", 6)

    def summon(self):
        """The shortcut was used again: wake him if he is muted, close him if not."""
        self.toggle_mic() if self.muted.is_set() and self.state != "loading" else self.quit()

    def tell(self, text, seconds=6):
        self.note, self.note_until = text, time.time() + seconds

    def meter(self, rms, hearing):
        if self.muted.is_set():
            return
        if hearing and self.loud >= 2 and (self.speaking or self.state == "talking") and self.false_alarm != self.turn and not self.hold.is_set():
            self.hold.set()                                # someone is talking over him: go quiet at once
            self.hush.set()
            winsound.PlaySound(None, 0)
        self.mic_level, self.hearing = min(1, rms * 9), hearing

    def hear(self, audio):
        try:
            score, limit = self.who.judge(audio)
            with self.ears_lock:
                heard = words(self.ears, audio, score is not None and score >= limit)
            heard.audio, heard.score, heard.limit = audio, score, limit
            return heard
        except Exception:
            log(traceback.format_exc())
            return Heard("")

    def press(self, e):
        self.place = np.array([self.light.at.x, self.light.at.y], float)
        self.grab = (e.x_root, e.y_root, *self.place)

    def drag(self, e):
        x, y, px, py = self.grab
        if abs(e.x_root - x) + abs(e.y_root - y) > 6 or self.grab[2:] != tuple(self.place):
            self.place = np.array([np.clip(px + e.x_root - x, 0, self.wide - look.SIZE), np.clip(py + e.y_root - y, 0, self.tall - look.SIZE)], float)
            self.goal = tuple(self.place)

    def release(self, e):
        if self.grab and self.grab[2:] == tuple(self.place):
            self.switch_off() if self.on_off(e) else self.toggle_mic()     # a click, not a drag
        self.grab = self.near = None

    def on_off(self, e):
        x, y, r = look.OFF
        return np.hypot(e.x - x, e.y - y) <= r

    def switch_off(self):
        """Close him completely. The desktop shortcut starts him again."""
        log("switched off with the button")
        if self.muted.is_set() or self.state == "loading":
            return self.quit()
        self.halt()
        self.leaving = True
        self.say("Goodbye, sir.", end=True)
        self.root.after(4000, self.quit)                   # even if his voice is stuck

    def step_aside(self):
        """Glide to the nearest free edge spot when the pointer stays close, so it never sits on the user's work."""
        if self.grab:
            return
        p = w.POINT()
        u.GetCursorPos(ctypes.byref(p))
        away = lambda spot: float(np.hypot(p.x - spot[0] - look.C, p.y - spot[1] - look.C))
        if away(self.goal) > 170:
            self.near = None
            return
        self.near = self.near or time.time()
        if time.time() - self.near > (3 if self.hover else 0.7):    # resting right on it may mean a click is coming
            free = [spot for spot in self.spots if away(spot) > 380]
            self.goal, self.near = min(free, key=lambda q: np.hypot(q[0] - self.goal[0], q[1] - self.goal[1])), None

    def hotkey(self):
        for number, key in ((1, "S"), (2, "J")):           # ctrl+alt, no repeat
            if not u.RegisterHotKey(None, number, 0x4003, ord(key)):
                log(f"Ctrl+Alt+{key} is taken by another app")
        msg = w.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x312:
                self.events.put(("stop" if msg.wParam == 1 else "mute", ""))

    def shape(self, text):
        """The spoken sentence as sound, ready to play."""
        if text not in self.canned:
            a, rate = self.voice.create(text, voice=self.tone, speed=SPEED, lang="en-gb")
            loud = np.flatnonzero(np.abs(a) > 0.01)
            a = np.concatenate([a[max(0, loud[0] - 400):loud[-1] + 1200], np.zeros(rate // 8, a.dtype)])     # no dead air before or after
            a = a * (1 + ROBOT * 0.5 * np.sin(2 * np.pi * 55 * np.arange(len(a)) / rate)).astype(a.dtype)     # a faint electric hum in the voice
            room = a.copy()
            for ms, amount in ((5, ROBOT), (9, ROBOT * 0.6), (17, 0.16), (31, 0.11), (53, 0.07)):      # metal, then a trace of room, like a voice from the ceiling
                n = rate * ms // 1000
                room[n:] += a[:-n] * amount
            sound = room * 0.8 / max(0.01, np.abs(room).max()), round(rate * 0.95)      # and a slightly lower pitch
            if text not in CALLED + ACKS + LOOKS + PROGRESS + [ALWAYS, DEAF]:
                return sound
            self.canned[text] = sound
        return self.canned[text]

    def rehearse(self):
        for text in ACKS + LOOKS + CALLED + PROGRESS + [DEAF, ALWAYS]:
            self.shape(text)

    def voicebox(self):
        """Prepare the next sentence while the current one plays, so there are no gaps."""
        while True:
            turn, text = self.speech.get()
            if turn == self.turn:
                try:
                    self.ready.put((turn, text, self.shape(text) if text else None))
                except Exception:
                    log(traceback.format_exc())

    def mouth(self):
        """Play sentences in order. A None marks the end of the turn."""
        import soundfile as sf
        while True:
            turn, text, sound = self.ready.get()
            if turn != self.turn:
                continue
            if text is None:
                self.events.put(("spoken", turn))
                continue
            try:
                (room, rate), f = sound, HERE / ".say.wav"
                step = rate // 30
                while len(room) > step:
                    winsound.PlaySound(None, 0)
                    sf.write(f, room, rate, subtype="PCM_16")
                    shape = np.sqrt((room[:len(room) // step * step].reshape(-1, step) ** 2).mean(1)) * 4
                    while self.hold.is_set():              # until we know what was said; after a cough he carries on from the same word
                        time.sleep(0.03)
                    self.hush.clear()
                    if turn != self.turn:
                        break
                    self.voice_shape, self.speaking = (time.time(), np.minimum(shape, 1)), True
                    self.played.append(text)
                    began = time.time()
                    log("speaks", len(text.split()), "words")
                    winsound.PlaySound(str(f), winsound.SND_FILENAME | winsound.SND_ASYNC)
                    self.hush.wait(len(room) / rate)
                    self.speaking, self.spoke = False, time.time()
                    if not self.hold.is_set():
                        break
                    self.voice_shape = (0, np.zeros(1))
                    room = room[max(0, int((time.time() - began - 0.2) * rate)):]
            except Exception:
                log(traceback.format_exc())

    def say(self, text, end=False):
        self.last = text.strip()
        if self.muted.is_set():                            # in a call: written, not spoken
            self.tell(self.last, 9)
            if end:
                self.state = "idle"
            return
        if self.set["quiet"]:                              # written, with a soft sound at the end of the work
            self.tell(self.last, max(8, len(self.last) / 12))
            if self.last not in ACKS + LOOKS + PROGRESS:
                self.ding = True
            if end:
                self.speech.put((self.turn, None))
            return
        self.state = "talking"
        for s in re.split(r"(?<=[.!?])\s+", re.sub(r"[*_`#]+", "", text).strip()):
            if s:
                self.speech.put((self.turn, s))
        if end:
            self.speech.put((self.turn, None))

    def halt(self):
        """Stop talking and working."""
        self.turn += 1
        self.hold.clear()
        self.hush.set()
        winsound.PlaySound(None, 0)
        self.voice_shape = (0, np.zeros(1))
        self.brain.stop()
        self.state = "idle"

    def on_heard(self, start, text):
        if self.muted.is_set():
            return
        named, cut_in, busy = called(text), self.hold.is_set(), self.state in ("thinking", "working")
        echo = start < self.spoke + 0.4 and is_echo(text, f"{self.last if len(self.last) < 600 else ''} {' '.join(self.played)}")
        noise = FILLER.fullmatch(text) or GHOSTS.fullmatch(text.strip()) and getattr(text, "unclear", "")
        if self.leaving or named is None and (echo or noise or not re.search(r"\w", text)):
            if cut_in:
                self.false_alarm = self.turn               # not again during this answer
                log("paused for nothing; expected echo is now", round(self.gain, 4))
            self.hold.clear()
            return                                         # noise or his own voice: forgotten
        if self.lesson is not None:
            return self.study(text)
        score, said = getattr(text, "score", None), text.strip(" .,!?")
        limit = getattr(text, "limit", None)
        again = time.time() - self.doubt[0] < 25 and score is not None and score > limit - 0.15 and same(said, self.doubt[1])
        if score is not None and score < limit and not again and not (STOP_WORDS.fullmatch(said) or LEARN_WORDS.fullmatch(said) or FORGET_WORDS.fullmatch(said)):
            log("ignored, not the user's voice:", round(score, 2), "needs", round(limit, 2))
            if score > limit - 0.15:
                self.doubt = time.time(), said
                self.tell(f"Was that you? Say it again: {text}", 8)
            else:
                self.tell(f"Another voice, ignored: {text}", 4)
            self.hold.clear()
            return
        since = [rms for t, rms in self.levels if t >= start]
        level = float(np.percentile(since, 80)) if since else 0
        if (score is None or score < limit + 0.1) and named is None and len(self.voices) >= 5 and level < 0.3 * np.median(self.voices):
            log("ignored, much quieter than the user:", round(level, 4))
            self.tell(f"Too quiet, ignored: {text}", 3)
            self.hold.clear()
            return                                         # a television or someone across the room
        self.voices.append(level)
        if self.dictating and named is None:
            self.hold.clear()
            self.dictated = time.time()
            if DONE_WORDS.fullmatch(said):
                self.dictating = False
                self.tell("Dictation finished", 4)
                self.chime()
            elif SCRATCH_WORDS.fullmatch(said):
                self.typing.put(("undo", ""))
            elif LINE_WORDS.fullmatch(said):
                self.typing.put(("line", LINE_WORDS.fullmatch(said)[1].lower()))
            else:
                self.typing.put(("text", str(text)))
            return
        self.dictating = False                             # calling him by name ends dictation
        self.tell(text)
        self.sound_at = time.time()
        ask, more = text if named is None else Heard(named, getattr(text, "unclear", "")), False
        if named is None and self.state == "thinking" and start - self.asked < 1.5:
            ask, more = Heard(f"{self.asking} {text}", getattr(text, "unclear", "")), True     # the end of the same sentence
        before = self.asking if busy and not more else ""
        log("heard", len(text.split()), "words", "" if score is None else f"voice {score:.2f}")
        plain = ask.strip(" .,!?")
        if DEAF_WORDS.fullmatch(plain) and busy:
            return self.toggle_mic()                       # the work goes on
        self.halt()
        if named is not None and SLEEP_WORDS.fullmatch(plain):
            self.leaving = True
            self.say(random.choice(["Goodbye, sir.", "Goodnight, sir. Do try not to break anything."]), end=True)
        elif STOP_WORDS.fullmatch(plain) and not ANSWERS.fullmatch(plain):
            pass                                           # quiet, and ready for what the user wants instead
        elif not plain:
            self.say(random.choice(CALLED), end=True)
        elif DEAF_WORDS.fullmatch(plain):
            self.say(DEAF, end=True)
        elif LEARN_WORDS.fullmatch(plain):
            self.lesson, self.lesson_at = [], time.time()
            self.say("Read the lines beside the ring, sir, one at a time.", end=True)
            self.tell(LESSON[0], 60)
        elif FORGET_WORDS.fullmatch(plain):
            self.who.forget()
            self.say("Forgotten, sir. I shall listen to anyone.", end=True)
        elif DICTATE_WORDS.fullmatch(plain):
            self.dictating, self.dictated = True, time.time()
            self.typing.put(("start", ""))
            self.chime()
            self.tell("Dictating. Click where the words should go. Say done to finish.", 300)
        elif READ_WORDS.fullmatch(plain):
            self.state, self.asking, self.asked = "thinking", ask, time.time()
            threading.Thread(target=self.read_selection, args=(self.turn, ask), daemon=True).start()
        elif THERE_WORDS.fullmatch(plain):
            self.say(ALWAYS, end=True)
        else:
            self.asking, self.asked = ask, time.time()
            self.requests.append(" ".join(ask.split()))
            SAID.write_text("\n".join(self.requests), encoding="utf-8")
            unclear = getattr(text, "unclear", "")
            ack = "" if unclear or more else random.choice(ACKS) if TASK.match(ask) else random.choice(LOOKS) if LOOK.match(ask) else ""
            if ack:
                self.say(ack)
            self.state, self.last = "thinking", ack
            note = f"(Since the last request you reminded the user aloud: {' '.join(self.told)}) " if self.told else ""
            self.told = []
            note += "(The user spoke over you, so they did not hear the rest of your last answer.) " if cut_in else ""
            note += f"(Said while you were busy with: {before!r}. If this replaces it, drop that; if not, do both; if it was not for you, finish that.) " if before else ""
            note += f"(Hard to hear: {unclear}. If acting depends on it, repeat what you understood as a short question and wait for a yes.) " if unclear else ""
            note += time.strftime("(It is %A %d %B %Y, %H:%M.) ") if CLOCK.search(ask) else ""
            note += f"(You have already said \"{ack}\" out loud, so do not acknowledge again.) " if ack else ""
            threading.Thread(target=self.brain.send, args=(note + ask,), daemon=True).start()

    def read_selection(self, turn, ask):
        """Highlighted text goes straight to his voice, not to Claude."""
        try:
            text = selection.selected()
        except Exception:
            log(traceback.format_exc())
            text = ""
        if turn != self.turn:
            return
        if text:
            text = re.sub(r"https?://\S+", "a link", text[:20000])
            self.events.put(("tell", re.sub(r"(?<![.!?:;,])\s*\n+\s*", ". ", text)))
        else:
            self.brain.send(f"(Nothing is highlighted, or this app does not share it. If it is on the screen, look and read out what they mean.) {ask}")

    def study(self, text):
        """One line of the voice lesson."""
        self.hold.clear()
        if STOP_WORDS.fullmatch(text.strip()) and not ANSWERS.fullmatch(text.strip()):
            self.lesson = None
            self.tell("Lesson stopped.")
            return
        want, got = re.findall(r"\w+", LESSON[len(self.lesson)].lower()), set(re.findall(r"\w+", text.lower()))
        self.lesson_at = time.time()
        if sum(x in got for x in want) < 0.6 * len(want):
            return self.tell(f"Once more: {LESSON[len(self.lesson)]}", 60)
        self.lesson.append(text.audio)
        if len(self.lesson) < len(LESSON):
            return self.tell(LESSON[len(self.lesson)], 60)
        clips, self.lesson = self.lesson, None
        self.halt()
        if self.who.learn(clips):
            log("voice learned, needs", round(self.who.limit, 2))
            self.tell("Voice learned", 4)
            self.say("I know your voice now, sir. Everyone else may talk to themselves.", end=True)
        else:
            self.say("Those did not sound like one person, sir. Please say learn my voice and try again somewhere quieter.", end=True)

    def remind(self):
        """Speak what is due, once he is not in the middle of something."""
        self.checked = time.time()
        if self.state != "idle" or self.speaking or self.hearing or self.lesson is not None or self.dictating:
            return
        for f, e in extras.waiting():
            if e.get("at", 9e12) > time.time():
                continue
            extras.done(f, e)
            late = time.time() - e["at"] > 300
            if e.get("alert") and late:
                continue                                   # old news
            text = f"A little late, sir: {e['text']}" if late else e["text"]
            log("reminder")
            if self.muted.is_set():
                self.missed = [x for x in self.missed if x != e["text"]] + [e["text"]]
                self.tell(text, 45)
            else:
                self.told.append(e["text"])
                quiet, self.set["quiet"] = self.set["quiet"], False      # reminders are always spoken: the user may be away
                self.say(text, end=True)
                self.set["quiet"] = quiet
            return

    def pump(self):
        while not self.events.empty():
            kind, x = self.events.get()
            if kind == "loaded":
                if self.muted.is_set():
                    self.state = "idle"
                    self.tell("Ready, microphone off. Click the ring or press Ctrl+Alt+J.", 10)
                    continue
                hour = time.localtime().tm_hour
                self.say(f"Good {'morning' if 4 < hour < 12 else 'afternoon' if 11 < hour < 18 else 'evening'}, sir. {random.choice(STARTS)}", end=True)
            elif kind == "heard":
                self.on_heard(*x)
            elif kind == "stop" and self.state != "loading":
                if self.dictating:
                    self.dictating = False
                    self.tell("Dictation stopped", 4)
                self.halt()
            elif kind == "mute":
                self.toggle_mic()
            elif kind == "quiet":
                self.tell(f"Not for me: {self.asking}", 3)
                if self.voices:
                    self.voices.pop()                      # that was not the user's voice level
            elif kind == "tell":
                self.say(x, end=True)
            elif kind == "say" and x.strip():
                before = self.last
                self.say(x)
                self.last = f"{before} {self.last}"
            elif kind == "working":
                self.state = "working"
            elif kind == "done":
                if x:
                    self.say(x)
                self.speech.put((self.turn, None))
            elif kind == "spoken" and x == self.turn:
                if self.leaving:
                    return self.quit()
                self.state = "idle"
                if self.ding:
                    self.chime()
                if self.last == DEAF:
                    self.toggle_mic()
            elif kind == "quit":
                return self.quit()
        if time.time() - self.checked > 1:
            self.remind()
            self.apply()
            if self.dictating and time.time() - self.dictated > 300:
                self.dictating = False
                self.tell("Dictation ended after five quiet minutes", 6)
        if self.lesson is not None and time.time() - self.lesson_at > 60:
            self.lesson = None
            self.tell("Lesson stopped.")
        if self.speaking or self.state == "idle":
            self.sound_at = time.time()
        elif self.state in ("thinking", "working") and time.time() - self.sound_at > 10 and self.speech.empty() and self.ready.empty() and not self.muted.is_set():
            self.sound_at = time.time()                    # a long silence: a sign of life
            if not self.set["quiet"]:
                self.speech.put((self.turn, random.choice(PROGRESS)))
        self.step_aside()
        if (self.state == "working") != self.busy:
            self.busy = not self.busy
            self.light.through(self.busy)                  # his own clicks must reach what is underneath
        self.root.after(40, self.pump)

    def draw(self):
        """Its own thread, one picture per screen refresh. Everything eases by real time, so a slow frame never causes a jump."""
        ease = lambda dt, seconds: 1 - np.exp(-dt / seconds)
        last, turn, tint, icon, off, rest, lamp, fade, drawn, label, power = time.perf_counter(), 0.0, np.array(look.TINT["idle"], float), 0.0, 0.0, 0, 0.0, 0.0, None, None, 0.0
        lead, lead_v, place, v = self.place.copy(), np.zeros(2), self.place.copy(), np.zeros(2)
        while not self.closed:
            ctypes.windll.dwmapi.DwmFlush()                # wait for the next screen refresh
            goal = self.place if self.grab else np.array(self.goal, float)
            awake = self.state not in ("idle", "loading") or self.level > 0.06 or self.mic_level > 0.06 or self.speaking or self.hover or self.grab or power > 0.01 or fade > 0.01 or time.time() < self.note_until or np.abs(goal - place).max() > 0.05 or np.abs(v).max() > 1
            rest = 0 if awake else (rest + 1) % 4          # resting: a quarter of the frames, almost no processor use
            if rest:
                continue
            now = time.perf_counter()
            dt, last = min(now - last, 0.1), now
            stiff = 45 if self.grab else 7.5
            for _ in range(8):                             # two soft springs in a row: it gathers speed and settles without a hard edge
                h = dt / 8
                lead_v += (stiff * stiff * (goal - lead) - 2 * stiff * lead_v) * h
                lead += lead_v * h
                v += (stiff * stiff * (lead - place) - 2 * stiff * v) * h
                place += v * h
            t = time.time()
            began, shape = self.voice_shape
            i = int((t - began) * 30)
            speaking = 0 <= i < len(shape)
            state = "talking" if speaking else self.state if self.state in ("thinking", "working", "talking") else "muted" if self.muted.is_set() else "idle" if self.state == "loading" else "listening"
            want = float(shape[i]) if speaking else self.mic_level if state in ("idle", "listening") else 0.12 + 0.08 * np.sin(t * 5)
            self.level += (want - self.level) * ease(dt, 0.045 if want > self.level else 0.11)
            self.show += ({"idle": 0, "muted": 0, "listening": 0.8}.get(state, 1) - self.show) * ease(dt, 0.22)
            tint += (np.array(look.TINT[state]) - tint) * ease(dt, 0.18)
            off += (self.muted.is_set() - off) * ease(dt, 0.12)
            icon += (float(self.hover or state == "muted") - icon) * ease(dt, 0.12)
            lamp += ((1.0 if self.hearing else 0.6) * (state == "listening") - lamp) * ease(dt, 0.12)
            power += (float(self.hover and not self.busy) - power) * ease(dt, 0.1)
            turn += dt * (1.6 if state == "thinking" else 0.4)
            spot = np.floor(place)
            self.light.at.x, self.light.at.y = spot.astype(int).tolist()
            picture = look.frame(t - self.born, turn, self.level * (0.35 + 0.65 * self.show), self.show, tint, icon, off, lamp)
            self.light.paint(look.flow(look.with_power(picture, power), *(place - spot), *v))
            fade += ((t < self.note_until) - fade) * ease(dt, 0.14)
            right = place[0] > self.wide / 2
            if fade > 0.01 or drawn:
                if (self.note, right) != drawn:
                    drawn, label = (self.note, right), look.caption(self.note, right, look.TINT["muted" if self.muted.is_set() else "listening"])
                self.label.at.x = int(spot[0]) - look.CAP_W - 4 if right else int(spot[0]) + look.SIZE + 4
                self.label.at.y = int(spot[1]) + (look.SIZE - look.CAP_H) // 2
                self.label.paint(label, fade)
                if fade <= 0.01:
                    drawn = None

    def quit(self):
        self.halt()
        self.closed = True
        SAID.unlink(missing_ok=True)
        time.sleep(0.05)                                   # let the last picture finish
        if self.brain.p:
            self.brain.p.kill()
        self.root.destroy()


def selftest():
    """Speech in, words out, and who he answers to. No microphone, speakers or Claude needed."""
    from kokoro_onnx import Kokoro
    k = Kokoro(str(KOKORO / "kokoro/kokoro-v1.0.onnx"), str(KOKORO / "kokoro/voices-v1.0.bin"))
    lines, sound = ["Jarvis, open my downloads folder.", "I think we should have pasta tonight.", "Hey Jarvis, stop."], [np.zeros(RATE)]
    for line in lines:
        a, r = k.create(line, voice="am_michael")
        n = int(len(a) * RATE / r)
        sound += [np.interp(np.arange(n) * r / RATE, np.arange(len(a)), a), np.zeros(RATE * 2)]
    sound = np.concatenate(sound).astype(np.float32)
    ears = load_ears()
    got = [text for _, text in utterances((sound[i:i + 1600] for i in range(0, len(sound), 1600)), lambda *_: None, lambda a: words(ears, a))]
    asks = [called(t) for t in got]
    began, talk = time.time(), np.concatenate([np.concatenate([sound[RATE:RATE * 2], np.zeros(RATE * 3 // 10, np.float32)]) for _ in range(12)] + [np.zeros(RATE * 2, np.float32)])
    busy = [0]
    def slow(a):                                           # one second a piece, while someone talks with many short pauses
        busy[0] += 1
        time.sleep(1)
        return Heard("x")
    list(utterances((talk[i:i + 1600] for i in range(0, len(talk), 1600)), lambda *_: None, slow))
    assert busy[0] <= 4 and time.time() - began < 9, ("outdated work piled up", busy, time.time() - began)
    assert len(asks) == 3 and "downloads folder" in asks[0].lower() and asks[1] is None and STOP_WORDS.fullmatch(asks[2].strip(" .")), (got, asks)
    for text, want in {"Jarvis.": "", "Hey, Jarvis!": "", "Open Chrome, Jarvis.": "Open Chrome", "Okay Jarvis, what time is it?": "what time is it?",
                       "I was watching Jarvis in the movie": None, "The service is good": None}.items():
        assert called(text) == want, (text, called(text))
    assert UNFINISHED.search("Jarvis, open") and UNFINISHED.search("Jarvis.") and not UNFINISHED.search("Jarvis, open Prime Video.")
    for yes in ("stop listening", "please mute yourself", "turn off the microphone", "turn the mic off", "stop listening for now"):
        assert DEAF_WORDS.fullmatch(yes), yes
    for no in ("mute the video", "turn off the lights", "stop", "turn the microphone on"):
        assert not DEAF_WORDS.fullmatch(no), no
    for yes in ("read this", "Can you read this out loud", "read the selected text to me", "read that paragraph please"):
        assert READ_WORDS.fullmatch(yes), yes
    for no in ("read this email and reply", "read my messages", "read it and tell me what you think"):
        assert not READ_WORDS.fullmatch(no), no
    assert DICTATE_WORDS.fullmatch("start dictation") and DICTATE_WORDS.fullmatch("Dictation mode") and not DICTATE_WORDS.fullmatch("what is dictation")
    assert DONE_WORDS.fullmatch("I'm done") and DONE_WORDS.fullmatch("stop dictation") and not DONE_WORDS.fullmatch("the video is done") and SCRATCH_WORDS.fullmatch("scratch that") and LINE_WORDS.fullmatch("New line")
    assert same("open the garage", "Open garage.") and not same("open the garage", "what time is it") and not same("", "")
    assert LEARN_WORDS.fullmatch("learn my voice") and FORGET_WORDS.fullmatch("please forget my voice") and not LEARN_WORDS.fullmatch("learn the name Luneva")
    assert LOOK.match("which app is in front right now?") and not LOOK.match("What is a Raspberry Pi?")
    assert TASK.match("can you open Prime Video") and not TASK.match("what is on my screen")
    assert THERE_WORDS.fullmatch(called("Jarvis, are you there?").strip("?")) and not THERE_WORDS.fullmatch("are you there yet")
    assert STOP_WORDS.fullmatch("Wait, stop") and ANSWERS.fullmatch("No, please") and not STOP_WORDS.fullmatch("stop the music") and SLEEP_WORDS.fullmatch("go to sleep")
    assert all(FILLER.fullmatch(t) for t in ("Ah.", "Um...", "Mm-hmm.", "")) and not any(FILLER.fullmatch(t) for t in ("No.", "Yes.", "A joke", "Open mail"))
    assert is_echo("Claude in front with Brave", "You have Claude in front, with Brave behind it.") and not is_echo("actually open my email", "You have Claude in front.")
    noise = np.random.default_rng(3)
    for loud in (0.003, 0.02, 0.06):                       # hiss and bumps must not turn into requests
        for length in (3000, 9000, 30000):
            burst = np.concatenate([np.zeros(6000), noise.normal(0, loud, length) * np.hanning(length), np.zeros(9000)]).astype(np.float32)
            heard = words(ears, burst)
            assert not re.search(r"\w", heard) or FILLER.fullmatch(heard) or GHOSTS.fullmatch(heard), heard
    print("ok:", got, ears.model.device)


if __name__ == "__main__":
    if "--test" in sys.argv:
        selftest()
    else:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW(None, False, "JarvisVoiceHelper")
        if ctypes.get_last_error() == 183:                 # already running: the shortcut works as an off switch
            u.FindWindowW.restype = w.HWND
            u.PostMessageW(w.HWND(u.FindWindowW(None, TITLE)), 0x10, 0, 0)
            sys.exit()
        LOG.write_text("", encoding="utf-8")
        App().root.mainloop()
