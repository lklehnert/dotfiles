#!/usr/bin/env python3
"""Import desktop clipboard images and export text copied on the private X11 display."""

import io
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time


SOCKET_NAME = "clipboard.sock"
MAX_IMAGE_SIZE = 64 * 1024 * 1024
MAX_TEXT_SIZE = 16 * 1024 * 1024
X11_CHUNK_SIZE = 64 * 1024
TEXT_SELECTIONS = {b"C": "clipboard", b"P": "primary"}


def clipboard_image():
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        list_types = ["wl-paste", "--list-types"]
        read_image = ["wl-paste", "--no-newline", "--type", "image"]
    else:
        list_types = ["xclip", "-selection", "clipboard", "-out", "-target", "TARGETS"]
        read_image = ["xclip", "-selection", "clipboard", "-out", "-target", "image/png"]

    try:
        types = subprocess.check_output(list_types, stderr=subprocess.DEVNULL, timeout=1)
        if b"x-kde-passwordmanagerhint" in types.lower():
            return b""
        image = subprocess.check_output(read_image, stderr=subprocess.DEVNULL, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return b""
    return image if len(image) <= MAX_IMAGE_SIZE else b""


def write_clipboard_text(selection, text):
    text.decode("utf-8")
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        command = ["wl-copy", "--type", "text/plain;charset=utf-8"]
        if selection == "primary":
            command.append("--primary")
    else:
        command = ["xclip", "-selection", selection, "-in", "-target", "UTF8_STRING"]
    subprocess.run(
        command, input=text, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=2, check=True,
    )


def serve(socket_path):
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(socket_path))
        server.listen(4)
        server.settimeout(1)
        while socket_path.exists():
            try:
                client, _ = server.accept()
            except TimeoutError:
                continue
            with client:
                client.settimeout(2)
                try:
                    with client.makefile("rb") as stream:
                        operation = stream.read(1)
                        if operation == b"I":
                            client.sendall(clipboard_image())
                        elif operation in TEXT_SELECTIONS:
                            text = stream.read(MAX_TEXT_SIZE + 1)
                            if 0 < len(text) <= MAX_TEXT_SIZE:
                                write_clipboard_text(TEXT_SELECTIONS[operation], text)
                except (OSError, UnicodeDecodeError, subprocess.SubprocessError):
                    pass


def read_png(socket_path):
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(4)
            client.connect(str(socket_path))
            client.sendall(b"I")
            with client.makefile("rb") as stream:
                source = stream.read(MAX_IMAGE_SIZE + 1)
        if not source or len(source) > MAX_IMAGE_SIZE:
            return b""
        if source.startswith(b"\x89PNG\r\n\x1a\n"):
            return source
    except OSError:
        return b""

    from PIL import Image

    try:
        with Image.open(io.BytesIO(source)) as image, io.BytesIO() as output:
            image.convert("RGBA").save(output, "PNG")
            return output.getvalue()
    except (OSError, Image.DecompressionBombError):
        return b""


def export_selection(socket_path, operation):
    try:
        text = subprocess.check_output(
            ["xclip", "-selection", TEXT_SELECTIONS[operation], "-out", "-target", "UTF8_STRING"],
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1,
        )
        if not text or len(text) > MAX_TEXT_SIZE:
            return b""
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(2)
            client.connect(str(socket_path))
            client.sendall(operation + text)
        return text
    except (OSError, subprocess.SubprocessError):
        return b""


def own_selection(socket_path):
    from Xlib import X, Xatom, display, protocol
    from Xlib.ext import xfixes

    xserver = display.Display()
    clipboard, primary, targets, png, utf8, incr = (
        xserver.intern_atom(name)
        for name in ("CLIPBOARD", "PRIMARY", "TARGETS", "image/png", "UTF8_STRING", "INCR")
    )
    owner = xserver.screen().root.create_window(0, 0, 1, 1, 0, X.CopyFromParent)
    owner_notify = owner_notify_subcode = None
    if shutil.which("xclip") and xserver.has_extension("XFIXES"):
        xserver.xfixes_query_version()
        owner_notify, owner_notify_subcode = xserver.extension_event.SetSelectionOwnerNotify
        for selection in (clipboard, primary):
            xserver.xfixes_select_selection_input(owner, selection, xfixes.XFixesSetSelectionOwnerNotifyMask)
    else:
        print("sandboxed-codex: Text copying needs the updated container image.", file=sys.stderr)
    owner.set_selection_owner(clipboard, X.CurrentTime)
    xserver.sync()
    pending = {}
    local_text = b""
    while True:
        event = xserver.next_event()
        if event.type == owner_notify and event.sub_code == owner_notify_subcode:
            if (
                not event.owner
                or event.owner == owner
                or xserver.get_selection_owner(event.selection) != event.owner
            ):
                continue
            data = export_selection(socket_path, b"C" if event.selection == clipboard else b"P")
            if event.selection == clipboard:
                local_text = data
                # Resume serving desktop images after taking a copy of the native selection.
                owner.set_selection_owner(clipboard, event.selection_timestamp)
                xserver.flush()
            continue
        if event.type == X.PropertyNotify and event.state == X.PropertyDelete:
            key = (event.window.id, event.atom)
            if key in pending:
                target, data, offset, _ = pending[key]
                chunk = data[offset : offset + X11_CHUNK_SIZE]
                event.window.change_property(event.atom, target, 8, chunk)
                if chunk:
                    pending[key] = (target, data, offset + len(chunk), time.monotonic())
                else:
                    del pending[key]
                xserver.flush()
        if event.type != X.SelectionRequest:
            continue

        requestor = event.requestor
        prop = event.property or event.target
        result = X.NONE
        data = b""
        if event.target == targets:
            supported = [targets, png]
            if local_text:
                supported.append(utf8)
            requestor.change_property(prop, Xatom.ATOM, 32, supported)
            result = prop
        elif event.target == png:
            data = read_png(socket_path)
            if data:
                local_text = b""
        elif event.target == utf8:
            data = local_text
        if data:
            result = prop
            if len(data) <= X11_CHUNK_SIZE:
                requestor.change_property(prop, event.target, 8, data)
            else:
                # X11 cannot fit a large clipboard payload in one property request.
                now = time.monotonic()
                pending = {key: value for key, value in pending.items() if now - value[3] < 8}
                requestor.change_attributes(event_mask=X.PropertyChangeMask)
                requestor.change_property(prop, incr, 32, [len(data)])
                pending[(requestor.id, prop)] = (event.target, data, 0, now)
        requestor.send_event(
            protocol.event.SelectionNotify(
                time=event.time,
                requestor=requestor,
                selection=event.selection,
                target=event.target,
                property=result,
            )
        )
        xserver.flush()


def main():
    mode, *command = sys.argv[1:]
    script = Path(__file__).resolve()
    socket_path = script.with_name(SOCKET_NAME)
    if mode == "serve":
        serve(socket_path)
    elif mode == "selection":
        from Xlib.error import ConnectionClosedError

        try:
            own_selection(socket_path)
        except ConnectionClosedError:
            # xvfb-run closes the private display when Codex exits.
            pass
    elif mode == "x-session":
        subprocess.Popen(
            [sys.executable, str(script), "selection"],
            stdin=subprocess.DEVNULL,
        )
        os.execvp(command[0], command)
    elif mode == "session":
        if shutil.which("xvfb-run") and shutil.which("Xvfb") and shutil.which("xauth"):
            os.execvp(
                "xvfb-run",
                ["xvfb-run", "-a", sys.executable, str(script), "x-session", *command],
            )
        print("sandboxed-codex: Clipboard images need the updated container image.", file=sys.stderr)
        os.execvp(command[0], command)


if __name__ == "__main__":
    main()
