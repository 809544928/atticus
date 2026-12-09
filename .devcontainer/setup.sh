#!/bin/bash
set -e

echo "🚀 Setting up Atticus development environment..."

# Install uv if not already installed
if ! command -v uv &> /dev/null; then
    echo "📦 Installing uv..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.cargo/bin:$PATH"
fi

# Configure pip/uv for private PyPI
echo "🔧 Configuring private PyPI repository..."
mkdir -p ~/.config/pip
cat > ~/.config/pip/pip.conf << EOF
[global]
extra-index-url = https://nexus.yangqianguan.com/repository/yqg-pypi-group/simple/
EOF

# Install project dependencies
echo "📚 Installing project dependencies..."
cd /workspace
uv pip install --system -e ".[dev,all]"

# Verify installation
echo "✅ Verifying installation..."
python --version
uv --version

echo "🎉 Setup complete! You can now start developing."
echo ""
echo "Quick start commands:"
echo "  - Run API server: ENV=dev uvicorn atticus.main:app --reload --host 0.0.0.0"
echo "  - Run tests: pytest"
echo "  - Lint code: ruff check src/"
