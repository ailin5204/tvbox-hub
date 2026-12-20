#!/usr/bin/env bash
set -u
tmux kill-session -t tvbox-gateway 2>/dev/null || true
tmux kill-session -t tvbox-cycle 2>/dev/null || true
echo "stopped tvbox-gateway and tvbox-cycle"
