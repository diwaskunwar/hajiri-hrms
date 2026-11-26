"""Fixed values of the devices slice, shared by services, serializers and forms."""
import re

ROLES = ('hr', 'admin')
# Punch sources that are not terminals: never listed on the Devices page and never disabled from it.
PSEUDO_VENDORS = ('mobile', 'kiosk', 'manual')
COMMANDS = ('CHECK', 'INFO', 'REBOOT', 'LOG', 'DATA QUERY USERINFO', 'CLEAR LOG')
# The command picker on the Devices page offers these; CLEAR LOG has its own dialog because it needs a reason.
PAGE_COMMANDS = ('CHECK', 'INFO', 'LOG', 'REBOOT', 'DATA QUERY USERINFO')
# Commands that delete data on the terminal: queued only after a second person approves them, with a reason.
APPROVAL_COMMANDS = ('CLEAR LOG',)
COMMAND_REQUEST = 'device_command_request'          # the workflow object type of such a request
REASON_MIN, REASON_MAX = 10, 500

# Terminals an administrator can add on the Devices page, and the protocol each one pushes with (the gateway
# registers nothing by itself; a terminal must be added here before its first contact).
VENDOR_PROTOCOL = {'zkteco': 'adms', 'hikvision': 'isapi'}
# How long a new registration waits for the terminal's first contact (hours).
REGISTRATION_HOURS, REGISTRATION_HOURS_MAX = 72, 720
SERIAL_MESSAGE = 'serial number must be 1 to 64 letters, digits, dots, dashes, underscores or colons'
# A source binding wider than this does not identify a terminal (a /8 or 0.0.0.0/0 would bind to everyone).
MIN_PREFIX = {4: 16, 6: 48}

# Who reviews punches the gateway held back: the attendance area (hr, attendance_admin and admin).
QUARANTINE_MODULE = 'attendance'
QUARANTINE_BULK_MAX = 500
VENDOR = {'zkteco': 'ZKTeco', 'hikvision': 'Hikvision', 'suprema': 'Suprema'}
PROTOCOL = {'adms': 'ADMS push', 'isapi': 'ISAPI'}

# Terminal PINs are plain digits/letters; anything else could smuggle extra fields or commands into the device
# protocol. \Z, not $: Python's $ also matches before a trailing newline.
PIN_RE = re.compile(r'^[A-Za-z0-9]{1,24}\Z')
PIN_MESSAGE = 'PIN must be 1 to 24 letters or digits'

# A terminal that has not been heard from for this long is offline.
OFFLINE_AFTER_SECONDS = 120
