#!/usr/bin/env bash
#
# superclaude Legacy Cleanup Script
# Removes old superclaude-related files from the Claude Code config directory
# (${CLAUDE_CONFIG_DIR:-$HOME/.claude}). Each item is backed up first; an item
# whose backup fails is kept, and the script then exits 1.
#

set -euo pipefail

CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
BACKUP_DIR="$HOME/.claude-superclaude-backup-$(date +%Y%m%d_%H%M%S)"

echo "🧹 superclaude Legacy Cleanup"
echo "=============================="
echo ""

# Check if .claude directory exists
if [[ ! -d "$CLAUDE_DIR" ]]; then
    echo "✅ No $CLAUDE_DIR directory found - nothing to clean"
    exit 0
fi

# List of superclaude-related files/directories to remove
SUPERCLAUDE_ITEMS=(
    # superclaude plugin (if exists)
    "plugins/superclaude@superclaude"

    # Legacy superclaude configs (if any)
    "superclaude.json"
    "superclaude_config.json"
)

SKIPPED_COUNT=0

# Back up then remove one item. Returns 0 when removed, 1 when absent, and
# 2 when the backup failed (the item is kept).
backup_and_remove() {
    local item="$1"
    local full_path="$CLAUDE_DIR/$item"

    if [[ ! -e "$full_path" ]] && [[ ! -L "$full_path" ]]; then
        return 1
    fi
    echo "📦 Backing up: $item"
    if ! { mkdir -p "$BACKUP_DIR/$(dirname "$item")" &&
        cp -R "$full_path" "$BACKUP_DIR/$item"; }; then
        echo "⚠️  Backup failed, keeping: $item" >&2
        return 2
    fi

    echo "🗑️  Removing: $item"
    rm -rf "$full_path"
    return 0
}

echo "🔍 Scanning for superclaude files..."
echo ""

FOUND_COUNT=0
for item in "${SUPERCLAUDE_ITEMS[@]}"; do
    rc=0
    backup_and_remove "$item" || rc=$?
    if [[ $rc -eq 0 ]]; then
        FOUND_COUNT=$((FOUND_COUNT + 1))
    elif [[ $rc -eq 2 ]]; then
        SKIPPED_COUNT=$((SKIPPED_COUNT + 1))
    fi
done

# Clean up settings.json if it contains superclaude plugin reference
SETTINGS_FILE="$CLAUDE_DIR/settings.json"
if [[ -f "$SETTINGS_FILE" ]]; then
    if grep -q "superclaude@superclaude" "$SETTINGS_FILE" 2>/dev/null; then
        echo "📦 Backing up: settings.json"
        if ! { mkdir -p "$BACKUP_DIR" &&
            cp "$SETTINGS_FILE" "$BACKUP_DIR/settings.json"; }; then
            echo "⚠️  Backup failed, keeping: settings.json" >&2
            SKIPPED_COUNT=$((SKIPPED_COUNT + 1))
        else
            echo "🧹 Removing superclaude plugin from settings.json"
            # Use Python to properly manipulate JSON
            python3 - <<'PYEOF' "$SETTINGS_FILE"
import json
import sys

settings_file = sys.argv[1]

try:
    with open(settings_file, 'r') as f:
        settings = json.load(f)

    # Remove superclaude plugin
    if 'enabledPlugins' in settings:
        if 'superclaude@superclaude' in settings['enabledPlugins']:
            del settings['enabledPlugins']['superclaude@superclaude']
            print(f"   ✅ Removed superclaude@superclaude from enabledPlugins")

        # Remove enabledPlugins if empty
        if not settings['enabledPlugins']:
            del settings['enabledPlugins']

    with open(settings_file, 'w') as f:
        json.dump(settings, f, indent=2)
        f.write('\n')

except Exception as e:
    print(f"   ⚠️  Failed to update settings.json: {e}", file=sys.stderr)
    sys.exit(1)
PYEOF
            FOUND_COUNT=$((FOUND_COUNT + 1))
        fi
    fi
fi

echo ""
echo "=============================="

if [[ $FOUND_COUNT -eq 0 ]] && [[ $SKIPPED_COUNT -eq 0 ]]; then
    echo "✅ No superclaude files found - already clean!"
    rmdir "$BACKUP_DIR" 2>/dev/null || true
elif [[ $FOUND_COUNT -eq 0 ]]; then
    echo "⚠️  Nothing removed"
else
    echo "🎉 Cleanup complete!"
    echo ""
    echo "📦 Backup saved to:"
    echo "   $BACKUP_DIR"
    echo ""
    echo "Removed $FOUND_COUNT superclaude-related item(s)"
fi

echo ""
echo "ℹ️  Note: Official Claude Code files were NOT touched"
echo "   (history.jsonl, mcp.json, projects/, etc.)"

if [[ $SKIPPED_COUNT -gt 0 ]]; then
    echo "" >&2
    echo "⚠️  Kept $SKIPPED_COUNT item(s) whose backup failed: check that $BACKUP_DIR is writable, then run again" >&2
    exit 1
fi
