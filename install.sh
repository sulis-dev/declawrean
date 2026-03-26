#!/usr/bin/env bash
# DeClawrean install script
set -e

echo "🦞⏰ Installing DeClawrean..."

if ! command -v pipx &>/dev/null; then
    echo "pipx not found — installing..."
    python3 -m pip install --user pipx
    python3 -m pipx ensurepath
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
pipx install "$SCRIPT_DIR" --force

echo ""
echo "✅ DeClawrean installed! Run 'declawrean init' to get started."
