"""JobPilot launcher for the Windows installer. Run by pythonw.exe, so it has no console.

All logic lives in jobpilot/launcher.py; this file only says where the installed app is.
"""
from pathlib import Path

from jobpilot.launcher import main

main(app_dir=Path(__file__).resolve().parent)
