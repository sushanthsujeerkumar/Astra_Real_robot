#!/usr/bin/env python3
"""Pre-flight check for the RPLidar A1.

The A1 can wedge (stops answering commands) if the previous session was
killed mid-scan — e.g. power cut or an e-stopped launch. A USB re-enumeration
(equivalent to replugging the cable) recovers it. This runs before the
rplidar node starts: if the lidar answers GET_HEALTH it exits immediately,
otherwise it USB-resets the adapter and waits for it to come back.

Needs write access to the CP2102's /dev/bus/usb node — granted to the
dialout group by /etc/udev/rules.d/99-rplidar.rules.
Always exits 0 so it never blocks the launch.
"""
import fcntl
import glob
import os
import sys
import time

PORT = '/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0'
VID, PID = '10c4', 'ea60'
USBDEVFS_RESET = 21780


def log(msg):
    print(f'[rplidar-preflight] {msg}', flush=True)


def healthy():
    try:
        import serial
        with serial.Serial(PORT, 115200, timeout=1.5) as s:
            s.write(b'\xa5\x25')          # STOP any leftover scan
            time.sleep(0.3)
            s.reset_input_buffer()
            s.write(b'\xa5\x52')          # GET_HEALTH
            resp = s.read(10)
        return len(resp) == 10 and resp[:2] == b'\xa5\x5a'
    except Exception as e:
        log(f'serial check failed: {e}')
        return False


def usb_node():
    for dev in glob.glob('/sys/bus/usb/devices/*'):
        try:
            vid = open(os.path.join(dev, 'idVendor')).read().strip()
            pid = open(os.path.join(dev, 'idProduct')).read().strip()
            if (vid, pid) == (VID, PID):
                bus = int(open(os.path.join(dev, 'busnum')).read())
                num = int(open(os.path.join(dev, 'devnum')).read())
                return f'/dev/bus/usb/{bus:03d}/{num:03d}'
        except (OSError, ValueError):
            continue
    return None


def main():
    if healthy():
        log('lidar healthy')
        return
    node = usb_node()
    if not node:
        log('CP2102 not found on USB — is the lidar plugged in?')
        return
    log(f'lidar not responding — USB-resetting {node}')
    try:
        with open(node, 'wb') as f:
            fcntl.ioctl(f, USBDEVFS_RESET, 0)
    except OSError as e:
        log(f'usb reset failed ({e}) — check udev rule 99-rplidar.rules')
        return
    for _ in range(20):                   # wait for re-enumeration
        time.sleep(0.5)
        if os.path.exists(PORT):
            break
    time.sleep(1.0)
    log('lidar healthy after reset' if healthy() else
        'still not responding — power-cycle the lidar USB cable')


if __name__ == '__main__':
    main()
    sys.exit(0)
