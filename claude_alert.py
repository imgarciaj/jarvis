"""Run by Claude Code (hooks in ~/.claude/settings.json) when Claude finishes or needs the user. Leaves a short alert for Jarvis.
It only tells: it cannot answer or approve anything. Silent when Jarvis is closed, the answer was quick, or the user is watching."""
import calendar, ctypes, json, os, pathlib, sys, time

HERE = pathlib.Path(__file__).parent
TEST = os.environ.get("JARVIS_ALERT_TEST") == "1"             # says everything, even when quick or watched
QUICK = -9e9 if TEST else 45                                                 # seconds: shorter work needs no announcement


def asked_at(transcript):
    """When the user last wrote something, from the end of the conversation file."""
    with open(transcript, "rb") as f:
        f.seek(max(0, os.path.getsize(transcript) - 3_000_000))
        lines = f.read().decode("utf-8", "ignore").splitlines()
    for line in reversed(lines):
        if '"type":"user"' not in line or '"tool_result"' in line or '"isMeta":true' in line:
            continue
        try:
            return calendar.timegm(time.strptime(json.loads(line)["timestamp"][:19], "%Y-%m-%dT%H:%M:%S"))
        except (ValueError, KeyError):
            continue
    return 0                                               # further back than that: long work


def watching():
    """The Claude app is in front and the user touched the PC in the last 20 seconds."""
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    u.GetForegroundWindow.restype = ctypes.c_void_p
    pid, last = ctypes.c_ulong(), (ctypes.c_uint * 2)(8, 0)
    u.GetWindowThreadProcessId(ctypes.c_void_p(u.GetForegroundWindow()), ctypes.byref(pid))
    k.OpenProcess.restype = ctypes.c_void_p
    p, name, n = k.OpenProcess(0x1000, False, pid.value), ctypes.create_unicode_buffer(600), ctypes.c_ulong(600)
    k.QueryFullProcessImageNameW(ctypes.c_void_p(p), 0, name, ctypes.byref(n))
    k.CloseHandle(ctypes.c_void_p(p))
    u.GetLastInputInfo(last)
    return name.value.lower().endswith("claude.exe") and (k.GetTickCount() - last[1]) % 2**32 < 20000


def message(event):
    where = pathlib.Path(event.get("cwd") or "").name
    where = f" in {where}" if where else ""
    kind = event.get("hook_event_name")
    if kind == "Stop":
        return f"Claude has finished{where}, sir." if time.time() - asked_at(event["transcript_path"]) > QUICK else ""
    if kind == "Notification" and event.get("notification_type") == "permission_prompt":
        return f"Claude needs your permission{where}, sir."
    if kind == "PreToolUse":
        return f"Claude has a question for you{where}, sir."
    return ""


def main():
    event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    settings = HERE / "settings.json"
    if settings.exists() and not json.loads(settings.read_text(encoding="utf-8")).get("claude_alerts", True):
        return
    ctypes.windll.kernel32.OpenMutexW.restype = ctypes.c_void_p
    if not ctypes.windll.kernel32.OpenMutexW(0x100000, False, "JarvisVoiceHelper") or watching() and not TEST:
        return
    text = message(event)
    if text:
        folder = HERE / "reminders"
        folder.mkdir(exist_ok=True)
        new = folder / f"claude-{event.get('session_id', 'x')[:8]}.new"      # one per session: a newer one replaces it
        new.write_text(json.dumps({"text": text, "at": time.time(), "alert": True}), encoding="utf-8")
        os.replace(new, new.with_suffix(".json"))


if __name__ == "__main__":
    try:
        main()
    except Exception:                                      # never disturb Claude's own work
        pass
