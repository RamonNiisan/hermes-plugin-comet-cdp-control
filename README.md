# Comet CDP Control

        A Hermes Agent plugin for controlling a local Chromium-compatible browser through Chrome DevTools Protocol with high-level browser automation tools.

        ## What it is

        This is a public, sanitized Hermes Agent plugin extracted from real local-agent workflows. It is intended as a portfolio-quality example of agent tooling: local-first state, explicit tool schemas, safe defaults, and no committed secrets or personal runtime data.

        ## Installation

        Copy this directory into your Hermes plugins directory and restart Hermes:

        ```bash
        cp -R . "$HERMES_HOME/plugins/comet-cdp-control"
        ```

        Or symlink it during development:

        ```bash
        ln -s "$(pwd)" "$HERMES_HOME/plugins/comet-cdp-control"
        ```

## Configuration

Set `COMET_CDP_URL` to a local Chrome DevTools Protocol endpoint, for example `http://127.0.0.1:9222`. The helper scripts are examples for launching/bridging a local Comet browser with remote debugging enabled.

        
## Runtime privacy

The optional site-learning feature stores per-site selectors, workflows, pitfalls, and recent page metadata locally under `COMET_BROWSER_LEARNING_DIR` or `$HERMES_HOME/browser-learning`. Do not commit that runtime directory.

## Safety notes

        - No API keys, tokens, cookies, logs, browser profiles, or local memory databases are committed.
        - Local paths are resolved from environment variables or the user's home directory.
        - Generated state belongs in ignored runtime directories.

        ## Development checks

        ```bash
        python -m compileall .
        python scripts/security_scan.py .
        ```

        ## License

        MIT
