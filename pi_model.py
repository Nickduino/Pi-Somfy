#!/usr/bin/python3
# Raspberry Pi model detection shared by operateShutters.py and receiver.py.
#
# Pi 5 (and the other BCM2712 boards) route the GPIO header through the RP1
# southbridge, which pigpio cannot drive — those boards need lgpio instead.
# Everything else keeps using pigpio.
#
# Only the standard library is imported here on purpose: receiver.py must stay
# importable on a plain dev machine without ephem/pigpio/lgpio installed.

import os
import re

PI5_MODEL_MARKERS = ("Pi 5", "Compute Module 5")
BCM2712_PROCESSOR_ID = 4  # /proc/cpuinfo revision bits 12-15 for the Pi 5 SoC

RP1_GPIOCHIP_LABEL = "pinctrl-rp1"
LEGACY_RP1_GPIOCHIPS = (4, 0)  # older Pi 5 kernels used 4, newer ones 0
# _IOR(0xB4, 0x01, struct gpiochip_info { char name[32]; char label[32]; __u32 lines; })
GPIO_GET_CHIPINFO_IOCTL = 0x8044B401
GPIOCHIP_INFO_SIZE = 68


def read_device_tree_model():
    """Board name from the device tree, or None when it is not readable.

    Not readable inside containers that do not bind-mount /proc/device-tree.
    """
    try:
        with open('/proc/device-tree/model', 'r') as f:
            return f.read().replace('\x00', '').strip()
    except (FileNotFoundError, PermissionError, OSError):
        return None


def model_is_pi5(model):
    return any(marker in model for marker in PI5_MODEL_MARKERS)


def cpuinfo_is_pi5():
    """True when the /proc/cpuinfo revision code identifies a BCM2712 board.

    Decoding the processor field beats matching a hard-coded list of revision
    codes, which silently misses every board released after it was written.
    """
    try:
        with open('/proc/cpuinfo', 'r') as f:
            for line in f:
                if not line.startswith('Revision'):
                    continue
                revision = int(line.split(':', 1)[1].strip(), 16)
                if not revision & (1 << 23):  # old-style code: pre-Pi 2 board
                    return False
                return ((revision >> 12) & 0xF) == BCM2712_PROCESSOR_ID
    except (FileNotFoundError, PermissionError, OSError, IndexError, ValueError):
        pass
    return False


def list_gpiochips():
    """Sorted chip numbers of the /dev/gpiochipN devices present."""
    try:
        names = os.listdir('/dev')
    except OSError:
        return []
    chips = []
    for name in names:
        match = re.match(r'gpiochip(\d+)$', name)
        if match:
            chips.append(int(match.group(1)))
    return sorted(chips)


def read_gpiochip_label(chip):
    """Kernel label of /dev/gpiochipN (e.g. "pinctrl-rp1"), or None."""
    try:
        import fcntl
    except ImportError:  # not Linux
        return None
    try:
        fd = os.open('/dev/gpiochip%d' % chip, os.O_RDONLY)
    except OSError:
        return None
    try:
        info = bytearray(GPIOCHIP_INFO_SIZE)
        fcntl.ioctl(fd, GPIO_GET_CHIPINFO_IOCTL, info)
    except OSError:
        return None
    finally:
        os.close(fd)
    return bytes(info[32:64]).split(b'\0', 1)[0].decode('ascii', 'replace')


def find_rp1_gpiochip():
    """Number of the gpiochip driving the Pi 5 header (RP1), or None.

    The kernel numbers gpiochips dynamically, so the RP1 has shown up as
    gpiochip4, gpiochip0 and even gpiochip15 depending on the kernel
    (issue #181). Its label is stable, so look it up by label instead.
    """
    for chip in list_gpiochips():
        if read_gpiochip_label(chip) == RP1_GPIOCHIP_LABEL:
            return chip
    return None


def lgpio_chip_candidates():
    """gpiochip numbers to try, in order, when opening the Pi 5 header with lgpio."""
    chip = find_rp1_gpiochip()
    if chip is not None:
        return [chip]
    return list(LEGACY_RP1_GPIOCHIPS)


def has_rp1_gpiochip():
    """True when an RP1 gpiochip (Pi 5) is present.

    Prefers the chip label. Without it, falls back to checking that
    /dev/gpiochip4 is a real chip of its own: Raspberry Pi OS Bookworm ships a
    /dev/gpiochip4 compatibility symlink to gpiochip0 on older boards, so mere
    existence proves nothing (a Pi Zero W was detected as a Pi 5, issue #180).
    """
    if find_rp1_gpiochip() is not None:
        return True
    try:
        rp1 = os.stat('/dev/gpiochip4')
    except OSError:
        return False
    try:
        soc = os.stat('/dev/gpiochip0')
    except OSError:
        return True
    return rp1.st_rdev != soc.st_rdev


def detect_pi5():
    model = read_device_tree_model()
    if model:
        # The device tree knows exactly which board this is — trust it and do
        # not let the weaker heuristics below override it.
        return model_is_pi5(model)
    if cpuinfo_is_pi5():
        return True
    return has_rp1_gpiochip()
