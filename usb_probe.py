"""Identify the firmware without sending any motion or laser commands."""

from pathlib import Path
from time import monotonic, sleep


def read_identification(device, timeout=5):
    deadline = monotonic() + timeout
    identification = None

    while monotonic() < deadline:
        reply = device.readline()
        if not reply:
            sleep(.01)
            continue
        line = reply.decode("ascii", errors="replace").strip()
        if line.startswith("FIRMWARE_NAME:"):
            identification = line
        elif identification and (line == "ok" or line.startswith("ok ")):
            return identification
    raise TimeoutError("Aucune identification Marlin complète reçue à 250 000 bauds.")


def open_usb():
    try:
        import serial
    except ImportError as error:
        raise ValueError("Le diagnostic USB nécessite le paquet python3-serial.") from error

    ports = sorted(set(Path("/dev").glob("ttyACM*")) | set(Path("/dev").glob("ttyUSB*")))
    if not ports:
        raise ValueError("Aucun port USB série détecté. Vérifie le câble USB et le HAT.")
    if len(ports) != 1:
        raise ValueError("Plusieurs ports USB série détectés. Débranche les autres appareils série.")

    try:
        device = serial.Serial(str(ports[0]), 250000, timeout=.2, write_timeout=1, exclusive=True)
    except serial.SerialException as error:
        raise ValueError(f"Impossible d’utiliser {ports[0]} : {error}") from error
    try:
        # Opening the serial port can reset the Mega.
        sleep(3)
        device.reset_input_buffer()
        return device
    except OSError:
        device.close()
        raise


def identify_connection(device):
    device.write(b"M115\n")
    return read_identification(device)


def identify_usb():
    with open_usb() as device:
        return {"port": device.port, "firmware": identify_connection(device)}
