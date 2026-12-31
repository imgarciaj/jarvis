"""Checks for extras.py, in a temporary folder: python extras_test.py"""
import json, pathlib, tempfile, threading, time, extras as x
t = pathlib.Path(tempfile.mkdtemp())
x.MEMORY, x.WAITING, x.NAMES = t / "memory.json", t / "reminders", t / "names.txt"
x.NAMES.write_text("Prime Video\n")
assert x.cancel() == "Nothing is waiting."
x.remember("My editor is Premiere"); x.remember("I like coffee"); x.save_routine("Editing Mode", ["https://a.com"])
assert "Premiere" in x.briefing() and "editing mode: opens https://a.com" in x.briefing()
x.remember("I like green tea"); assert "Several" in x.forget("like") and "Nothing" in x.forget("editor coffee") and "Forgotten" in x.forget("green tea")
assert "Forgotten" in x.forget("coffee") and x.load()["facts"] == ["My editor is Premiere"]
assert "replaced" in x.save_routine("editing mode", ["https://b.com"]) and "Forgotten" in x.forget("editing mode") and not x.load()["routines"]
assert "Learned" in x.learn_name("Luneva") and "already" in x.learn_name("luneva") and "not a usable" in x.learn_name("x" * 60) and x.NAMES.read_text().splitlines() == ["Prime Video", "Luneva"]
assert "set for" in x.remind("Tea.", minutes=5) and "not within" in x.remind("Old.", at="2020-01-01 10:00"); x.remind("Call Sean.", at=time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() + 7200)))
assert len(x.waiting()) == 2 and x.waiting()[0][1]["text"] == "Tea." and "Cancelled: Call Sean" in x.cancel("sean") and len(x.waiting()) == 1
x.cancel("tea")
x.SETTINGS = t / "settings.json"; assert not x.settings()["quiet"] and "on" in x.set_mode("quiet", "on") and x.settings()["quiet"] and "not available" in x.set_mode("language", "klingon") and "Modes are" in x.set_mode("admin", "on")
assert "then every mon, thu" in x.remind("Post.", at=time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() + 3600)), repeat="mon,thu") and "Repeat is" in x.remind("Bad.", minutes=1, repeat="someday")
f, e = x.waiting()[0]; first = e["at"]; assert x.DAYS[time.localtime(first).tm_wday] in ("mon", "thu"); x.done(f, e | {"at": time.time() - 9 * 86400}); f, e = x.waiting()[0]
assert e["at"] > time.time() and time.localtime(e["at"]).tm_wday in (0, 3) and "repeats mon thu" in x.cancel("post") and not x.waiting()
v = t / "out"; v.mkdir(); (v / "old.mp4").write_bytes(b"1"); __import__("os").utime(v / "old.mp4", (1, 1))
x.watch("Done, sir.", str(v)); threading.Thread(target=x.keep_watch, daemon=True).start()
with open(v / "new reel.mp4", "wb") as f:                  # a render that writes for a while and then goes quiet with the file open
    for _ in range(4): f.write(b"x" * 999); f.flush(); time.sleep(1)
    time.sleep(11); assert "at" not in x.waiting()[0][1], "spoke before the file was closed"
end = time.time() + 20
while "at" not in x.waiting()[0][1]: assert time.time() < end, "never noticed"; time.sleep(0.5)
assert x.waiting()[0][1]["text"] == "Done, sir. The file is new reel."
print("ok: memory, names, reminders and render alerts")
