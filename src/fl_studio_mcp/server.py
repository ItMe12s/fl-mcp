"""Entry point of the MCP server."""

import importlib
import pkgutil

from fl_studio_mcp import tools
from fl_studio_mcp.core import mcp

for _module in pkgutil.iter_modules(tools.__path__):
    importlib.import_module(f"{tools.__name__}.{_module.name}")


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
