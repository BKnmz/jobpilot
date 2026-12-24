"""Compatibility alias: the LinkedIn reader now lives in jobpilot.portals.linkedin.

`import jobpilot.linkedin` returns that very module (not a copy), so code that reads or patches
`jobpilot.linkedin.X` (tests, the Pro add-on) keeps working and sees the same objects."""
import sys

from .portals import linkedin as _portal_module

sys.modules[__name__] = _portal_module
