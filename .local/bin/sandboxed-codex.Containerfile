FROM docker.io/library/node:22-bookworm-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bubblewrap ca-certificates curl git openssh-client python3 python3-pil python3-xlib ripgrep tini xauth xclip xvfb \
    && rm -rf /var/lib/apt/lists/* \
    && npm install --global --ignore-scripts --no-audit --no-fund @openai/codex@latest \
    && codex --version \
    && npm cache clean --force

ENV HOME=/home/node CODEX_HOME=/home/node/.codex
USER node
ENTRYPOINT ["/usr/bin/tini", "-g", "--", "/usr/local/bin/codex"]
