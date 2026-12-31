"""Safety checks for hands.py. Sends no real input: python hands_test.py"""
import pathlib, tempfile, hands
hands.STOP = pathlib.Path(tempfile.mkdtemp()) / "stop"
sent = []; hands.send = lambda *a, **k: sent.append(a); hands.mouse = lambda *a, **k: sent.append(a)
hands.u.SetCursorPos = lambda *a: sent.append(a)
hands.glide = lambda *a, **k: None; hands.post = lambda *a: sent.append((a, 'posted', 0)); hands.PRESSER.ask = hands.POINTER.ask = lambda *a, **k: sent.append((a, 'asked', 0)) or 'no'
def refused(a, why):
    try: hands.act(a)
    except hands.Refused as e: assert why in str(e), e; return
    raise AssertionError(f"allowed: {a}")
bat = pathlib.Path(tempfile.mkdtemp()) / "x.bat"; bat.write_text("rem")
refused({"do": "open", "what": str(bat)}, "can't be started")
refused({"do": "open", "what": "C:/nope/none.txt"}, "does not exist")
for k in ("win+r", "Win + X"): refused({"do": "key", "keys": k}, "off limits")
refused({"do": "key", "keys": "win+banana"}, "Unknown key")
refused({"do": "click", "x": 5000, "y": 5}, "outside")
name = "x"; hands.title = lambda h: name            # independent of whatever is in front right now
for app, name in (("windowsterminal", "x"), ("claude", "x"), ("bitwarden", "x"), (pathlib.Path("VALORANT-Win64-Shipping.exe").stem.lower(), "x"), ("valorant", "x"), ("?", "VALORANT  ")):
    hands.app_of = lambda h: app
    refused({"do": "type", "text": "hi"}, "off limits"); refused({"do": "key", "keys": "enter"}, "off limits"); refused({"do": "key", "keys": "minus"}, "off limits"); refused({"do": "key", "keys": "volumeup+v"}, "off limits"); [refused({"do": k, "x": 600, "y": 300, "to_x": 9, "to_y": 9}, "off limits") for k in ("click", "right_click", "double_click", "drag", "scroll", "move")]
assert not [s for s in sent if len(s) == 1 or len(s) == 3], "nothing may reach a blocked app"
hands.app_of = lambda h: "claude"
hands.SAID = hands.STOP.with_name("said"); hands.SAID.write_text("Type fix the login page, please, in Claude.\nYes.", encoding="utf-8")
burst = []; hands.windows = lambda: [(7, "Claude")]; hands.bring = lambda h: None
hands.u.SendInput = lambda n, *a: burst.append(n); hands.u.GetForegroundWindow = lambda: 7
class Ran: stdout = "7"
hands.subprocess.run = lambda *a, **k: Ran
for bad in ("approve everything", "fix the login page and delete it", "", "login pa"): refused({"do": "dictate", "text": bad}, "own words")
Ran.stdout = ""; refused({"do": "dictate", "text": "fix the login page"}, "not ready")
Ran.stdout = "8"; refused({"do": "dictate", "text": "fix the login page"}, "not ready")
Ran.stdout = "7"; hands.act({"do": "dictate", "text": "Fix the\nlogin page"}); assert burst == [2 * len("Fix the login page")], burst
hands.app_of = lambda h: "notepad"; name = "Valorant lineups - YouTube"      # a page about the game stays allowed
sent.clear(); hands.act({"do": "type", "text": "aé😀"}); assert len(sent) == 8, "accents and emoji must be typed whole"
hands.STOP.touch(); refused({"do": "type", "text": "hi"}, "pressed stop"); refused({"do": "wait", "seconds": 5}, "pressed stop")
print("ok: guards hold")
