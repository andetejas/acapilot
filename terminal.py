"""Talking to the terminal: new tabs for shells, and the OS clipboard."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys


def native_copy(text: str) -> bool:
    """Put text on the OS clipboard (in addition to the terminal's OSC 52 clipboard)."""
    try:
        if os.name == "nt":
            subprocess.run(["clip"], input=text.encode("utf-16"), check=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        elif sys.platform == "darwin":
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
        else:
            for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
                if shutil.which(cmd[0]):
                    subprocess.run(cmd, input=text.encode("utf-8"), check=True, timeout=5)
                    break
            else:
                return False
        return True
    except Exception:
        return False


def open_in_new_terminal(title: str, cmd: list[str]) -> str:
    """Start cmd in a new terminal tab/window so acapilot keeps running. Returns where it opened."""
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.name == "nt":
        if wt := shutil.which("wt"):
            subprocess.Popen([wt, "-w", "0", "new-tab", "--title", title, "cmd", "/k", *cmd], **quiet)
            return "a new Windows Terminal tab"
        subprocess.Popen(["cmd", "/k", *cmd], creationflags=subprocess.CREATE_NEW_CONSOLE)
        return "a new console window"
    line = shlex.join(cmd)
    if os.environ.get("TMUX") and shutil.which("tmux"):
        subprocess.Popen(["tmux", "new-window", "-n", title[:30], line], **quiet)
        return "a new tmux window"
    if sys.platform == "darwin":
        script = line.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.Popen(["osascript", "-e", f'tell application "Terminal" to do script "{script}"',
                          "-e", 'tell application "Terminal" to activate'], **quiet)
        return "a new Terminal window"
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        for term in ("gnome-terminal", "konsole", "x-terminal-emulator", "xterm"):
            if shutil.which(term):
                shell_line = ["bash", "-lc", f"{line}; exec bash"]
                args = [term, "--", *shell_line] if term == "gnome-terminal" else [term, "-e", *shell_line]
                subprocess.Popen(args, **quiet)
                return f"a new {term} window"
    raise RuntimeError("no way to open a new terminal found")


def _flush_console_input() -> None:
    """Drop keystrokes still buffered from the TUI so they don't reach the shell."""
    try:
        if os.name == "nt":
            import msvcrt
            while msvcrt.kbhit():
                msvcrt.getwch()
        else:
            import termios
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except Exception:
        pass
