# Start-up file for the thermostat board. Keep this file as it is: it is what
# keeps the board reachable over Wi-Fi when thermostat.py is broken.
#
# Normal running is thermostat.py. If that cannot start, or stops with an
# error, rescue.py takes over so the file can be replaced over the network.

try:
    import thermostat
except KeyboardInterrupt:             # Ctrl-C over USB: stop, as usual
    raise
except BaseException as e:            # syntax error, crash, out of memory, anything
    import rescue
    rescue.run(e)
