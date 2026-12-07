"""Allow `python -m zano_chain_health_monitor` to run the CLI."""

import sys

from zano_chain_health_monitor.cli import main

if __name__ == "__main__":
    sys.exit(main())
