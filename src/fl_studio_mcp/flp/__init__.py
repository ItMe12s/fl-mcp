"""Reading and editing FL Studio project files. Pure file format code, no running FL needed."""

from fl_studio_mcp.flp.events import FlpError
from fl_studio_mcp.flp.project import FlpProject

__all__ = ["FlpError", "FlpProject"]
