"""
Play on another device.

Every open player and Watch mode tab registers itself as a device over the realtime socket
(messages.py), its presence and playback state are kept in Dragonfly with a short expiry
(presence.py), and the account's other devices send it commands through the API, delivered
over the same socket (commands.py). Devices belong to one account and are only ever listed
for and addressed by that account.
"""
