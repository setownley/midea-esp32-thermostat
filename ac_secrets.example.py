# Copy this file to ac_secrets.py and fill it in. ac_secrets.py is in .gitignore.
# It is copied to the ESP32 next to thermostat.py and is also read by the PC scripts.
WIFI_SSID = "your-wifi-name"          # 2.4 GHz
WIFI_PASSWORD = "your-wifi-password"
AC_IP = "192.168.1.50"                # give the AC a fixed address in your router
AC_ID = 123456789012345               # device ID, see README.md, Part A
TOKEN = "128 hex characters"          # see README.md, Part A
KEY = "64 hex characters"             # see README.md, Part A

# Optional: control over the local network with acctl.py (see README.md).
# Leave CTL_PASSWORD empty to keep the board read-only on the network.
CTL_PASSWORD = ""                     # choose your own; the same value on the PC and the board
BOARD_IP = "192.168.1.60"             # the thermostat board's address; used on the PC only
