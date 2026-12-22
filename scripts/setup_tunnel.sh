#!/bin/bash
#
# Retired 2026-12-22. It does nothing but say where to go instead.
#
# It pointed the tunnel at port 8080, where nothing listens, and installed a
# system service with sudo before it had checked that anything worked.

echo "scripts/setup_tunnel.sh was retired on 2026-12-22. It set up nothing, and changed nothing, just now."
echo ""
echo "It used to point the tunnel at a port nothing listens on. Use these instead:"
echo "  the guide:   docs/START_YOUR_OWN.md, the step \"Reach it from anywhere\""
echo "  the script:  ./start_always_on.sh  starts the Stack and prints the tunnel's steps"
echo ""
echo "If you ran the old script before, it wrote ~/.cloudflared/config.yml and installed"
echo "a system service. Look at both before you follow the new step. The service is"
echo "removed with:  sudo cloudflared service uninstall"
exit 1
