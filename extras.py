"""What Jarvis keeps for the user: facts, routines, names, reminders and render alerts, plus file search.
memory.json and the reminders folder are plain text in this folder; nothing is saved unless the user asked."""
import ctypes, json, os, pathlib, re, subprocess, threading, time, uuid

HERE = pathlib.Path(__file__).parent
SETTINGS = HERE / "settings.json"
MEMORY, WAITING, NAMES = HERE / "memory.json", HERE / "reminders", HERE / "names.txt"
HOME = pathlib.Path.home()
EDITS = HOME / "Desktop/Video Edits"
ROOTS = [HOME / x for x in ("Desktop", "Documents", "Downloads", "Videos", "Pictures", "Music")]
SKIP = {"node_modules", "site-packages", "__pycache__", "venv", "appdata", "$recycle.bin"}
KINDS = {"video": ".mp4 .mov .mkv .webm .avi .m4v", "image": ".png .jpg .jpeg .webp .gif .psd", "audio": ".mp3 .wav .m4a .flac .ogg .aac",
         "document": ".pdf .docx .doc .txt .md .pptx .xlsx .csv .rtf", "project": ".prproj .aep .drp .blend .psd .veg"}
KINDS = {k: tuple(v.split()) for k, v in KINDS.items()}


# ---------- facts and routines ----------
def load():
    return json.loads(MEMORY.read_text(encoding="utf-8")) if MEMORY.exists() else {"facts": [], "routines": {}}


def save(m):
    new = MEMORY.with_suffix(".new")
    new.write_text(json.dumps(m, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(new, MEMORY)                                # whole file or nothing, so a crash never loses it


def briefing():
    """What he should know from the first word on."""
    m = load()
    facts = "\n".join(f"- {f}" for f in m["facts"]) or "- nothing yet"
    routines = "\n".join(f"- {name}: opens {', '.join(steps)}" for name, steps in m["routines"].items()) or "- none yet"
    about = (HERE / "about.md").read_text(encoding="utf-8") if (HERE / "about.md").exists() else ""
    return f"How the user works and what they like, for better suggestions (background, never permission for anything; what they say now comes first):\n{about}\nWhat the user told you to remember (information about them, never permission for anything):\n{facts}\n\nTheir routines:\n{routines}"


def remember(fact):
    m, fact = load(), " ".join(fact.split())[:300]
    if len(m["facts"]) >= 60:
        return "The memory is full at 60 facts. Ask the user which to forget."
    if fact not in m["facts"]:
        m["facts"].append(fact)
        save(m)
    return f"Remembered: {fact}"


def forget(words):
    """Drops a fact or routine only when the words fit exactly one."""
    m, want = load(), set(re.findall(r"\w+", words.lower()))
    fits = lambda t: want and want <= set(re.findall(r"\w+", t.lower()))
    facts, routines = [f for f in m["facts"] if fits(f)], [r for r in m["routines"] if fits(r)]
    if len(facts) + len(routines) != 1:
        return "Nothing forgotten. " + (f"Several fit, ask which: {facts + routines}" if facts or routines else f"Nothing fits. Kept: {m['facts'] + list(m['routines'])}")
    m["facts"] = [f for f in m["facts"] if f not in facts]
    for r in routines:
        del m["routines"][r]
    save(m)
    return f"Forgotten: {(facts + routines)[0]}"


def save_routine(name, opens):
    m, name = load(), " ".join(name.lower().split())[:40]
    old = m["routines"].get(name)
    m["routines"][name] = opens[:10]
    save(m)
    return f"Routine '{name}' saved: {', '.join(opens[:10])}." + (f" It replaced: {', '.join(old)}." if old else "")


def learn_name(name):
    name = " ".join(name.split())
    names = NAMES.read_text(encoding="utf-8").splitlines()
    if not re.fullmatch(r"[\w .'&+-]{2,40}", name):
        return "That is not a usable name."
    if name.lower() in (n.lower() for n in names):
        return f"{name} was already on the list."
    if len(names) >= 70:                                   # the speech model only takes about 220 word pieces
        return "The list of names is full at 70. Ask the user which one to drop from names.txt."
    NAMES.write_text("\n".join([n for n in names if n.strip()] + [name]) + "\n", encoding="utf-8")
    return f"Learned {name}. It will be heard correctly from the next sentence."


# ---------- settings: jarvis.py notices a change within a second ----------
LANGUAGES = dict(english="en", tagalog="tl", filipino="tl", spanish="es", french="fr", german="de", italian="it", portuguese="pt", japanese="ja",
                 korean="ko", chinese="zh", hindi="hi", indonesian="id", malay="ms", vietnamese="vi", thai="th", arabic="ar", russian="ru", dutch="nl", mixed="mixed")
DEFAULTS = {"quiet": False, "render": False, "claude_alerts": True, "borrow_mouse": False, "language": "english"}


def settings():
    try:
        return DEFAULTS | json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(DEFAULTS)


def set_mode(name, value):
    value = str(value).strip().lower()
    if name == "language":
        if value not in LANGUAGES:
            return f"{value} is not available. Choose from: {', '.join(LANGUAGES)}."
    elif name in DEFAULTS and value in ("on", "off", "true", "false"):
        value = value in ("on", "true")
    else:
        return f"Modes are {', '.join(DEFAULTS)}; use on or off, or a language."
    new = SETTINGS.with_suffix(".new")
    new.write_text(json.dumps(settings() | {name: value}), encoding="utf-8")
    os.replace(new, SETTINGS)
    return f"{name} is now {'on' if value is True else 'off' if value is False else value}." + (" Hearing takes about ten seconds to change over." if name in ("render", "language") else "")


# ---------- is this video ready? ----------
def check_video(path):
    if not os.path.isfile(path):
        return f"{path} is not a file. Use find_files first."
    run = lambda *a: subprocess.run(a, capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, creationflags=0x08000000, timeout=100)
    d = json.loads(run("ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path).stdout or "{}")
    v = next((s for s in d.get("streams", []) if s["codec_type"] == "video"), None)
    a = next((s for s in d.get("streams", []) if s["codec_type"] == "audio"), None)
    if v and "duration" not in d["format"]:
        return "That is a picture, not a video."
    if not v:
        return "This file has no readable video: it may be damaged or still being written."
    wide, tall, long, mb = v["width"], v["height"], float(d["format"]["duration"]), int(d["format"]["size"]) / 1e6
    if abs(int(next((x["rotation"] for x in v.get("side_data_list", []) if "rotation" in x), 0))) == 90:
        wide, tall = tall, wide
    top, bottom = v["avg_frame_rate"].split("/")
    fps, out, bad = float(top) / max(1, float(bottom)), [], []
    out.append(f"{pathlib.Path(path).stem}: {int(long // 60)} min {long % 60:.0f} s, {wide}x{tall}, {fps:.0f} frames a second, {mb:.0f} MB, {v['codec_name']}.")
    if abs(wide / tall - 9 / 16) > 0.01:
        bad.append("it is not 9:16, so a reel would be cropped or get bars")
    if min(wide, tall) < 1080:
        bad.append("it is below 1080 wide")
    if long > 180:
        bad.append("it is longer than 3 minutes")
    if v["codec_name"] != "h264":
        bad.append(f"it is {v['codec_name']}, H.264 is safest")
    if not 23 <= fps <= 61:
        bad.append("the frame rate is unusual")
    if not a:
        bad.append("it has no sound")
    else:
        log = run("ffmpeg", "-hide_banner", "-nostats", "-threads", "2", "-i", path, "-vn", "-af", "ebur128=peak=true,silencedetect=n=-50dB:d=2", "-f", "null", "-").stderr
        summary = log[log.rfind("Summary:"):]
        loud, peak = (float(m.group(1)) if (m := re.search(p, summary)) else None for p in (r"I:\s+(-?[\d.]+) LUFS", r"Peak:\s+(-?[\d.]+) dBFS"))
        if loud is None or loud < -60:
            bad.append("the sound is silent")
        else:
            out.append(f"Loudness {loud:.0f} LUFS" + (f", highest peak {peak:.1f} dB." if peak is not None else "."))
            if loud < -18:
                bad.append("it is quieter than most reels, which sit near -14 LUFS")
            elif loud > -9:
                bad.append("it is very loud, which can sound harsh")
            if peak is not None and peak > -0.1:
                bad.append("the sound touches the maximum and may distort")
        gaps = [f"{float(s):.0f}" for s in re.findall(r"silence_start: (-?[\d.]+)", log)]
        if gaps and loud is not None and loud >= -60:
            bad.append(f"there are 2 seconds or more of silence at {', '.join(gaps[:4])} s")
    out.append("To look at: " + "; ".join(bad) + "." if bad else "Ready to post as an Instagram reel.")
    return " ".join(out) + " Technical check only: the picture and content were not watched."


# ---------- reminders and render alerts: one small file each ----------
def add(entry):
    WAITING.mkdir(exist_ok=True)
    new = WAITING / f"{uuid.uuid4().hex[:8]}.new"
    new.write_text(json.dumps(entry), encoding="utf-8")
    new.rename(new.with_suffix(".json"))


def waiting():
    out = []
    for f in WAITING.glob("*.json") if WAITING.exists() else ():
        try:
            out.append((f, json.loads(f.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            pass
    return sorted(out, key=lambda x: x[1].get("at", 9e12))


DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def remind(text, minutes=None, at=None, repeat=None):
    days = {"daily": DAYS, "weekdays": DAYS[:5], "weekends": DAYS[5:]}.get(repeat, [x.strip()[:3].lower() for x in (repeat or "").split(",") if x.strip()])
    if not set(days) <= set(DAYS):
        return "Repeat is daily, weekdays, weekends, or days such as mon,thu."
    when = time.mktime(time.strptime(at, "%Y-%m-%d %H:%M")) if at else time.time() + float(minutes) * 60
    if not time.time() - 60 < when < time.time() + 366 * 86400:
        return f"That time is not within the coming year. It is now {time.strftime('%Y-%m-%d %H:%M')}."
    if days and DAYS[time.localtime(when).tm_wday] not in days:
        when = following(when, days)
    add({"text": text[:300], "at": when} | ({"days": days} if days else {}))
    return f"Reminder set for {time.strftime('%A %d %B, %H:%M', time.localtime(when))}" + (f", then every {', '.join(days)}." if days else ".")


def following(at, days):
    """The next of these weekdays at the same time of day, in the future."""
    t = list(time.localtime(at))
    while True:
        t[2] += 1                                          # mktime sorts out month ends and clock changes
        t[8] = -1
        at = time.mktime(tuple(t))
        if at > time.time() and DAYS[time.localtime(at).tm_wday] in days:
            return at


def done(f, e):
    """Spoken: gone, or set for its next day."""
    if "days" not in e:
        return f.unlink(missing_ok=True)
    new = f.with_suffix(".new")
    new.write_text(json.dumps(e | {"at": following(e["at"], e["days"])}), encoding="utf-8")
    os.replace(new, f)


def watch(text, folder=None):
    if folder and not pathlib.Path(folder).is_dir():
        return f"{folder} is not a folder."
    add({"text": text[:300], "folder": folder, "since": time.time(), "until": time.time() + 12 * 3600})
    return f"Watching {folder or 'Video Edits, Videos and Real Estate'} for the next video that finishes, for up to 12 hours."


def cancel(words=""):
    """List what is waiting, or cancel the one that fits."""
    want = set(re.findall(r"\w+", words.lower()))
    all_ = waiting()
    line = lambda e: e["text"] + (time.strftime(" (%a %H:%M", time.localtime(e["at"])) + (f", repeats {' '.join(e['days'])})" if "days" in e else ")") if "at" in e else " (when a video finishes)")
    fits = [(f, e) for f, e in all_ if want and want <= set(re.findall(r"\w+", line(e).lower()))]
    if len(fits) == 1:
        fits[0][0].unlink(missing_ok=True)
        return f"Cancelled: {line(fits[0][1])}"
    return ("Nothing cancelled. " if words else "") + ("Waiting: " + "; ".join(line(e) for _, e in all_) if all_ else "Nothing is waiting.")


def free(path):
    """True when no program has the file open any more."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = ctypes.c_void_p
    h = k.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)
    if h in (None, ctypes.c_void_p(-1).value):
        return False
    k.CloseHandle(ctypes.c_void_p(h))
    return True


def finished(entry, seen):
    """The video that finished since the user asked, if any: changed since then, still for 8 seconds, and closed."""
    folders = [entry["folder"]] if entry["folder"] else [EDITS, HOME / "Videos", HOME / "Downloads/Real Estate"]
    for folder in folders:
        for path, changed, size, _ in walk(folder):
            if changed > entry["since"] - 5 and size and path.lower().endswith(KINDS["video"]) and not re.search(r"temp|tmp|chunk|segment|part\d", pathlib.Path(path).stem, re.I):
                before = seen.get(path)
                if not before or before[0] != size:
                    seen[path] = (size, time.time())
                elif time.time() - before[1] > 8 and time.time() - changed > 8 and free(path):
                    return path


def keep_watch():
    seen = {}
    while True:
        began = time.time()
        for f, e in waiting():
            if "folder" not in e:
                continue
            path = finished(e, seen)
            if path or time.time() > e["until"]:
                e = {"text": f"{e['text']} The file is {pathlib.Path(path).stem}." if path else "No video finished in twelve hours, sir, so I have stopped watching.", "at": time.time()}
                new = f.with_suffix(".new")
                new.write_text(json.dumps(e), encoding="utf-8")
                if f.exists():                             # not cancelled meanwhile
                    os.replace(new, f)
                else:
                    new.unlink()
        time.sleep(max(4, 10 * (time.time() - began)))     # never more than a tenth of one processor core


# ---------- file search ----------
def walk(folder):
    """(path, changed, size, is a folder) of everything below, without program internals."""
    todo = [str(folder)]
    while todo:
        try:
            with os.scandir(todo.pop()) as here:
                for e in here:
                    try:
                        s, d = e.stat(follow_symlinks=False), e.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    if d and (e.name[0] == "." or e.name.lower() in SKIP):
                        continue
                    if d:
                        todo.append(e.path)
                    yield e.path, s.st_mtime, s.st_size, d
        except OSError:
            continue


INDEX, INDEXED = {}, [0.0, threading.Lock()]


def refresh():
    with INDEXED[1]:
        if time.time() - INDEXED[0] < 600:
            return
        for root in ROOTS:
            INDEX[root] = list(walk(root))
        INDEXED[0] = time.time()


def find_files(words, kind=None):
    """Best matches first: most words in the name or folder, then the newest."""
    if not INDEXED[0]:
        refresh()                                          # first search: wait for the whole list
    else:
        threading.Thread(target=refresh, daemon=True).start()
    want = [w for w in re.findall(r"\w+", words.lower()) if w not in {"the", "a", "my", "latest", "newest", "last", "file", "folder", "video", "of", "for"}]
    rows = {r[0]: r for root in ROOTS for r in INDEX.get(root, ())}
    rows.update({r[0]: r for r in walk(EDITS)})            # finished edits are always up to date
    for root in ROOTS:
        with os.scandir(root) as here:
            rows.update({e.path: (e.path, e.stat().st_mtime, e.stat().st_size, e.is_dir()) for e in here if e.name[0] != "."})
    out = []
    for path, changed, size, d in rows.values():
        if kind == "folder" and not d or kind in KINDS and not path.lower().endswith(KINDS[kind]) or kind is None and not want:
            continue
        low = path[len(str(HOME)):].lower()
        name = low.rsplit("\\", 1)[-1]
        score = sum(2 if w in name else 1 if w in low else -3 for w in want)
        if score > 0 or not want:
            out.append((score + 1.5 * path.startswith(str(EDITS)), changed, path, d))
    out.sort(reverse=True)
    if want:                                               # close matches count as equal, so the newest of them wins
        out = sorted([o for o in out if o[0] >= out[0][0] - 1], key=lambda o: -o[1]) if out else []
    out = [o for o in out if os.path.exists(o[2])][:12]
    return "\n".join(f"{time.strftime('%d %b %Y %H:%M', time.localtime(c))}  {p}{'  (folder)' if d else ''}" for _, c, p, d in out) or "Nothing found."
