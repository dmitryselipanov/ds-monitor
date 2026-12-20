"""The iPad control surface: a Home Screen web page that follows what's in front on the Mac.

    iPad page ⇄ (HTTP + Server-Sent Events) ⇄ server.py in DS Monitor ⇄ Eclectic's API (localhost:17525)
                                                     └→ actions.py: Keyboard Maestro, Shortcuts,
                                                        menu commands, keys, AppleScript, Finder

pages.py    page files (JSON) and which page fits the front app and window
actions.py  what a button does on the Mac
focus.py    which app and window are in front (macOS notifications, polling fallback)
eclectic.py Eclectic's HTTP API and event feed, kept as a small state for the page
ws.py       a minimal WebSocket client and server (standard library only)
mock_eclectic.py  a stand-in Eclectic for building and testing without it
server.py   the web server the iPad talks to, and the hub that ties the parts together
import_metagrid.py  turns MetaGrid Pro grids into page files
"""
