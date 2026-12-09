FROM mcr.microsoft.com/devcontainers/python:1-3.11-bullseye

# Install uv - fast Python package installer and resolver
RUN curl -LsSf https://astral.sh/uv/install.sh | sh
ENV PATH="/root/.cargo/bin:$PATH"

# Install additional system dependencies if needed
RUN apt-get update && export DEBIAN_FRONTEND=noninteractive \
    && apt-get -y install --no-install-recommends \
        build-essential \
        curl \
        git \
        vim \
        ripgrep \
    && apt-get clean -y && rm -rf /var/lib/apt/lists/*

# Set working directory
WORKDIR /workspace

# Copy requirements first for better caching
COPY pyproject.toml ./

# Configure pip to use the extra index for private packages
RUN mkdir -p /root/.config/pip && \
    echo "[global]\nextra-index-url = https://nexus.yangqianguan.com/repository/yqg-pypi-group/simple/" > /root/.config/pip/pip.conf

# Pre-install dependencies (this layer will be cached)
# Note: Full installation will happen in postCreateCommand
RUN pip install --upgrade pip && \
    pip install uv

# Keep container running
CMD ["sleep", "infinity"]
