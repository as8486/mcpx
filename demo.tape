# VHS Tape Script for mcpx Demo
# To record:
#   1. Install VHS: https://github.com/charmbracelet/vhs
#      (Windows: `winget install charmbracelet.vhs` or `scoop install vhs`)
#   2. Run: `vhs demo.tape`

Output assets/demo.gif

Set Shell "bash"
Set FontSize 15
Set Width 1200
Set Height 760
Set Padding 20
Set Theme "Catppuccin Mocha"
Set Framerate 30
Set PlaybackSpeed 1.0
Set TypingSpeed 40ms
Set WindowBar Colorful
Set Margin 20

# Initialization
Hide
Type "source .venv/Scripts/activate 2>/dev/null || . .venv/bin/activate 2>/dev/null || true"
Enter
Type "export PS1='$ '"
Enter
Type "clear"
Enter
Sleep 500ms
Show

# 1. Instant fuzzy search across curated registry
Sleep 1s
Type "mcpx search database"
Sleep 400ms
Enter
Sleep 3s

# 2. Install and persist to project workspace mcpx.json
Type "mcpx install postgres --save"
Sleep 400ms
Enter
Sleep 2.5s

# 3. Live Tool Inspector & JSON-RPC handshake
Type "mcpx ping postgres"
Sleep 400ms
Enter
Sleep 3.5s

# 4. Universal AI IDE export with dry-run preview
Type "mcpx export cursor --dry-run"
Sleep 400ms
Enter
Sleep 3s

# 5. Live TUI Dashboard snapshot
Type "mcpx ui --once"
Sleep 400ms
Enter
Sleep 4s
