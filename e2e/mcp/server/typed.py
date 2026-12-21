#!/usr/bin/env python3
"""A text box filling the peer's screen; every change is logged with a UTC time."""
import sys, time, tkinter as tk

log = open(sys.argv[1], "a", buffering=1)
root = tk.Tk()
root.title("typed")
root.geometry("1000x500+140+150")
t = tk.Text(root, font=("DejaVu Sans Mono", 22))
t.pack(fill="both", expand=True)
t.focus_set()
last = [""]

def poll():
    now = t.get("1.0", "end-1c")
    if now != last[0]:
        log.write(f"{time.strftime('%H:%M:%S', time.gmtime())} {now!r}\n")
        last[0] = now
    root.after(200, poll)

root.after(200, poll)
root.mainloop()
