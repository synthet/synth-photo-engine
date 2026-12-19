# syntax=docker/dockerfile:1
# BuildKit cache mounts reuse downloaded .debs and pip wheels across builds (no --no-cache).
FROM nvidia/cuda:12.6.0-cudnn-runtime-ubuntu22.04

# Set non-interactive mode for apt-get
ENV DEBIAN_FRONTEND=noninteractive

# Set Python specific environment variables
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV DOCKER_CONTAINER=1

# Firebird Linux client library path (bundled in repo under FirebirdLinux/)
ENV LD_LIBRARY_PATH=/app/FirebirdLinux/Firebird-5.0.0.1306-0-linux-x64/opt/firebird/lib:$LD_LIBRARY_PATH

# Install system dependencies (incl. Python 3.11)
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    git \
    gnupg \
    libimage-exiftool-perl \
    libgl1 \
    libsm6 \
    libxext6 \
    libxrender-dev \
    libgomp1 \
    software-properties-common \
    && rm -rf /var/lib/apt/lists/*

# Install Python 3.11 from deadsnakes PPA (Ubuntu 22.04 default is 3.10)
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    add-apt-repository ppa:deadsnakes/ppa && \
    apt-get update && apt-get install -y --no-install-recommends \
    python3.11 \
    python3.11-venv \
    python3.11-distutils \
    && rm -rf /var/lib/apt/lists/*

# Install pip for Python 3.11 and make python/python3 point to it
RUN curl -sS https://bootstrap.pypa.io/get-pip.py | python3.11 && \
    ln -sf /usr/bin/python3.11 /usr/local/bin/python3 && \
    ln -sf /usr/bin/python3.11 /usr/local/bin/python

# Node.js + Gemini CLI (legacy) and Antigravity CLI for agent-assisted cull review
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    curl -fsSL https://deb.nodesource.com/setup_20.x | bash - && \
    apt-get install -y --no-install-recommends nodejs bsdutils && \
    rm -rf /var/lib/apt/lists/* && \
    npm install -g @google/gemini-cli && \
    curl -fsSL https://antigravity.google/cli/install.sh | bash

ENV PATH="/root/.local/bin:${PATH}"

# Set working directory
WORKDIR /app

# Copy requirements first to leverage Docker layer cache (only reruns pip when this file changes)
COPY requirements/requirements_wsl_gpu.txt /tmp/requirements.txt
# Pip uses BuildKit cache mount so wheels stay on the daemon between builds even if this step reruns
RUN --mount=type=cache,target=/root/.cache/pip \
    python3 -m pip install --retries 10 --timeout 120 --upgrade pip \
    && python3 -m pip install --retries 10 --timeout 120 -r /tmp/requirements.txt

# Legacy Firebird driver without its protobuf~=5.29 pin, which conflicts with the app's protobuf 6 (#890).
COPY requirements/requirements_firebird_legacy.txt /tmp/requirements_firebird_legacy.txt
RUN --mount=type=cache,target=/root/.cache/pip \
    python3 -m pip install --retries 10 --timeout 120 --no-deps -r /tmp/requirements_firebird_legacy.txt

# Pinned ExifTool. Ubuntu 22.04's libimage-exiftool-perl is 12.40, which drops Nikon Z8
# (AFInfo2 0400) AF geometry and FocusResult (#672). The symlink resolves to the bundled lib/.
ARG EXIFTOOL_VERSION=13.52
ARG EXIFTOOL_SHA256=38f77bd6d4e98c32995ff9815699daea909a1205888bceec55faa89d92a14463
RUN curl -fsSL -o /tmp/exiftool.tar.gz \
        "https://github.com/exiftool/exiftool/archive/refs/tags/${EXIFTOOL_VERSION}.tar.gz" \
    && echo "${EXIFTOOL_SHA256}  /tmp/exiftool.tar.gz" | sha256sum -c - \
    && mkdir -p /opt/exiftool \
    && tar -xzf /tmp/exiftool.tar.gz -C /opt/exiftool --strip-components=1 \
    && rm /tmp/exiftool.tar.gz \
    && ln -sf /opt/exiftool/exiftool /usr/local/bin/exiftool \
    && test "$(exiftool -ver)" = "${EXIFTOOL_VERSION}"

# Copy source code
COPY . .

# Ensure entrypoint scripts are executable
RUN chmod +x scripts/docker_entrypoint.sh scripts/docker_inference_e2e.sh scripts/wsl/gemini_agent.sh scripts/wsl/antigravity_agent.sh

# Expose WebUI port
EXPOSE 7860

# Use the entrypoint script
ENTRYPOINT ["/bin/bash", "scripts/docker_entrypoint.sh"]

# Default command
CMD []
