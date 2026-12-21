#!/usr/bin/env python3
"""End-to-end check of `rustdesk --mcp`: a plain MCP stdio client drives a real RustDesk GUI
(the build under test) to a real peer through a rendezvous server with a key.

Usage: driver.py --app <rustdesk.exe | bundle/rustdesk | RustDesk.app> --secret <file> --out <dir>
The secret file holds four lines: server IP, server key, peer ID, saved-password hash (hex).
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import threading
import time

WIN, MAC, LINUX = sys.platform == "win32", sys.platform == "darwin", sys.platform.startswith("linux")
OS = "windows" if WIN else "macos" if MAC else "linux"
STEPS = []
OUT = "."


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def step(name, ok, detail=""):
    STEPS.append({"step": name, "ok": bool(ok), "detail": detail, "t": time.time()})
    log(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")
    return ok


def run(cmd, timeout=60, **kw):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as e:  # noqa: BLE001
        return -1, repr(e)


# ---------------------------------------------------------------- configuration

def config_dir():
    if WIN:
        return os.path.join(os.environ["APPDATA"], "RustDesk", "config")
    if MAC:
        return os.path.expanduser("~/Library/Preferences/com.carriez.RustDesk")
    return os.path.expanduser("~/.config/rustdesk")


def write_config(ip, key, peer, pwhash):
    d = config_dir()
    os.makedirs(os.path.join(d, "peers"), exist_ok=True)
    with open(os.path.join(d, "RustDesk2.toml"), "w") as f:
        f.write("[options]\n"
                f"custom-rendezvous-server = '{ip}:31116'\n"
                f"relay-server = '{ip}:31117'\n"
                f"key = '{key}'\n"
                "enable-lan-discovery = 'N'\n")
    with open(os.path.join(d, "RustDesk_local.toml"), "w") as f:
        f.write("[options]\nallow-mcp-server = 'Y'\n")
    # The peer's saved password, as "remember password" stores it: sha256(password + salt). The
    # main window deletes a peer file without a platform, as never connected.
    with open(os.path.join(d, "peers", f"{peer}.toml"), "w") as f:
        f.write("password = [" + ", ".join(str(b) for b in bytes.fromhex(pwhash)) + "]\n\n"
                "[info]\nusername = 'ubuntu'\nhostname = 'peer'\nplatform = 'Linux'\n")


# ---------------------------------------------------------------- the MCP client

class Mcp:
    def __init__(self, exe):
        self.err = open(os.path.join(OUT, "mcp-stderr.log"), "wb")
        self.p = subprocess.Popen([exe, "--mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=self.err, bufsize=0)
        self.responses = {}
        self.noise = []
        self.cv = threading.Condition()
        self.next_id = 1
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for raw in self.p.stdout:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            try:
                msg = json.loads(line)
                key = json.dumps(msg.get("id"))
            except Exception:  # noqa: BLE001
                with self.cv:
                    self.noise.append(line[:300])
                continue
            with self.cv:
                self.responses.setdefault(key, []).append(msg)
                self.cv.notify_all()

    def send(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        rid = None
        if not notify:
            rid = self.next_id
            self.next_id += 1
            msg["id"] = rid
        self.p.stdin.write((json.dumps(msg) + "\n").encode())
        self.p.stdin.flush()
        return rid

    def wait(self, rid, timeout):
        key = json.dumps(rid)
        end = time.time() + timeout
        with self.cv:
            while not self.responses.get(key):
                left = end - time.time()
                if left <= 0:
                    return None
                self.cv.wait(left)
            return self.responses[key][0]

    def call(self, method, params=None, timeout=60):
        return self.wait(self.send(method, params), timeout)

    def tool(self, name, args, timeout=90):
        """Returns (ok, value, raw); value is the structured result or the error text."""
        r = self.call("tools/call", {"name": name, "arguments": args}, timeout)
        if r is None:
            return False, "no response", None
        if "error" in r:
            return False, r["error"].get("message", ""), r
        res = r.get("result", {})
        if res.get("isError"):
            return False, " ".join(c.get("text", "") for c in res.get("content", [])), r
        value = res.get("structuredContent")
        if value is None:
            texts = [c.get("text") for c in res.get("content", []) if c.get("type") == "text"]
            try:
                value = json.loads(texts[0]) if texts else None
            except Exception:  # noqa: BLE001
                value = texts
        return True, value, r

    def duplicates(self):
        with self.cv:
            return {k: len(v) for k, v in self.responses.items() if len(v) > 1}


# ---------------------------------------------------------------- the GUI

class Gui:
    def __init__(self, app):
        self.app = app
        self.exe = os.path.join(app, "Contents", "MacOS", "RustDesk") if MAC else app
        self.proc = None
        self.n = 0

    def start(self):
        self.n += 1
        if MAC:
            # Through Launch Services, as Finder and the Dock do. Started after AppKit, a running
            # `--mcp` would be taken for RustDesk and this would fail with -600.
            code, out = run(["open", "-a", self.app], timeout=60)
            return code == 0, out.strip()
        logf = open(os.path.join(OUT, f"gui-{self.n}.log"), "wb")
        self.proc = subprocess.Popen([self.exe], stdout=logf, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL)
        return True, f"pid {self.proc.pid}"

    def pids(self):
        if WIN:
            code, out = run(["powershell", "-NoProfile", "-Command",
                             "Get-CimInstance Win32_Process -Filter \"Name='rustdesk.exe'\" | "
                             "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }"])
            pids = []
            for line in out.splitlines():
                pid, _, cmd = line.partition("\t")
                if pid.strip().isdigit() and " --" not in cmd:
                    pids.append(int(pid))
            return pids
        code, out = run(["pgrep", "-f", (r"RustDesk\.app/Contents/MacOS/RustDesk$" if MAC
                                         else r"bundle/rustdesk$")])
        return [int(x) for x in out.split() if x.isdigit()]

    def stop(self):
        for pid in self.pids():
            if WIN:
                run(["taskkill", "/PID", str(pid), "/T", "/F"])
            else:
                run(["kill", "-9", str(pid)])
        if self.proc:
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                pass
        time.sleep(3)
        return not self.pids()


def desktop_shot(name):
    path = os.path.join(OUT, f"desktop-{name}.png")
    if WIN:
        ps = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
              "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds;"
              "$i=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
              "$g=[System.Drawing.Graphics]::FromImage($i);$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);"
              f"$i.Save('{path}')")
        run(["powershell", "-NoProfile", "-Command", ps])
    elif MAC:
        run(["screencapture", "-x", path])
    else:
        run(["import", "-window", "root", path])


def press(keys, gui):
    """Types `keys` (tab, return, space, shift+tab) into the RustDesk main window."""
    if LINUX:
        wins = []
        for pid in gui.pids():
            wins += run(["xdotool", "search", "--onlyvisible", "--pid", str(pid)])[1].split()
        if wins:
            run(["xdotool", "windowactivate", "--sync", wins[0]])
        names = {"tab": "Tab", "return": "Return", "space": "space", "shift+tab": "shift+Tab"}
        for k in keys:
            run(["xdotool", "key", "--clearmodifiers", names[k]])
            time.sleep(0.4)
        return f"windows {wins}"
    if MAC:
        run(["open", "-a", gui.app])
        time.sleep(1)
        codes = {"tab": "key code 48", "return": "key code 36", "space": "key code 49",
                 "shift+tab": "key code 48 using shift down"}
        for k in keys:
            run(["osascript", "-e", f'tell application "System Events" to {codes[k]}'])
            time.sleep(0.4)
        return "osascript"
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    wins = []
    pids = set(gui.pids())

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and u.IsWindowVisible(hwnd):
            r = wintypes.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(r))
            wins.append(((r.right - r.left) * (r.bottom - r.top), hwnd))
        return True

    u.EnumWindows(cb, 0)
    if wins:
        hwnd = max(wins)[1]
        u.keybd_event(0x12, 0x38, 0, 0)  # Alt lets SetForegroundWindow through.
        u.keybd_event(0x12, 0x38, 2, 0)
        u.SetForegroundWindow(hwnd)
        time.sleep(0.5)
    vk = {"tab": (0x09, 0x0F), "return": (0x0D, 0x1C), "space": (0x20, 0x39)}
    for k in keys:
        shift = k == "shift+tab"
        if shift:
            u.keybd_event(0x10, 0x2A, 0, 0)
        v, s = vk["tab" if shift else k]
        u.keybd_event(v, s, 0, 0)
        u.keybd_event(v, s, 2, 0)
        if shift:
            u.keybd_event(0x10, 0x2A, 2, 0)
        time.sleep(0.4)
    return f"windows {len(wins)}"


# ---------------------------------------------------------------- scenario

def ipc_checks(mcp_pid):
    if WIN:
        try:
            pipes = [p for p in os.listdir("\\\\.\\pipe\\") if "query_mcp" in p]
        except OSError as e:
            pipes = [repr(e)]
        return step("pipe is per session", any(p.startswith("RustDesk\\query_mcp") and
                                               p != "RustDesk\\query_mcp" for p in pipes), str(pipes))
    uid = os.geteuid()
    path = f"/tmp/RustDesk-{uid}/ipc_mcp"
    try:
        st, dst = os.stat(path), os.stat(os.path.dirname(path))
        detail = f"socket {oct(st.st_mode & 0o777)} uid {st.st_uid}, dir {oct(dst.st_mode & 0o777)}"
        ok = st.st_uid == uid and st.st_mode & 0o077 == 0 and dst.st_mode & 0o077 == 0
    except OSError as e:
        ok, detail = False, repr(e)
    step("socket is private", ok, detail)
    probe = ("import socket,sys\ns=socket.socket(socket.AF_UNIX)\ntry:\n s.connect(sys.argv[1]);print('CONNECTED')\n"
             "except Exception as e:\n print(type(e).__name__)\n")
    code, out = run(["sudo", "-n", "-u", "nobody", "python3", "-c", probe, path])
    step("another user cannot connect", out.strip() in ("PermissionError", "ConnectionRefusedError",
                                                          "FileNotFoundError"), out.strip())
    if MAC:
        code, out = run(["lsappinfo", "list"])
        step("--mcp is not registered with Launch Services", f"pid = {mcp_pid} " not in out,
             f"{out.count('RustDesk')} RustDesk mentions")


def poll(fn, timeout, every=2):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = fn()
        if last[0]:
            return last
        time.sleep(every)
    return last


def approve_connect(mcp, gui, peer, tag):
    """connect, answering the approval dialog in the RustDesk window with the keyboard."""
    session = None
    for attempt, keys in enumerate([["tab", "tab", "return"], ["tab", "tab", "space"],
                                    ["shift+tab", "return"]]):
        rid = mcp.send("tools/call", {"name": "connect", "arguments": {"peer_id": peer}})
        time.sleep(5)
        desktop_shot(f"{tag}-approval-{attempt}")
        how = press(keys, gui)
        time.sleep(1)
        desktop_shot(f"{tag}-after-keys-{attempt}")
        r = mcp.wait(rid, 60)
        log(f"connect attempt {attempt} keys {keys} ({how}): {json.dumps(r)[:300]}")
        for _ in range(8):
            res = (r or {}).get("result", {})
            value = res.get("structuredContent") or {}
            if res and not res.get("isError") and value.get("state") in ("opening", "connecting"):
                ok, value, r = mcp.tool("connect", {"peer_id": peer}, 60)
                log(f"connect again: {json.dumps(value)[:300]}")
                continue
            break
        res = (r or {}).get("result", {})
        if res and not res.get("isError") and (res.get("structuredContent") or {}).get("session_id"):
            session = res["structuredContent"]
            step(f"user approval through the GUI dialog ({tag})", True, f"keys {keys}")
            break
        step(f"approval attempt {attempt}", False, json.dumps(r)[:300])
    return session


def scenario(args, ip, key, peer, pwhash):
    write_config(ip, key, peer, pwhash)
    gui = Gui(args.app)
    exe = gui.exe
    mcp = Mcp(exe)

    r = mcp.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "e2e", "version": "1"}}, 30)
    step("request before RustDesk runs gets an error", r is not None and "error" in r and
         "not running" in r["error"].get("message", ""), json.dumps(r)[:200])

    ok, detail = gui.start()
    step("start GUI", ok, detail)
    t0 = time.time()

    def ping():
        r = mcp.call("ping", None, 15)
        return (r is not None and "result" in r, json.dumps(r)[:160])

    ok, detail = poll(ping, 180, 3)
    step("--mcp reaches the GUI once it listens", ok, f"after {time.time() - t0:.0f}s: {detail}")
    if not ok:
        return mcp, gui
    desktop_shot("1-gui")
    r = mcp.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "e2e", "version": "1"}}, 30)
    step("initialize", r is not None and "result" in r, json.dumps(r)[:200])
    mcp.send("notifications/initialized", notify=True)
    r = mcp.call("tools/list", {}, 30)
    names = [t["name"] for t in (r or {}).get("result", {}).get("tools", [])]
    step("tools/list has list_sessions and no list_peers",
         "list_sessions" in names and "list_peers" not in names, ",".join(names))
    ok, v, _ = mcp.tool("list_sessions", {})
    step("list_sessions is empty before connect", ok and v == {"sessions": []}, json.dumps(v)[:200])
    ipc_checks(mcp.p.pid)

    session = approve_connect(mcp, gui, peer, "1")
    if not session:
        return mcp, gui
    sid = session["session_id"]

    def ready():
        ok, v, _ = mcp.tool("get_session", {"session_id": sid}, 30)
        return (ok and v.get("ready") is True and v.get("mode") == "agent", json.dumps(v)[:300])

    ok, detail = poll(ready, 120, 3)
    step("session ready under agent control (saved password, verified)", ok, detail)
    desktop_shot("4-session")
    ok, v, _ = mcp.tool("list_sessions", {})
    step("list_sessions shows the agent's session",
         ok and [s.get("session_id") for s in v.get("sessions", [])] == [sid], json.dumps(v)[:300])

    def shot(name):
        ok, v, raw = mcp.tool("screenshot", {"session_id": sid}, 60)
        imgs = [c for c in ((raw or {}).get("result", {}).get("content", [])) if c.get("type") == "image"]
        if ok and imgs:
            data = base64.b64decode(imgs[0]["data"])
            with open(os.path.join(OUT, f"peer-{name}.png"), "wb") as f:
                f.write(data)
            return True, f"{len(data)} bytes PNG"
        return False, json.dumps(v)[:300]

    ok, detail = poll(lambda: shot("1"), 60, 5)
    step("screenshot of the peer", ok, detail)
    ok, v, _ = mcp.tool("mouse", {"session_id": sid, "action": "click", "x": 500, "y": 300})
    step("mouse click", ok, json.dumps(v)[:200])
    text = f"mcp e2e {OS} {os.environ.get('GITHUB_RUN_ID', 'local')}"
    ok, v, _ = mcp.tool("type_text", {"session_id": sid, "text": text})
    step("type_text", ok, f"{text!r}: {json.dumps(v)[:200]}")
    ok, v, _ = mcp.tool("press_key", {"session_id": sid, "key": "VK_RETURN"})
    step("press_key enter", ok, json.dumps(v)[:200])
    time.sleep(2)
    ok, detail = shot("2-typed")
    step("screenshot after typing", ok, detail)

    ok, v, _ = mcp.tool("release_control", {"session_id": sid})
    step("release_control", ok, json.dumps(v)[:200])
    ok, v, _ = mcp.tool("type_text", {"session_id": sid, "text": "must not arrive"})
    step("input refused after release", not ok, str(v)[:200])
    ok, v, _ = mcp.tool("list_sessions", {})
    step("released session is listed in human mode",
         ok and [(s.get("session_id"), s.get("mode")) for s in v.get("sessions", [])] == [(sid, "human")],
         json.dumps(v)[:300])
    ok, v, _ = mcp.tool("disconnect", {"session_id": sid})
    step("disconnect refused after release (needs agent control)", not ok, str(v)[:200])

    # RustDesk restarts while the MCP client keeps running.
    step("stop GUI", gui.stop(), "")
    r = mcp.call("ping", None, 20)
    step("request while RustDesk is gone gets an error",
         r is not None and "error" in r, json.dumps(r)[:200])
    ok, detail = gui.start()
    step("start GUI again" + (" with open -a while --mcp runs" if MAC else ""), ok, detail)
    ok, detail = poll(ping, 180, 3)
    step("--mcp connects again after the restart", ok, detail)
    desktop_shot("5-restarted")
    session = approve_connect(mcp, gui, peer, "2")
    if session:
        sid = session["session_id"]
        ok, detail = poll(ready, 120, 3)
        step("second session ready after the restart", ok, detail)
        ok, v, _ = mcp.tool("disconnect", {"session_id": sid})
        step("disconnect", ok, json.dumps(v)[:200])
        time.sleep(3)
        ok, v, _ = mcp.tool("list_sessions", {})
        step("list_sessions is empty after disconnect", ok and v == {"sessions": []}, json.dumps(v)[:200])
    if MAC:
        step("GUI process after open -a", bool(gui.pids()), str(gui.pids()))
    return mcp, gui


def main():
    global OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", required=True)
    ap.add_argument("--secret", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    OUT = args.out
    os.makedirs(OUT, exist_ok=True)
    with open(args.secret) as f:
        ip, key, peer, pwhash = [line.strip() for line in f.read().splitlines()[:4]]
    mcp = gui = None
    try:
        mcp, gui = scenario(args, ip, key, peer, pwhash)
    except Exception as e:  # noqa: BLE001
        import traceback
        step("driver", False, traceback.format_exc()[-800:])
    if mcp:
        step("stdout carries only JSON-RPC", not mcp.noise, json.dumps(mcp.noise)[:300])
        step("no request answered twice", not mcp.duplicates(), json.dumps(mcp.duplicates()))
        try:
            mcp.p.stdin.close()
            code = mcp.p.wait(15)
            step("--mcp exits when stdin closes", True, f"exit {code}")
        except Exception as e:  # noqa: BLE001
            step("--mcp exits when stdin closes", False, repr(e))
            mcp.p.kill()
    if gui:
        gui.stop()
    failed = [s["step"] for s in STEPS if not s["ok"] and not s["step"].startswith("approval attempt")]
    with open(os.path.join(OUT, "summary.json"), "w") as f:
        json.dump({"os": OS, "steps": STEPS, "failed": failed}, f, indent=1)
    log(f"{len(STEPS)} steps, failed: {failed}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
