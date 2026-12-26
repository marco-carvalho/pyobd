#!/usr/bin/env python
###########################################################################
# obd_vin.py
#
# Reads the VIN from cars that don't report it the standard OBD-II way
# (mode 09 PID 02), such as many European cars from before about 2005.
#
# On K-line cars the engine ECU is asked directly with the KWP2000 service
# "read ECU identification", 1A 90 (90 = VIN). Everything here only reads,
# nothing is ever written to the car.
#
# pyOBD calls read_vin() when it connects. To try harder, disconnect pyOBD,
# turn the ignition on and run this file from a terminal:
#
#     python obd_vin.py                  (finds the adapter by itself)
#     python obd_vin.py /dev/ttyUSB0     (or COM3, or socket://192.168.0.10:35000)
#
# It also tries a direct session with the engine ECU, and saves every raw
# answer to vin_log.txt.
#
# This file is part of pyOBD (GPL v2 or later, see COPYING).
###########################################################################

import re
import sys

import obd

# A VIN has 17 characters and never contains I, O or Q
VIN_PATTERN = re.compile(r"[A-HJ-NPR-Z0-9]{17}")

# ELM protocol number -> the header the ELM uses for normal OBD-II requests
OBD_HEADERS = {
    "3": b"68 6A F1",  # ISO 9141-2
    "4": b"C0 33 F1",  # KWP2000, 5 baud init
    "5": b"C0 33 F1",  # KWP2000, fast init
}

# usual address of the engine ECU on the K-line
DEFAULT_ENGINE = 0x11


def valid_vin(text):
    """ True if text looks like a real VIN (not an empty 0000... one) """
    return bool(VIN_PATTERN.fullmatch(text)) and len(set(text)) > 1


def find_vin(lines):
    """ the VIN in the raw answer to 1A 90, or None """
    for line in lines:
        line = line.replace(" ", "")
        if len(line) % 2 or not re.fullmatch(r"[0-9A-Fa-f]+", line):
            continue  # NO DATA, BUS INIT: OK and so on
        data = bytes.fromhex(line)
        start = data.find(b"\x5A\x90")  # 5A = positive answer to 1A
        if start < 0:
            continue
        vin = data[start + 2:start + 19].decode("latin-1")
        if valid_vin(vin):
            return vin
    return None


def ask(connection, cmd, log):
    """ send one raw command and keep the answer in the log """
    lines = connection.query_raw(cmd)
    log.append("%-20s -> %s" % (cmd.decode(), " | ".join(lines) or "(no answer)"))
    return lines


def ask_engine(connection, address, log):
    """ ask the ECU at this address for its VIN, inside the running session """
    # On protocols 4 and 5 the ELM puts the length into the first byte itself
    ask(connection, b"ATSH 82 %02X F1" % address, log)
    return find_vin(ask(connection, b"1A90", log))


def read_vin(connection, log=None):
    """ VIN as text, or None. connection is an obd.OBD that is connected. """
    log = [] if log is None else log

    # The standard way. Forced, because some cars answer it without listing it.
    r = connection.query(obd.commands.VIN, force=True)
    raw = [str(f.raw) for m in r.messages for f in m.frames]
    log.append("%-20s -> %s" % ("0902", " | ".join(raw) or "(no usable answer)"))
    if r.value:
        vin = r.value.decode("latin-1")
        log.append("Standard VIN: " + vin)
        return vin

    normal_header = OBD_HEADERS.get(connection.protocol_id())
    if normal_header is None:
        return None  # not a K-line car

    address = connection.engine_address() or DEFAULT_ENGINE
    try:
        return ask_engine(connection, address, log)
    finally:
        # always go back, or the sensors would stop working
        ask(connection, b"ATSH " + normal_header, log)


def read_vin_direct(connection, address, log):
    """
        Starts a separate session with the engine ECU, the way manufacturer
        tools do, and asks for the VIN there. This ends the normal OBD-II
        session, so close the connection afterwards.
    """
    target = b"%02X" % address
    for protocol, setup, init in ((b"5", None, b"ATFI"),              # fast init
                                  (b"4", b"ATIIA " + target, b"ATSI")):  # 5 baud init
        ask(connection, b"ATPC", log)  # end the previous session
        ask(connection, b"ATSP" + protocol, log)
        ask(connection, b"ATSH 81 " + target + b" F1", log)
        ask(connection, b"ATWM 81 " + target + b" F1 3E", log)  # keep-alive message
        if setup:
            ask(connection, setup, log)
        answer = ask(connection, init, log)
        if not any("OK" in line for line in answer):
            continue
        vin = find_vin(ask(connection, b"1A90", log))
        if vin:
            return vin
        ask(connection, b"1A80", log)  # all identification data, for the log
    return None


def main():
    port = sys.argv[1] if len(sys.argv) > 1 else None
    connection = obd.OBD(portstr=port, fast=False, timeout=10, check_voltage=False)
    if not connection.is_connected():
        print("\nNo connection to the car. Is the ignition on, and pyOBD disconnected?")
        return 1

    log = ["Protocol: " + connection.protocol_name()]
    address = connection.engine_address()
    log.append("Engine address: " + ("unknown" if address is None else "%02X" % address))
    vin = None
    try:
        ask(connection, b"ATI", log)
        ask(connection, b"0900", log)
        vin = read_vin(connection, log)
        if vin is None and connection.protocol_id() in OBD_HEADERS:
            addresses = [DEFAULT_ENGINE]
            if address not in (None, DEFAULT_ENGINE):
                addresses.insert(0, address)
            for a in addresses:
                vin = read_vin_direct(connection, a, log)
                if vin:
                    break
            ask(connection, b"ATSP0", log)  # back to automatic protocol
    finally:
        connection.close()
        log.append("VIN: " + (vin or "not found"))
        with open("vin_log.txt", "w", encoding="utf-8") as fh:
            fh.write("\n".join(log) + "\n")

    print("\n" + "=" * 60)
    print("\n".join(log))
    print("=" * 60)
    print("Saved to vin_log.txt")
    return 0 if vin else 1


if __name__ == "__main__":
    sys.exit(main())
