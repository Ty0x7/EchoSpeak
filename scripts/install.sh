#!/bin/bash
#
# EchoSpeak Installation Script
#
# Usage:
#   curl -sSL https://raw.githubusercontent.com/Ty0x7/EchoSpeak/main/scripts/install.sh | bash
#
# This script:
# 1. Checks prerequisites (Python 3.11+, Node.js 18+)
# 2. Creates virtual environment
# 3. Installs dependencies
# 4. Creates a start script (setup happens in the app on first run)
#
# An existing install is never deleted: it is moved aside, and moved back if a step fails.

set -e

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

# Print functions
print_header() {
    echo -e "${CYAN}"
    echo "╭─────────────────────────────────────────────────────────────╮"
    echo "│                    EchoSpeak Installer                      │"
    echo "╰─────────────────────────────────────────────────────────────╯"
    echo -e "${NC}"
}

print_step() {
    echo -e "\n${BLUE}▶ $1${NC}\n"
}

print_success() {
    echo -e "${GREEN}  ✓ $1${NC}"
}

print_error() {
    echo -e "${RED}  ✗ $1${NC}"
}

print_warning() {
    echo -e "${YELLOW}  ⚠ $1${NC}"
}

# Check if command exists
command_exists() {
    command -v "$1" >/dev/null 2>&1
}

# Get Python version
get_python_version() {
    python3 -c 'import sys; print(".".join(map(str, sys.version_info[:2])))' 2>/dev/null || echo "0"
}

# Compare versions (returns 0 if $1 >= $2)
version_ge() {
    [ "$(printf '%s\n' "$2" "$1" | sort -V | head -n1)" = "$2" ]
}

# Compare versions (returns 0 if $1 <= $2)
version_le() {
    [ "$(printf '%s\n' "$1" "$2" | sort -V | head -n1)" = "$1" ]
}

# What a failed or interrupted run has to undo (see undo_unfinished)
STAGING=""      # where the new copy is downloaded, next to the install folder
BACKUP=""       # where the previous install was moved
NEW_IN_PLACE="" # set while the folder at INSTALL_DIR is this run's unfinished copy
FINISHED=""

undo_unfinished() {
    set +e                       # one failed clean-up step must not stop the next
    trap '' HUP INT TERM
    [ -z "$STAGING" ] || rm -rf "$STAGING"
    [ -z "$FINISHED" ] || return
    [ -z "$NEW_IN_PLACE" ] || rm -rf "$INSTALL_DIR"
    if [ -n "$BACKUP" ] && [ -e "$BACKUP" ]; then
        if [ ! -e "$INSTALL_DIR" ] && mv "$BACKUP" "$INSTALL_DIR"; then
            print_warning "Your previous install is back in place: $INSTALL_DIR"
        else
            print_error "Your previous install is safe, but could not be moved back. It is in: $BACKUP"
        fi
    fi
}

# Main installation
main() {
    trap undo_unfinished EXIT
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM

    print_header

    # Check Python
    print_step "Checking Python..."
    
    if ! command_exists python3; then
        print_error "Python 3 is not installed."
        echo "  Please install Python 3.11 or higher: https://www.python.org/downloads/"
        exit 1
    fi
    
    PYTHON_VERSION=$(get_python_version)
    if ! version_ge "$PYTHON_VERSION" "3.11"; then
        print_error "Python version $PYTHON_VERSION is too old."
        echo "  Please upgrade to Python 3.11 or higher."
        exit 1
    fi

    if ! version_le "$PYTHON_VERSION" "3.12"; then
        print_error "Python version $PYTHON_VERSION is too new."
        echo "  EchoSpeak backend dependencies currently require Python 3.11 or 3.12."
        exit 1
    fi
    
    print_success "Python $PYTHON_VERSION found"

    # Check Node.js (optional but recommended)
    print_step "Checking Node.js..."
    
    if command_exists node; then
        NODE_VERSION=$(node -v | cut -d'v' -f2 | cut -d'.' -f1)
        if [ "$NODE_VERSION" -ge 18 ]; then
            print_success "Node.js $(node -v) found"
        else
            print_warning "Node.js version is old. Web UI may not work correctly."
        fi
    else
        print_warning "Node.js not found. Web UI will not be available."
        echo "  Install Node.js 18+ for the web UI: https://nodejs.org/"
    fi

    # Determine install directory
    INSTALL_DIR="${INSTALL_DIR:-$HOME/.echospeak}"
    INSTALL_DIR="${INSTALL_DIR%/}"
    case "$INSTALL_DIR" in
        /*) ;;
        *) INSTALL_DIR="$PWD/$INSTALL_DIR" ;;
    esac

    REPLACE=""
    if [ -e "$INSTALL_DIR" ] || [ -L "$INSTALL_DIR" ]; then
        print_warning "Installation directory already exists: $INSTALL_DIR"
        echo "  It will be moved aside, not deleted. Close EchoSpeak first if it is running."
        read -p "  Install a new copy in its place? [y/N] " -n 1 -r || true
        echo
        if [[ ! $REPLY =~ ^[Yy]$ ]]; then
            echo "  Installation cancelled."
            exit 0
        fi
        REPLACE=1
    fi

    # Clone or download repository
    print_step "Downloading EchoSpeak..."
    
    if command_exists git; then
        REPO_URL="${REPO_URL:-https://github.com/Ty0x7/EchoSpeak.git}"
        mkdir -p "$(dirname "$INSTALL_DIR")"
        STAGING=$(mktemp -d "$INSTALL_DIR.new.XXXXXX")
        git clone --quiet "$REPO_URL" "$STAGING/EchoSpeak" || {
            print_error "Failed to clone repository: $REPO_URL"
            [ -z "$REPLACE" ] || echo "  Your existing install was not changed."
            exit 1
        }
        print_success "Cloned from $REPO_URL"
    else
        print_error "Git is required for installation."
        echo "  Install git: https://git-scm.com/downloads"
        exit 1
    fi

    # The new copy is here: only now move the existing install aside. The Python environment is made after
    # this because it only works in the folder it was created in.
    if [ -n "$REPLACE" ]; then
        BACKUP="$INSTALL_DIR.old-$(date +%Y%m%d-%H%M%S)"
        while [ -e "$BACKUP" ]; do BACKUP="$BACKUP-1"; done
        mv "$INSTALL_DIR" "$BACKUP"
        print_success "Moved the existing install to $BACKUP"
    fi
    NEW_IN_PLACE=1
    mv "$STAGING/EchoSpeak" "$INSTALL_DIR"

    # Create virtual environment
    print_step "Setting up Python environment..."
    
    cd "$INSTALL_DIR/apps/backend"
    python3 -m venv .venv
    print_success "Created virtual environment"
    
    # Activate virtual environment
    if [ -f ".venv/bin/activate" ]; then
        source .venv/bin/activate
    elif [ -f ".venv/Scripts/activate" ]; then
        source .venv/Scripts/activate
    else
        print_error "Failed to activate virtual environment"
        exit 1
    fi
    
    # Install dependencies
    print_step "Installing Python dependencies..."
    
    pip install --upgrade pip >/dev/null 2>&1
    pip install -r requirements.txt >/dev/null 2>&1 || {
        print_error "Failed to install dependencies"
        exit 1
    }
    print_success "Installed Python dependencies"

    # Install web UI dependencies
    if [ -d "$INSTALL_DIR/apps/web" ] && command_exists npm; then
        print_step "Installing web UI dependencies..."
        cd "$INSTALL_DIR/apps/web"
        npm install --silent 2>/dev/null || {
            print_warning "Failed to install web UI dependencies"
        }
        print_success "Installed web UI dependencies"
    fi

    # Create convenience scripts
    print_step "Creating launch scripts..."
    
    cd "$INSTALL_DIR"
    
    # start command
    cat > start << 'EOF'
#!/bin/bash
cd "$(dirname "$0")/apps/backend"
source .venv/bin/activate 2>/dev/null || source .venv/Scripts/activate 2>/dev/null
python app.py --mode api &
if [ -d "../web" ]; then
    cd ../web
    npm run dev &
fi
wait
EOF
    chmod +x start
    
    print_success "Created launch scripts"

    # Done
    FINISHED=1
    echo ""
    echo -e "${GREEN}╭─────────────────────────────────────────────────────────────╮${NC}"
    echo -e "${GREEN}│${NC}                                                             ${GREEN}│${NC}"
    echo -e "${GREEN}│${NC}   ✓ Installation complete!                                  ${GREEN}│${NC}"
    echo -e "${GREEN}│${NC}                                                             ${GREEN}│${NC}"
    echo -e "${GREEN}│${NC}   Location: $INSTALL_DIR"
    echo -e "${GREEN}│${NC}                                                             ${GREEN}│${NC}"
    echo -e "${GREEN}│${NC}   Next steps:                                                ${GREEN}│${NC}"
    echo -e "${GREEN}│${NC}                                                             ${GREEN}│${NC}"
    echo -e "${GREEN}│${NC}   Start it:                                                  ${GREEN}│${NC}"
    echo -e "${GREEN}│${NC}      $INSTALL_DIR/start                      ${GREEN}│${NC}"
    echo -e "${GREEN}│${NC}   then open http://localhost:5174/app and follow the setup. ${GREEN}│${NC}"
    echo -e "${GREEN}│${NC}                                                             ${GREEN}│${NC}"
    echo -e "${GREEN}╰─────────────────────────────────────────────────────────────╯${NC}"
    echo ""
    if [ -n "$BACKUP" ]; then
        print_warning "Your previous install was kept, with its chats and settings: $BACKUP"
        echo "  The new copy starts empty. The old chats are in apps/backend/data and the old settings file is"
        echo "  apps/backend/.env inside that folder. Delete it only when you no longer need them."
        echo ""
    fi
}

# Run main
main "$@"
