"""Where this computer can be reached by other devices on the local network."""
from __future__ import annotations

import socket

from flask import current_app


def lan_address() -> str | None:
    """This computer's address on the network it uses to reach the outside, for example 192.168.1.44."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 80))      # no packet is sent; this only picks the outgoing interface
            address = probe.getsockname()[0]
    except OSError:
        return None
    return None if address.startswith("127.") or address == "0.0.0.0" else address


def phone_url() -> str | None:
    """The address a phone on the same network can open, or None when DiaCare was started for this
    computer only (start_pc_only.bat). run.py records the port in LAN_PORT when it is started for phones."""
    port = current_app.config.get("LAN_PORT")
    if not port:
        return None
    address = lan_address()     # looked up each time: it changes when the computer joins another network
    return f"http://{address}:{port}" if address else None
