"""UHD-401MV simulator on a pty.

Answers like the real unit (firmware 1.10.03), including its "please check
your Multiview Mode" rejections, so the integration can be tested without
hardware.
"""

import os
import re
import threading
import tty

RES = {1: "4096x2160p60", 3: "3840x2160p60", 8: "1920x1080p60", 7: "1920x1200p60 RB"}
MV = {1: "single screen", 2: "PIP", 3: "PBP", 4: "triple screen", 5: "quad screen"}


class Sim:
    def __init__(self):
        self.master, slave = os.openpty()
        tty.setraw(slave)
        self.path = os.ttyname(slave)
        self.s = dict(
            power=1,
            src=1,
            mv=1,
            win={1: 1, 2: 2, 3: 3, 4: 4},
            vol=50,
            mute=0,
            auto=0,
            pip_user=None,
            border={1: 0, 2: 0, 3: 0, 4: 0},
            color={1: 5, 2: 5, 3: 5, 4: 5},
            osd=0,
            res=0,
            aud=0,
            pip_pos=3,
            pip_size=3,
        )
        self.rx = []
        self.slave = slave
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def close(self):
        for fd in (self.slave, self.master):
            try:
                os.close(fd)
            except OSError:
                pass
        self.thread.join(2)

    def out(self, *lines):
        os.write(self.master, "".join(f"{line}\r\n" for line in lines).encode())

    def run(self):
        buf = ""
        while True:
            try:
                buf += os.read(self.master, 1024).decode()
            except OSError:
                return
            while "!" in buf:
                cmd, buf = buf.split("!", 1)
                cmd = cmd.strip()
                self.rx.append(cmd)
                self.handle(cmd)

    def handle(self, c):
        s = self.s
        if m := re.fullmatch(r"power (\d)", c):
            s["power"] = int(m[1])
            self.out("power on" if s["power"] else "power off")
            if s["power"]:
                self.out(
                    "System Initializing...",
                    "Initialization Finished!",
                    "MCU FW version 1.00.02",
                    "SCALER FW version 2.01.00",
                )
            return
        if c == "r power":
            return self.out("power on" if s["power"] else "power off")
        if not s["power"]:
            return  # silent while off
        mvname = {1: "single", 2: "pip", 3: "pbp", 4: "triple", 5: "quad"}[s["mv"]]
        wins = {1: 1, 2: 2, 3: 2, 4: 3, 5: 4}[s["mv"]]
        bad = "please check your Multiview Mode and command is right?"
        if c == "r window 0 in":
            return self.out(
                *(f"window {w} select HDMI {s['win'][w]}" for w in range(1, wins + 1))
            )
        COLORS = {
            1: "BLACK",
            2: "RED",
            3: "GREEN",
            4: "BLUE",
            5: "YELLOW",
            6: "MAGENTA",
            7: "CYAN",
            8: "WHITE",
            9: "GRAY",
        }
        col = lambda w: COLORS[s["color"][w]] if s["border"][w] else ""  # noqa: E731
        if c == "r window 0 border color":
            return self.out(*(f"window {w} border color:{col(w)}" for w in range(1, 5)))
        if m := re.fullmatch(r"s window (\d) border color (\d)", c):
            w = int(m[1])
            if not s["border"][w]:
                return self.out(f"The border mode of window {w} is not turned on")
            s["color"][w] = int(m[2])
        if m := re.fullmatch(
            r"(?:s window (\d) border color \d|r window (\d) border color)", c
        ):
            w = int(m[1] or m[2])
            return self.out(f"window {w} border color:{col(w)}")
        if c == "r window 0 border":
            return self.out(
                *(
                    f"window {w} border {'on' if s['border'][w] else 'off'}"
                    for w in range(1, 5)
                )
            )
        if m := re.fullmatch(r"s window (\d) border (\d)", c):
            s["border"][int(m[1])] = int(m[2])
        if m := re.fullmatch(r"(?:s window (\d) border \d|r window (\d) border)", c):
            w = int(m[1] or m[2])
            return self.out(f"window {w} border {'on' if s['border'][w] else 'off'}")
        if m := re.fullmatch(r"s window source osd (\d)", c):
            s["osd"] = int(m[1])
        if re.fullmatch(r"s window source osd \d|r window source osd", c):
            return self.out(f"window source osd: {'on' if s['osd'] else 'off'}")
        if m := re.fullmatch(r"r window (\d) in", c):
            if int(m[1]) > wins:
                return self.out(bad)
        if c in ("r in source", "r auto switch") and mvname != "single":
            return self.out(bad)
        if re.fullmatch(r"(s in source|s auto switch) \d", c) and mvname != "single":
            return self.out(bad)
        if re.fullmatch(r"[rs] PIP .*", c) and mvname == "pip":
            pos = {
                1: "left top",
                2: "left bottom",
                3: "right top",
                4: "right bottom",
                5: "user define",
            }
            size = {1: "small", 2: "middle", 3: "large", 4: "user define"}
            if m := re.fullmatch(r"s PIP (\d+) (\d+) (\d+) (\d+)", c):
                s["pip_user"] = tuple(map(int, m.groups()))
                s["pip_pos"], s["pip_size"] = 5, 4
                return self.out("PIP user parameters: " + " ".join(m.groups()))
            if m := re.fullmatch(r"s PIP (position|size) (\d)", c):
                if m[2] in ("5", "4") and s["pip_user"] is None:
                    return self.out("No PIP user parameters set")
                s["pip_pos" if m[1] == "position" else "pip_size"] = int(m[2])
            if "position" in c:
                return self.out(f"PIP on {pos[s['pip_pos']]}")
            if "size" in c:
                return self.out(f"PIP size: {size[s['pip_size']]}")
        if re.fullmatch(r"r PIP .*", c) and mvname != "pip":
            return self.out(bad)
        for lay, cmd in (("pbp", "PBP"), ("triple", "triple"), ("quad", "quad")):
            if c.startswith(f"r {cmd} ") and mvname != lay:
                return self.out(bad)
        if c == "r type":
            return self.out("4x1 HDMI Multiviewer")
        if c == "r fw version":
            return self.out("MCU FW version 1.00.02", "SCALER FW version 2.01.00")
        if m := re.fullmatch(r"s in source (\d)", c):
            s["src"] = int(m[1])
        if m := re.fullmatch(r"s in source \d|r in source", c):
            return self.out(f"HDMI {s['src']}")
        if m := re.fullmatch(r"s multiview (\d)", c):
            s["mv"] = int(m[1])
        if re.fullmatch(r"s multiview \d|r multiview", c):
            return self.out(MV[s["mv"]])
        if m := re.fullmatch(r"s window (\d) in (\d)", c):
            s["win"][int(m[1])] = int(m[2])
        if m := re.fullmatch(r"(?:s window (\d) in \d|r window (\d) in)", c):
            w = int(m[1] or m[2])
            return self.out(f"window {w} select HDMI {s['win'][w]}")
        if m := re.fullmatch(r"s output audio vol (\d+)", c):
            s["vol"] = int(m[1])
        if c == "s output audio vol+":
            s["vol"] = min(100, s["vol"] + 1)
        if re.fullmatch(r"s output audio vol.*|r output audio vol", c):
            return self.out(f"output audio volume: {s['vol']}")
        if m := re.fullmatch(r"s output audio mute (\d)", c):
            s["mute"] = int(m[1])
        if re.fullmatch(r"s output audio mute \d|r output audio mute", c):
            return self.out(f"output audio mute: {'on' if s['mute'] else 'off'}")
        if m := re.fullmatch(r"s output audio (\d)", c):
            s["aud"] = int(m[1])
            return self.out(
                "output audio: follow window 1 selected source"
                if not s["aud"]
                else f"output audio: HDMI {s['aud']} input audio"
            )
        if c == "r output audio":
            return self.out(
                "output audio: follow window 1 video source"
                if not s["aud"]
                else f"output audio: HDMI {s['aud']} input audio"
            )
        if m := re.fullmatch(r"s auto switch (\d)", c):
            s["auto"] = int(m[1])
        if re.fullmatch(r"s auto switch \d|r auto switch", c):
            return self.out(f"auto switch {'on' if s['auto'] else 'off'}")
        if m := re.fullmatch(r"s output res (\d+)", c):
            s["res"] = int(m[1])
        if re.fullmatch(r"s output res \d+|r output res", c):
            return self.out(f"out resolution: {RES.get(s['res'], 'AUTO')}")
        if c == "r PIP position":
            return self.out("PIP on right top")
        if c == "r PIP size":
            return self.out("PIP size: large")
        if c in ("r PBP mode", "r triple mode", "r quad mode"):
            return self.out(f"{c.split()[1]} mode 1")
        if c in ("r PBP aspect", "r triple aspect", "r quad aspect"):
            return self.out(f"{c.split()[1]} aspect: full screen")
        if c == "r output hdcp":
            return self.out("output HDCP: HDCP 1.4")
        if c == "r output vka":
            return self.out("output VKA pattern: black screen")
        if c == "r output itc":
            return self.out("output ITC: video mode")
        if c == "r input EDID":
            return self.out("input EDID:AUTO")
        if c == "reboot":
            return self.out(
                "Reboot...", "System Initializing...", "Initialization Finished!"
            )
        # unknown: say nothing
