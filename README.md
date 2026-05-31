# Hermes Plugin: Comet CDP Control

A Hermes Agent plugin for controlling a local Comet or Chromium-compatible browser through the Chrome DevTools Protocol.

## Overview

This repository contains a Hermes Agent plugin designed for local-first agent workflows. It focuses on practical automation: explicit tool boundaries, inspectable state, deterministic behavior where possible, and small pieces that can be understood independently.

## Features

- Connects Hermes to a local CDP endpoint for browser inspection and control.
- Provides high-level browser actions: navigation, semantic snapshots, clicks, fills, waits, and extraction.
- Includes HTTP probing for pages that do not require interactive browser control.
- Maintains local per-site learning for stable selectors, workflows, pitfalls, and terminal-state cues.
- Includes helper scripts for Comet/Chromium launch and local CDP proxying.

## Tools

- `comet_cdp_prepare`
- `comet_cdp_status`
- `comet_cdp_list_tabs`
- `comet_browser_http_probe`
- `comet_browser_select_tab`
- `comet_browser_navigate`
- `comet_browser_snapshot`
- `comet_browser_click`
- `comet_browser_fill`
- `comet_browser_wait_state`
- `comet_browser_extract`
- `comet_browser_learn_site`
- `comet_browser_site_memory`

## Architecture

- `__init__.py` implements CDP communication, browser tools, site-learning state, and Hermes registration.
- `scripts/launch-comet-cdp.ps1` and `.sh` are launch helpers for Windows/WSL workflows.
- `scripts/comet_cdp_stdio_proxy.py` and `comet_cdp_wsl_proxy.py` provide local bridging patterns.
- `scripts/check-comet-cdp.sh` validates endpoint availability.

## Configuration

Set `COMET_CDP_URL` to the browser endpoint, for example `http://127.0.0.1:9222`. Optional variables include `COMET_PROXY_PYTHON`, `COMET_BROWSER_LEARNING_DIR`, `COMET_EXE`, `COMET_USER_DATA_DIR`, and `COMET_CDP_PORT`.

## Installation

Clone the repository into your Hermes plugins directory or symlink it during development:

```bash
git clone https://github.com/RamonNiisan/hermes-plugin-comet-cdp-control.git
ln -s "$(pwd)/hermes-plugin-comet-cdp-control" "$HERMES_HOME/plugins/comet-cdp-control"
```

Restart Hermes after installing or changing plugins so the tool registry is rebuilt.

## Development

Run the basic validation checks before opening a pull request:

```bash
python -m compileall .
python scripts/security_scan.py .
```

## License

MIT. See [LICENSE](LICENSE).
