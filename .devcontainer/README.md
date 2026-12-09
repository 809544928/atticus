# Dev Container Configuration

This directory contains the VS Code Dev Container configuration for Atticus.

## What's Included

- **Python 3.11** development environment
- **uv** package manager (fast Python package installer)
- **MongoDB 7.0** database service
- **VS Code extensions** for Python development (Ruff, Pylance, etc.)
- **Pre-configured settings** for linting and formatting

## Getting Started

1. **Prerequisites**
   - Install [Docker Desktop](https://www.docker.com/products/docker-desktop)
   - Install [VS Code](https://code.visualstudio.com/)
   - Install the [Dev Containers extension](https://marketplace.visualstudio.com/items?itemName=ms-vscode-remote.remote-containers)

2. **Open in Dev Container**
   - Open this project in VS Code
   - Click the green button in the bottom-left corner
   - Select "Reopen in Container"
   - Wait for the container to build (first time may take a few minutes)

3. **Start Developing**
   ```bash
   # The setup script runs automatically on first start
   # You can start the API server with:
   ENV=dev uvicorn atticus.main:app --reload --host 0.0.0.0
   ```

## Services

- **FastAPI Server**: Port 8000 (automatically forwarded)
- **MongoDB**: Port 27017 (automatically forwarded)

## Configuration

### Environment Variables

Copy `.env.example` to `.env` and configure your settings:

```bash
cp .env.example .env
```

Required variables:
- `OPENAI_API_KEY`: Your OpenAI API key for LLM access
- `mongodb_url`: MongoDB connection string (default: mongodb://localhost:27017)
- `mongodb_database`: Database name (default: atticus_dev)

### Private PyPI Repository

The container is pre-configured to access the private Nexus PyPI repository:
```
https://nexus.yangqianguan.com/repository/yqg-pypi-group/simple/
```

This is configured in `pip.conf` and allows installation of private packages like `yqg_config_python3`.

## Development Workflow

### Running the Application

```bash
# Development mode with auto-reload
ENV=dev uvicorn atticus.main:app --reload --host 0.0.0.0

# Or using uv
ENV=dev uv run uvicorn atticus.main:app --reload --host 0.0.0.0
```

### Testing

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=atticus --cov-report=html
```

### Linting and Formatting

```bash
# Check code with ruff
ruff check src/

# Auto-fix issues
ruff check --fix src/

# Format code
ruff format src/
```

## Database Access

MongoDB is running in a separate container and is accessible at `localhost:27017`.

You can connect to it using:
- MongoDB Compass: `mongodb://localhost:27017`
- mongosh: `mongosh mongodb://localhost:27017/atticus_dev`

## Troubleshooting

### Container Won't Build

1. Check Docker is running
2. Try rebuilding without cache:
   - Command Palette (Cmd/Ctrl+Shift+P)
   - "Dev Containers: Rebuild Container Without Cache"

### Dependencies Not Installing

1. Check network connection
2. Verify access to private PyPI repository
3. Manually run: `uv pip install --system -e ".[dev,all]"`

### MongoDB Connection Issues

1. Check MongoDB container is running: `docker ps`
2. Verify network mode in `docker-compose.yml`
3. Check logs: `docker logs <mongodb-container-id>`

## Customization

### Adding VS Code Extensions

Edit `devcontainer.json` and add extension IDs to the `extensions` array:

```json
"extensions": [
  "ms-python.python",
  "your.extension.id"
]
```

### Modifying Python Version

Edit the `features` section in `devcontainer.json`:

```json
"ghcr.io/devcontainers/features/python:1": {
  "version": "3.12"
}
```

## Files Overview

- `devcontainer.json`: Main Dev Container configuration
- `docker-compose.yml`: Multi-container setup (app + MongoDB)
- `Dockerfile`: Custom container image with Python and uv
- `setup.sh`: Post-creation setup script
- `README.md`: This file
