"""Entry point of the MCP server."""

import importlib
import pkgutil

from fl_mcp import tools
from fl_mcp.core import mcp

for _module in pkgutil.walk_packages(tools.__path__, f"{tools.__name__}."):
    importlib.import_module(_module.name)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
