"""Start DiaCare AI.   Usage:  start_pc_only.bat   (or  python run.py [--lan] [--port 8000] [--no-browser])

By default the app is only reachable from this computer. --lan also opens it to other devices
on the same network (for example a phone on the same Wi-Fi), over plain http.
"""
from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

from diacare import config, create_app
from diacare.db import connect
from diacare.network import lan_address


def port_is_free(host: str, port: int) -> bool:
    """True only if nothing on this computer uses the port, on any of its addresses.

    Windows lets one program listen on 127.0.0.1:8000 while another listens on 0.0.0.0:8000 (all
    addresses). A copy started for this computer only would then quietly take the local traffic
    away from a copy started for phones. So every address is tried, and so is a real connection.
    """
    for address in {host, "127.0.0.1", "0.0.0.0"}:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind((address, port))
            except OSError:
                return False
    return not reachable_at("127.0.0.1", port)


def free_port(host: str, wanted: int) -> int:
    last = min(wanted + 29, 65535)
    for port in range(wanted, last + 1):
        if port_is_free(host, port):
            return port
    sys.exit(f"No free port between {wanted} and {last}. Close the other program or use --port.")



def diacare_already_at(port: int) -> bool:
    """True if another DiaCare AI window is already serving on this port of this computer."""
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # never through a system proxy
    for path in ("/api/ping", "/login"):
        try:
            with direct.open(f"http://127.0.0.1:{port}{path}", timeout=3) as reply:
                if config.APP_NAME.encode() in reply.read(4000):
                    return True
        except (OSError, ValueError):
            continue
    return False


def reachable_at(address: str, port: int) -> bool:
    """True if something accepts connections on this computer's network address, not only on 127.0.0.1."""
    try:
        with socket.create_connection((address, port), timeout=1.5):
            return True
    except OSError:
        return False


def console_takes_colour() -> bool:
    """True if this window understands colour codes; on Windows they are switched on first."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.GetStdHandle.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel32.GetStdHandle(-11))            # standard output
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False                                                # not a console window
        if mode.value & 0x0004:                                         # ENABLE_VIRTUAL_TERMINAL_PROCESSING
            return True
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


def console_qr(link: str) -> list[str] | None:
    """A QR code for ``link`` as lines to print in this window, or None when that is not possible."""
    if not config.APK_PATH.is_file() or not sys.stdout or not sys.stdout.isatty():
        return None         # no app to download, or the output goes to a file and not to a window
    try:
        from diacare.services import qr
        return qr.terminal(link, colour=console_takes_colour())
    except (ValueError, OSError):
        return None


def main():
    parser = argparse.ArgumentParser(description="Start the DiaCare AI web app.")
    parser.add_argument("--lan", action="store_true", help="also accept connections from other devices on the network")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser automatically")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be a number between 1 and 65535, for example --port 8080")

    try:
        sys.stdout.reconfigure(line_buffering=True)     # show each line at once, also when output is redirected
    except (AttributeError, ValueError):
        pass
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    app = create_app()
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    already_running = diacare_already_at(args.port)     # asked before anything is opened on the port
    port = free_port(host, args.port)
    url = f"http://127.0.0.1:{port}"
    if args.lan:
        app.config["LAN_PORT"] = port       # lets the pages show the address (and a QR code) for phones

    # Already running in another window? Then a second copy only causes confusion (two windows, two
    # ports). Reuse the running one, unless phones are wanted and that one cannot be reached by them.
    old_window_note = False
    if already_running:
        running = f"http://127.0.0.1:{args.port}"
        address = lan_address()
        shared = bool(address) and reachable_at(address, args.port)
        if shared or not args.lan:
            print()
            print(f"  {config.APP_NAME} is already running in another window.")
            print(f"  Open  {running}  in your browser.")
            if shared:
                print(f"  From another device on this network:  http://{address}:{args.port}")
            print("  To restart it, close that other window first. This window closes by itself.")
            print()
            if not args.no_browser:
                webbrowser.open(running)
            time.sleep(6)
            return
        old_window_note = True

    con = connect(app.config["DATABASE"])
    try:
        users = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        demo = con.execute("SELECT COUNT(*) FROM users WHERE is_demo = 1").fetchone()[0]
    finally:
        con.close()

    # With a QR code the whole message is kept to 29 lines, so that the code and the addresses below it
    # are all in view in a console window of the usual 30 lines.
    address = lan_address() if args.lan else None
    code = console_qr(f"http://{address}:{port}/app/DiaCare_AI.apk") if address else None
    qr_shown = False
    print()
    if code:
        try:
            print(f"  {config.APP_NAME} {config.APP_VERSION} is running. Scan this code with the phone to get the Android app:")
            print()
            for line in code:
                print("      " + line)
            print()
            qr_shown = True
        except UnicodeError:        # a console that cannot show the block characters
            print()
    if not qr_shown:
        print(f"  {config.APP_NAME} {config.APP_VERSION} is running.")
    print(f"  Open  {url}  in your browser.")
    if old_window_note:
        print(f"  NOTE: another {config.APP_NAME} window is still open on port {args.port}, for this computer only.")
        print(f"        Phones cannot use that one, so this copy runs on port {port}. To get back to the usual")
        print("        port, close every DiaCare AI window and start again.")
    elif port != args.port:
        print(f"  (Port {args.port} is already in use by another program, so port {port} is used.)")
    if args.lan:
        if address:
            print(f"  From another device on this network:  http://{address}:{port}")
        if not qr_shown:
            print("  The sign-in page shows a QR code: scan it with the phone to download the Android app.")
        print("  Windows may ask whether to allow Python through the firewall: allow it (private and public networks).")
        if demo:
            print("  WARNING: the demo accounts use a published password. Anyone on this network can sign in with them.")
    if not users:
        print("  There are no accounts yet. Run  scripts\\manage.bat seed-demo  or  scripts\\manage.bat create-user --role admin ...")
    print("  Keep this window open. Press Ctrl+C to stop.")
    if not qr_shown:
        print()

    # Ask Windows now whether its text recognition is available, so the first visit to the
    # Reports page does not have to wait for the answer.
    from diacare.services import extraction
    threading.Thread(target=extraction.ocr_status, daemon=True).start()

    if not args.no_browser:
        threading.Timer(1.2, webbrowser.open, [url]).start()
    try:
        try:
            from waitress import serve
        except ImportError:
            app.run(host=host, port=port, threaded=True)
        else:
            serve(app, host=host, port=port, threads=8, ident=None)
    except KeyboardInterrupt:
        pass
    print("  Stopped.")


if __name__ == "__main__":
    main()
