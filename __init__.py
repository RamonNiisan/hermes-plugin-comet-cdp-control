from __future__ import annotations

import asyncio
import hashlib
import html
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HOME = Path.home()
HERMES_HOME = Path(os.environ.get("HERMES_HOME", HOME / ".hermes")).expanduser()
PY = Path(os.environ.get("COMET_PROXY_PYTHON", "")).expanduser() if os.environ.get("COMET_PROXY_PYTHON") else None
PROXY = HERMES_HOME / "scripts" / "comet_cdp_stdio_proxy.py"
PID = HERMES_HOME / "run" / "comet-cdp-stdio-proxy.pid"
CDP = os.environ.get("COMET_CDP_URL", "http://127.0.0.1:9222").rstrip("/")
STATE = Path(os.environ.get("COMET_BROWSER_LEARNING_DIR", HERMES_HOME / "browser-learning")).expanduser()
SITES = STATE / "sites"
RUNS = STATE / "runs"
INTERNAL = ("chrome://", "chrome-untrusted://", "devtools://", "chrome-extension://", "about:")
MARK = "🤖"


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, default=str)


def _ensure_state():
    SITES.mkdir(parents=True, exist_ok=True)
    RUNS.mkdir(parents=True, exist_ok=True)


def _get(path: str, timeout: float = 5.0):
    with urllib.request.urlopen(CDP + path, timeout=timeout) as r:
        raw = r.read().decode("utf-8", errors="replace")
        return json.loads(raw)


def _http_text(url: str, timeout: float = 12.0, headers: dict | None = None):
    req_headers = {
        "User-Agent": "Mozilla/5.0 (compatible; Hermes-Comet-Control/0.2; +local)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Encoding": "identity",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read(1_500_000)
        ctype = r.headers.get("Content-Type", "")
        charset = "utf-8"
        m = re.search(r"charset=([^;]+)", ctype, re.I)
        if m:
            charset = m.group(1).strip()
        return body.decode(charset, errors="replace"), dict(r.headers), r.geturl(), r.status


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _proxy_pid():
    try:
        pid = int(PID.read_text().strip())
        return pid if _pid_alive(pid) else None
    except Exception:
        return None


def _start_proxy():
    existing = _proxy_pid()
    if existing:
        return existing, False
    if not PROXY.exists():
        raise RuntimeError(f"Proxy script not found: {PROXY}")
    win_venv = HERMES_HOME / ".venv-win" / "Scripts" / "python.exe"
    python = str(PY if PY and PY.exists() else win_venv if win_venv.exists() else sys.executable)
    log_dir = HERMES_HOME / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    out = open(log_dir / "comet-cdp-stdio-proxy.plugin.out", "ab", buffering=0)
    p = subprocess.Popen([python, str(PROXY)], stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    time.sleep(1.0)
    return p.pid, True


def _domain(url: str) -> str:
    host = urllib.parse.urlparse(url).hostname or "unknown"
    return host.lower().removeprefix("www.")


def _site_file(domain: str) -> Path:
    safe = re.sub(r"[^a-z0-9_.-]+", "_", domain.lower())[:160] or "unknown"
    return SITES / f"{safe}.json"


def _load_site(domain: str) -> dict:
    _ensure_state()
    p = _site_file(domain)
    if not p.exists():
        return {"domain": domain, "visits": 0, "patterns": {}, "selectors": [], "workflows": [], "pitfalls": [], "last_pages": []}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"domain": domain, "visits": 0, "patterns": {}, "selectors": [], "workflows": [], "pitfalls": [], "last_pages": []}


def _save_site(domain: str, data: dict):
    _ensure_state()
    data["domain"] = domain
    data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    _site_file(domain).write_text(_json(data) + "\n", encoding="utf-8")


def _dedupe_list(items, key_fn=lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False), limit=80):
    seen, out = set(), []
    for item in items:
        k = key_fn(item)
        if k in seen:
            continue
        seen.add(k)
        out.append(item)
        if len(out) >= limit:
            break
    return out


def _record_visit(url: str, title: str = "", mode: str = "cdp", observations: dict | None = None):
    if not url:
        return None
    domain = _domain(url)
    data = _load_site(domain)
    data["visits"] = int(data.get("visits") or 0) + 1
    data["last_seen"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    pages = data.setdefault("last_pages", [])
    pages.insert(0, {"url": url, "title": title, "mode": mode, "ts": data["last_seen"]})
    data["last_pages"] = _dedupe_list(pages, key_fn=lambda x: x.get("url", ""), limit=30)
    if observations:
        patterns = data.setdefault("patterns", {})
        for k, v in observations.get("patterns", {}).items():
            if v:
                patterns[k] = v
        for field in ("selectors", "workflows", "pitfalls"):
            if observations.get(field):
                data[field] = _dedupe_list(list(observations[field]) + list(data.get(field, [])), limit=100)
    _save_site(domain, data)
    return data


async def _ws_call(ws_url: str, method: str, params: dict | None = None, timeout: float = 8.0):
    import websockets
    msg = {"id": 1, "method": method, "params": params or {}}
    async with websockets.connect(ws_url, max_size=16 * 1024 * 1024, open_timeout=min(timeout, 5), close_timeout=1) as ws:
        await ws.send(json.dumps(msg))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = await asyncio.wait_for(ws.recv(), timeout=max(0.1, deadline - time.time()))
            data = json.loads(raw)
            if data.get("id") == 1:
                if "error" in data:
                    raise RuntimeError(data["error"].get("message") or data["error"])
                return data.get("result", {})
        raise TimeoutError(f"CDP {method} timed out")


def _cdp_ws(ws_url: str, method: str, params: dict | None = None, timeout: float = 8.0):
    return asyncio.run(_ws_call(ws_url, method, params, timeout))


def _browser_ws(timeout: float = 5.0):
    return _get("/json/version", timeout=timeout)["webSocketDebuggerUrl"]


def _tabs(timeout: float = 5.0, include_internal: bool = True):
    tabs = _get("/json/list", timeout=timeout)
    out = []
    for t in tabs:
        if t.get("type") != "page":
            continue
        url = t.get("url") or ""
        if not include_internal and url.startswith(INTERNAL):
            continue
        out.append(t)
    return out


def _find_tab(query: str | None = None, target_id: str | None = None, url: str | None = None, include_internal=False):
    tabs = _tabs(include_internal=include_internal)
    if target_id:
        for t in tabs:
            if t.get("id") == target_id or t.get("targetId") == target_id:
                return t
    if url:
        for t in tabs:
            if url in (t.get("url") or ""):
                return t
    if query:
        q = query.lower()
        scored = []
        for t in tabs:
            hay = f"{t.get('title','')} {t.get('url','')}".lower()
            if q in hay:
                scored.append((0 if (t.get("url") or "").startswith(INTERNAL) else 1, len(hay), t))
        return sorted(scored, reverse=True)[0][2] if scored else None
    if target_id or url:
        return None
    return tabs[0] if tabs else None


SNAPSHOT_JS = r"""
(() => {
  const txt = (s) => (s || '').replace(/\s+/g, ' ').trim().slice(0, 240);
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none' && st.opacity !== '0';
  };
  const cssPath = (el) => {
    if (!el || !el.tagName) return '';
    if (el.id) return '#' + CSS.escape(el.id);
    const parts = [];
    for (let e = el; e && e.nodeType === 1 && parts.length < 4; e = e.parentElement) {
      let p = e.tagName.toLowerCase();
      const role = e.getAttribute('role');
      const label = e.getAttribute('aria-label') || e.getAttribute('placeholder') || e.getAttribute('name');
      if (role) p += `[role="${role.replaceAll('"','\\"')}"]`;
      else if (label) p += `[${e.getAttribute('aria-label')?'aria-label':e.getAttribute('placeholder')?'placeholder':'name'}="${label.replaceAll('"','\\"')}"]`;
      parts.unshift(p);
    }
    return parts.join(' > ');
  };
  const candidates = Array.from(document.querySelectorAll('a,button,input,textarea,select,[role],[contenteditable="true"],[onclick],[data-state],[aria-label]'))
    .filter(visible).slice(0, 120).map((e, i) => {
      const r = e.getBoundingClientRect();
      return {
        i,
        tag: e.tagName.toLowerCase(),
        role: e.getAttribute('role') || '',
        type: e.getAttribute('type') || '',
        text: txt(e.innerText || e.value || e.getAttribute('aria-label') || e.getAttribute('placeholder') || e.getAttribute('title')),
        aria: txt(e.getAttribute('aria-label')),
        placeholder: txt(e.getAttribute('placeholder')),
        href: e.href || '',
        selector: cssPath(e),
        rect: {x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)},
        state: e.getAttribute('data-state') || e.getAttribute('aria-expanded') || ''
      };
    });
  const frameworks = {
    react: !!document.querySelector('[data-reactroot], [data-reactid]') || !!window.__REACT_DEVTOOLS_GLOBAL_HOOK__,
    next: !!window.__NEXT_DATA__,
    radix: !!document.querySelector('[data-radix-popper-content-wrapper], [data-state]'),
    lexical: !!document.querySelector('[data-lexical-editor], .lexical-editor, [contenteditable="true"]')
  };
  return {
    url: location.href,
    title: document.title,
    readyState: document.readyState,
    viewport: {w: innerWidth, h: innerHeight, sx: scrollX, sy: scrollY, pw: document.documentElement.scrollWidth, ph: document.documentElement.scrollHeight, dpr: devicePixelRatio},
    headings: Array.from(document.querySelectorAll('h1,h2,h3')).filter(visible).slice(0, 30).map(h => ({tag:h.tagName.toLowerCase(), text:txt(h.innerText)})),
    interactive: candidates,
    forms: Array.from(document.forms).slice(0, 20).map(f => ({id:f.id||'', name:f.name||'', action:f.action||'', method:f.method||''})),
    frameworks
  };
})()
"""


def _eval_on_tab(tab: dict, expression: str, timeout: float = 8.0):
    ws = tab.get("webSocketDebuggerUrl")
    if not ws:
        raise RuntimeError("tab has no webSocketDebuggerUrl")
    res = _cdp_ws(ws, "Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True}, timeout=timeout)
    if res.get("exceptionDetails"):
        raise RuntimeError(res["exceptionDetails"].get("text") or "JavaScript exception")
    result = res.get("result", {})
    return result.get("value")


def _activate(tab: dict):
    _cdp_ws(_browser_ws(), "Target.activateTarget", {"targetId": tab.get("id")})


def _mark(tab: dict, mark: bool = True):
    prefix = MARK + " "
    expr = ""
    if mark:
        expr = f"if(!document.title.startsWith({json.dumps(prefix)})) document.title={json.dumps(prefix)}+document.title"
    else:
        expr = f"if(document.title.startsWith({json.dumps(prefix)})) document.title=document.title.slice({len(prefix)})"
    try:
        _eval_on_tab(tab, expr, timeout=3)
    except Exception:
        pass


def _cdp_tab(tab: dict, method: str, params: dict | None = None, timeout: float = 8.0):
    ws = tab.get("webSocketDebuggerUrl")
    if not ws:
        raise RuntimeError("tab has no webSocketDebuggerUrl")
    return _cdp_ws(ws, method, params or {}, timeout=timeout)


def _log_action(domain: str, action: dict):
    _ensure_state()
    data = _load_site(domain)
    actions = data.setdefault("actions", [])
    action = {**action, "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    actions.insert(0, action)
    data["actions"] = actions[:120]
    if not action.get("ok") and action.get("lesson"):
        data["pitfalls"] = _dedupe_list([{"note": action["lesson"], "source": "auto-action", "ts": action["ts"]}] + data.get("pitfalls", []), limit=100)
    if action.get("ok") and action.get("selector"):
        data["selectors"] = _dedupe_list([{"note": f"{action.get('kind','action')} succeeded with selector: {action['selector']}", "source": "auto-action", "ts": action["ts"]}] + data.get("selectors", []), limit=100)
    _save_site(domain, data)


def _normalize_match(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


FIND_ELEMENT_JS = r"""
(args => {
  const txt = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const norm = (s) => txt(s).toLowerCase();
  const q = norm(args.text || args.label || args.placeholder || args.aria || '');
  const mode = args.match || 'contains';
  const want = (s) => {
    s = norm(s);
    if (!q) return false;
    return mode === 'exact' ? s === q : s.includes(q);
  };
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none' && st.opacity !== '0';
  };
  const cssPath = (el) => {
    if (!el || !el.tagName) return '';
    if (el.id) return '#' + CSS.escape(el.id);
    const label = el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('name');
    if (label) return `${el.tagName.toLowerCase()}[${el.getAttribute('aria-label')?'aria-label':el.getAttribute('placeholder')?'placeholder':'name'}="${CSS.escape(label)}"]`;
    return el.tagName.toLowerCase();
  };
  const labelTarget = (label) => {
    const forId = label.getAttribute('for');
    if (forId) return document.getElementById(forId);
    return label.querySelector('input,textarea,select,[contenteditable="true"]');
  };
  let pool = [];
  if (args.kind === 'input') {
    pool = Array.from(document.querySelectorAll('input,textarea,select,[contenteditable="true"],[role="textbox"],label'));
  } else {
    pool = Array.from(document.querySelectorAll('a,button,[role="button"],[role="link"],[role="menuitem"],[role="tab"],input[type="button"],input[type="submit"],[onclick],[aria-label]'));
  }
  for (const raw of pool) {
    let el = raw;
    let fields = [raw.innerText, raw.value, raw.getAttribute('aria-label'), raw.getAttribute('placeholder'), raw.getAttribute('title'), raw.getAttribute('name')];
    if (raw.tagName && raw.tagName.toLowerCase() === 'label') {
      fields.push(raw.innerText);
      const target = labelTarget(raw);
      if (target) el = target;
    }
    if (!visible(el)) continue;
    if (fields.some(want)) {
      const r = el.getBoundingClientRect();
      return {found:true, selector:cssPath(el), text:txt(fields.filter(Boolean).join(' | ')).slice(0,240), tag:el.tagName.toLowerCase(), role:el.getAttribute('role')||'', rect:{x:r.x,y:r.y,w:r.width,h:r.height,cx:r.x+r.width/2,cy:r.y+r.height/2}, contenteditable:el.isContentEditable};
    }
  }
  return {found:false, query:q, kind:args.kind};
})
"""


def _find_element(tab: dict, kind: str, **kwargs):
    payload = {"kind": kind, **{k: v for k, v in kwargs.items() if v is not None}}
    expr = f"({FIND_ELEMENT_JS})({json.dumps(payload, ensure_ascii=False)})"
    return _eval_on_tab(tab, expr, timeout=float(kwargs.get("timeout") or 8))


def _input_text(tab: dict, text: str, clear_first: bool = True):
    # Focus is already on the target. Use DOM value+events for normal fields;
    # fall back to CDP insertText for contenteditable/editors.
    expr = f"""
(() => {{
  const e = document.activeElement;
  if (!e) return {{ok:false, reason:'no active element'}};
  const tag = (e.tagName || '').toLowerCase();
  if (e.isContentEditable || (e.getAttribute('role') === 'textbox' && tag !== 'input' && tag !== 'textarea')) {{
    if ({str(clear_first).lower()}) e.textContent = '';
    return {{ok:false, contenteditable:true, tag}};
  }}
  try {{ e.focus(); }} catch (err) {{}}
  try {{ e.value = {json.dumps(text)}; }} catch (err) {{ return {{ok:false, reason:String(err), tag}}; }}
  try {{ e.dispatchEvent(new InputEvent('input', {{bubbles:true, inputType:'insertText', data:{json.dumps(text)}}})); }} catch (err) {{ e.dispatchEvent(new Event('input', {{bubbles:true}})); }}
  e.dispatchEvent(new Event('change', {{bubbles:true}}));
  return {{ok:true, tag, value:e.value}};
}})()
"""
    changed = _eval_on_tab(tab, expr, timeout=5)
    if not changed or not changed.get("ok"):
        if clear_first:
            try:
                _eval_on_tab(tab, "const e=document.activeElement; if(e) e.textContent=''; true", timeout=2)
            except Exception:
                pass
        _cdp_tab(tab, "Input.insertText", {"text": text}, timeout=5)



TERMINAL_STATE_JS = r"""
(args => {
  const body = (document.body && document.body.innerText || '').replace(/\s+/g, ' ').trim();
  const title = document.title || '';
  const url = location.href;
  const q = (arr) => (arr || []).filter(Boolean).map(x => String(x).toLowerCase());
  const hay = (title + ' ' + url + ' ' + body).toLowerCase();
  const success = q(args.success_text).find(s => hay.includes(s));
  const failure = q(args.failure_text).find(s => hay.includes(s));
  const selectors = args.success_selectors || [];
  let selector = null;
  for (const sel of selectors) { try { if (document.querySelector(sel)) { selector = sel; break; } } catch(e){} }
  return {url, title, readyState: document.readyState, success: success || null, failure: failure || null, selector: selector || null, textSample: body.slice(0, Number(args.sample_chars || 1200))};
})
"""


EXTRACT_JS = r"""
(args => {
  const txt = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const data = {url: location.href, title: document.title};
  const selectors = args.selectors || {};
  for (const [key, sel] of Object.entries(selectors)) {
    try {
      const nodes = Array.from(document.querySelectorAll(sel)).slice(0, Number(args.limit || 20));
      data[key] = nodes.map(n => ({text: txt(n.innerText || n.textContent || n.value || ''), href: n.href || '', value: n.value || '', html: args.include_html ? n.outerHTML.slice(0, 1000) : undefined}));
    } catch(e) { data[key] = {error: String(e)}; }
  }
  if (args.include_headings) data.headings = Array.from(document.querySelectorAll('h1,h2,h3')).slice(0,40).map(h => ({tag:h.tagName.toLowerCase(), text:txt(h.innerText)}));
  if (args.include_links) data.links = Array.from(document.querySelectorAll('a[href]')).slice(0,80).map(a => ({text:txt(a.innerText), href:a.href}));
  if (args.text_sample) data.textSample = txt(document.body ? document.body.innerText : '').slice(0, Number(args.text_sample));
  return data;
})
"""

def comet_cdp_status(args=None, **kwargs):
    args = args or {}
    status = {"proxy_pid": _proxy_pid(), "cdp_url": CDP, "reachable": False, "browser": None, "error": None, "learning_dir": str(STATE)}
    try:
        version = _get("/json/version", timeout=float(args.get("timeout", 5)))
        status.update({"reachable": True, "browser": version.get("Browser"), "webSocketDebuggerUrl": version.get("webSocketDebuggerUrl")})
    except Exception as e:
        status["error"] = f"{type(e).__name__}: {e}"
    return _json(status)


def comet_cdp_prepare(args=None, **kwargs):
    args = args or {}
    deadline = time.time() + float(args.get("timeout", 10))
    last = None
    pid = _proxy_pid()
    started = False

    def success_payload(version, tabs):
        return _json({
            "ok": True,
            "proxy_pid": pid,
            "proxy_started": started,
            "cdp_url": CDP,
            "browser": version.get("Browser"),
            "targets_count": len(tabs),
            "targets_preview": [{"type": t.get("type"), "id": t.get("id"), "title": t.get("title"), "url": t.get("url")} for t in tabs[:12]],
            "learning_dir": str(STATE),
            "hermes_config_expected": {"browser.cloud_provider": "local", "browser.cdp_url": CDP},
        })

    # First try the configured endpoint directly. On Windows/Git-Bash Hermes, Comet and
    # the plugin live on the same host; starting the WSL stdio proxy on port 9222 would
    # bind over the intended CDP port and recurse into itself.
    while time.time() < deadline:
        try:
            version = _get("/json/version", timeout=3)
            tabs = _tabs(timeout=3, include_internal=True)
            return success_payload(version, tabs)
        except Exception as e:
            last = e
            break

    if sys.platform.startswith("win"):
        return _json({
            "ok": False,
            "proxy_pid": pid,
            "cdp_url": CDP,
            "error": f"{type(last).__name__}: {last}",
            "hint": "Running on Windows; start/restart Comet with --remote-debugging-port=9222 instead of launching the WSL proxy.",
        })

    pid, started = _start_proxy()
    deadline = time.time() + float(args.get("timeout", 10))
    while time.time() < deadline:
        try:
            version = _get("/json/version", timeout=3)
            tabs = _tabs(timeout=3, include_internal=True)
            return success_payload(version, tabs)
        except Exception as e:
            last = e
            time.sleep(0.5)
    return _json({"ok": False, "proxy_pid": pid, "cdp_url": CDP, "error": f"{type(last).__name__}: {last}"})


def comet_cdp_list_tabs(args=None, **kwargs):
    args = args or {}
    q = str(args.get("query") or "").lower().strip()
    try:
        tabs = _tabs(timeout=float(args.get("timeout", 5)), include_internal=bool(args.get("include_internal", True)))
        out = []
        for t in tabs:
            item = {"id": t.get("id"), "type": t.get("type"), "title": t.get("title"), "url": t.get("url"), "ws": bool(t.get("webSocketDebuggerUrl"))}
            hay = (str(item.get("title")) + " " + str(item.get("url"))).lower()
            if not q or q in hay:
                out.append(item)
        return _json({"ok": True, "count": len(out), "tabs": out[: int(args.get("limit", 30))]})
    except Exception as e:
        return _json({"ok": False, "error": f"{type(e).__name__}: {e}"})


def comet_browser_http_probe(args=None, **kwargs):
    """Headless/static fast path: fetch HTML without touching the logged-in browser."""
    args = args or {}
    url = args.get("url")
    if not url:
        return _json({"ok": False, "error": "url is required"})
    try:
        text, headers, final_url, status = _http_text(url, timeout=float(args.get("timeout", 12)))
        title = html.unescape((re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S) or [None, ""])[1])
        meta_desc = ""
        m = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)', text, re.I)
        if m:
            meta_desc = html.unescape(m.group(1))[:500]
        links = re.findall(r'<a\s+[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', text, re.I | re.S)[:80]
        clean_links = []
        for href, label in links:
            clean_links.append({"text": re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", label)).strip()[:120], "href": urllib.parse.urljoin(final_url, href)})
        observations = {"patterns": {"static_fetch_ok": True, "content_type": headers.get("Content-Type", "")}}
        learned = _record_visit(final_url, title=title.strip()[:200], mode="headless-http", observations=observations) if args.get("learn", True) else None
        return _json({"ok": True, "mode": "headless-http", "status": status, "url": final_url, "title": title.strip(), "description": meta_desc, "links": clean_links, "learned_site": learned})
    except Exception as e:
        return _json({"ok": False, "mode": "headless-http", "error": f"{type(e).__name__}: {e}", "recommendation": "Use CDP navigation for JS/authenticated pages."})


def comet_browser_select_tab(args=None, **kwargs):
    args = args or {}
    try:
        tab = _find_tab(query=args.get("query"), target_id=args.get("target_id"), url=args.get("url"), include_internal=bool(args.get("include_internal", False)))
        if not tab:
            return _json({"ok": False, "error": "no matching tab"})
        _activate(tab)
        if args.get("mark", True):
            _mark(tab, True)
        return _json({"ok": True, "tab": {"id": tab.get("id"), "title": tab.get("title"), "url": tab.get("url")}})
    except Exception as e:
        return _json({"ok": False, "error": f"{type(e).__name__}: {e}"})


def comet_browser_navigate(args=None, **kwargs):
    args = args or {}
    url = args.get("url")
    if not url:
        return _json({"ok": False, "error": "url is required"})
    try:
        if args.get("new_tab", True):
            res = _cdp_ws(_browser_ws(), "Target.createTarget", {"url": "about:blank"})
            tab = _find_tab(target_id=res.get("targetId"), include_internal=True)
        else:
            tab = _find_tab(query=args.get("query"), target_id=args.get("target_id"), include_internal=False)
        if not tab:
            return _json({"ok": False, "error": "could not find/create tab"})
        _activate(tab)
        _cdp_ws(tab["webSocketDebuggerUrl"], "Page.navigate", {"url": url}, timeout=float(args.get("timeout", 15)))
        time.sleep(float(args.get("settle", 1.2)))
        # Refresh target metadata after navigation.
        tab2 = _find_tab(target_id=tab.get("id"), include_internal=True) or tab
        if args.get("mark", True):
            _mark(tab2, True)
        info = {}
        try:
            info = _eval_on_tab(tab2, "({url:location.href,title:document.title,readyState:document.readyState})", timeout=5) or {}
        except Exception:
            info = {"url": url, "title": tab2.get("title", "")}
        learned = _record_visit(info.get("url") or url, title=info.get("title", ""), mode="cdp") if args.get("learn", True) else None
        return _json({"ok": True, "mode": "cdp", "tab_id": tab.get("id"), "page": info, "learned_site": learned})
    except Exception as e:
        return _json({"ok": False, "error": f"{type(e).__name__}: {e}"})


def comet_browser_snapshot(args=None, **kwargs):
    args = args or {}
    try:
        tab = _find_tab(query=args.get("query"), target_id=args.get("target_id"), url=args.get("url"), include_internal=False)
        if not tab:
            return _json({"ok": False, "error": "no matching real tab"})
        if args.get("activate", False):
            _activate(tab)
        snap = _eval_on_tab(tab, SNAPSHOT_JS, timeout=float(args.get("timeout", 8)))
        domain = _domain(snap.get("url", tab.get("url", "")))
        learned = _load_site(domain)
        observations = {"patterns": snap.get("frameworks", {})}
        _record_visit(snap.get("url", ""), title=snap.get("title", ""), mode="cdp-snapshot", observations=observations)
        return _json({"ok": True, "tab_id": tab.get("id"), "snapshot": snap, "site_learning": learned})
    except Exception as e:
        return _json({"ok": False, "error": f"{type(e).__name__}: {e}"})


def comet_browser_click(args=None, **kwargs):
    args = args or {}
    try:
        tab = _find_tab(query=args.get("query"), target_id=args.get("target_id"), url=args.get("url"), include_internal=False)
        if not tab:
            return _json({"ok": False, "error": "no matching real tab"})
        if args.get("activate", True):
            _activate(tab)
        found = _find_element(tab, "click", text=args.get("text"), aria=args.get("aria"), match=args.get("match", "contains"), timeout=args.get("timeout", 8))
        domain = _domain(tab.get("url", ""))
        if not found or not found.get("found"):
            lesson = f"Click target not found: text={args.get('text')!r} aria={args.get('aria')!r}; use snapshot before retrying."
            _log_action(domain, {"kind":"click", "ok":False, "target":args, "lesson":lesson})
            return _json({"ok": False, "error": "click target not found", "candidate": found, "site_learning": _load_site(domain)})
        rect = found["rect"]
        x, y = float(rect["cx"]), float(rect["cy"])
        _cdp_tab(tab, "Input.dispatchMouseEvent", {"type":"mousePressed", "x":x, "y":y, "button":"left", "clickCount": int(args.get("clicks", 1))}, timeout=5)
        _cdp_tab(tab, "Input.dispatchMouseEvent", {"type":"mouseReleased", "x":x, "y":y, "button":"left", "clickCount": int(args.get("clicks", 1))}, timeout=5)
        time.sleep(float(args.get("settle", 0.5)))
        info = _eval_on_tab(tab, "({url:location.href,title:document.title,readyState:document.readyState})", timeout=5)
        _log_action(_domain(info.get("url") or tab.get("url", "")), {"kind":"click", "ok":True, "target":args, "selector":found.get("selector"), "matched":found, "result":info})
        return _json({"ok": True, "matched": found, "page": info})
    except Exception as e:
        return _json({"ok": False, "error": f"{type(e).__name__}: {e}"})


def comet_browser_fill(args=None, **kwargs):
    args = args or {}
    value = args.get("value")
    if value is None:
        return _json({"ok": False, "error": "value is required"})
    try:
        tab = _find_tab(query=args.get("query"), target_id=args.get("target_id"), url=args.get("url"), include_internal=False)
        if not tab:
            return _json({"ok": False, "error": "no matching real tab"})
        if args.get("activate", True):
            _activate(tab)
        found = _find_element(tab, "input", text=args.get("label"), label=args.get("label"), placeholder=args.get("placeholder"), aria=args.get("aria"), match=args.get("match", "contains"), timeout=args.get("timeout", 8))
        domain = _domain(tab.get("url", ""))
        if not found or not found.get("found"):
            lesson = f"Input target not found: label={args.get('label')!r} placeholder={args.get('placeholder')!r} aria={args.get('aria')!r}; use snapshot and label/placeholder map."
            _log_action(domain, {"kind":"fill", "ok":False, "target":{k:args.get(k) for k in ('label','placeholder','aria')}, "lesson":lesson})
            return _json({"ok": False, "error": "input target not found", "candidate": found, "site_learning": _load_site(domain)})
        rect = found["rect"]
        x, y = float(rect["cx"]), float(rect["cy"])
        _cdp_tab(tab, "Input.dispatchMouseEvent", {"type":"mousePressed", "x":x, "y":y, "button":"left", "clickCount":1}, timeout=5)
        _cdp_tab(tab, "Input.dispatchMouseEvent", {"type":"mouseReleased", "x":x, "y":y, "button":"left", "clickCount":1}, timeout=5)
        time.sleep(0.2)
        _input_text(tab, str(value), clear_first=bool(args.get("clear_first", True)))
        time.sleep(float(args.get("settle", 0.3)))
        info = _eval_on_tab(tab, "({url:location.href,title:document.title,activeTag:document.activeElement&&document.activeElement.tagName,readyState:document.readyState})", timeout=5)
        _log_action(_domain(info.get("url") or tab.get("url", "")), {"kind":"fill", "ok":True, "target":{k:args.get(k) for k in ('label','placeholder','aria')}, "selector":found.get("selector"), "matched":found, "result":info})
        return _json({"ok": True, "matched": found, "page": info})
    except Exception as e:
        return _json({"ok": False, "error": f"{type(e).__name__}: {e}"})


def comet_browser_wait_state(args=None, **kwargs):
    args = args or {}
    timeout = float(args.get("timeout", 20))
    interval = float(args.get("interval", 0.5))
    try:
        tab = _find_tab(query=args.get("query"), target_id=args.get("target_id"), url=args.get("url"), include_internal=False)
        if not tab:
            return _json({"ok": False, "error": "no matching real tab"})
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            state = _eval_on_tab(tab, f"({TERMINAL_STATE_JS})({json.dumps(args, ensure_ascii=False)})", timeout=6)
            last = state
            if state.get("failure"):
                _log_action(_domain(state.get("url") or tab.get("url", "")), {"kind":"wait_state", "ok":False, "target":args, "lesson":f"Failure terminal cue observed: {state.get('failure')}", "state":state})
                return _json({"ok": False, "terminal": "failure", "state": state})
            if state.get("success") or state.get("selector"):
                _log_action(_domain(state.get("url") or tab.get("url", "")), {"kind":"wait_state", "ok":True, "target":args, "state":state})
                return _json({"ok": True, "terminal": "success", "state": state})
            time.sleep(interval)
        _log_action(_domain((last or {}).get("url") or tab.get("url", "")), {"kind":"wait_state", "ok":False, "target":args, "lesson":"Timed out waiting for terminal state; add better success/failure selectors/text.", "state":last})
        return _json({"ok": False, "terminal": "timeout", "state": last})
    except Exception as e:
        return _json({"ok": False, "error": f"{type(e).__name__}: {e}"})


def comet_browser_extract(args=None, **kwargs):
    args = args or {}
    try:
        tab = _find_tab(query=args.get("query"), target_id=args.get("target_id"), url=args.get("url"), include_internal=False)
        if not tab:
            return _json({"ok": False, "error": "no matching real tab"})
        data = _eval_on_tab(tab, f"({EXTRACT_JS})({json.dumps(args, ensure_ascii=False)})", timeout=float(args.get("timeout", 10)))
        _log_action(_domain(data.get("url") or tab.get("url", "")), {"kind":"extract", "ok":True, "target":{k:args.get(k) for k in ('selectors','include_headings','include_links')}, "result_keys":list(data.keys())})
        return _json({"ok": True, "data": data, "site_learning": _load_site(_domain(data.get("url") or tab.get("url", "")))})
    except Exception as e:
        return _json({"ok": False, "error": f"{type(e).__name__}: {e}"})


def comet_browser_learn_site(args=None, **kwargs):
    args = args or {}
    url = args.get("url")
    domain = args.get("domain") or (_domain(url) if url else None)
    if not domain:
        return _json({"ok": False, "error": "domain or url is required"})
    data = _load_site(domain)
    obs = {"selectors": [], "workflows": [], "pitfalls": [], "patterns": {}}
    for field in ("selectors", "workflows", "pitfalls"):
        value = args.get(field)
        if isinstance(value, str) and value.strip():
            obs[field].append({"note": value.strip(), "source": "agent", "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
        elif isinstance(value, list):
            obs[field].extend(value)
    if isinstance(args.get("patterns"), dict):
        obs["patterns"].update(args["patterns"])
    if args.get("note"):
        obs["workflows"].append({"note": args["note"], "source": "agent", "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    _record_visit(url or f"https://{domain}/", title=args.get("title", ""), mode=args.get("mode", "manual-learning"), observations=obs)
    return _json({"ok": True, "domain": domain, "site_file": str(_site_file(domain)), "site_learning": _load_site(domain)})


def comet_browser_site_memory(args=None, **kwargs):
    args = args or {}
    domain = args.get("domain") or (_domain(args.get("url", "")) if args.get("url") else None)
    if not domain:
        files = sorted(SITES.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[: int(args.get("limit", 20))]
        return _json({"ok": True, "sites": [p.stem for p in files], "learning_dir": str(SITES)})
    return _json({"ok": True, "domain": domain, "site_file": str(_site_file(domain)), "site_learning": _load_site(domain)})


def _schema(name, description, properties, required=None):
    s = {"name": name, "description": description, "parameters": {"type": "object", "properties": properties}}
    if required:
        s["parameters"]["required"] = required
    return s


SCHEMAS = [
    _schema("comet_cdp_prepare", "Start/verify the local WSL stdio bridge to Windows Comet CDP and return target preview. Use before browser automation that must control the user's logged-in Comet.", {"timeout": {"type": "number", "default": 10}}),
    _schema("comet_cdp_status", "Check whether the user's local Comet CDP endpoint is reachable from Hermes through the WSL bridge.", {"timeout": {"type": "number", "default": 5}}),
    _schema("comet_cdp_list_tabs", "List Comet tabs visible through CDP, optionally filtering by text in title or URL.", {"query": {"type": "string"}, "limit": {"type": "integer", "default": 30}, "timeout": {"type": "number", "default": 5}, "include_internal": {"type": "boolean", "default": True}}),
    _schema("comet_browser_http_probe", "Headless/static fast path: fetch and summarize a URL without touching the logged-in browser; records safe per-site learning when learn=true.", {"url": {"type": "string"}, "timeout": {"type": "number", "default": 12}, "learn": {"type": "boolean", "default": True}}, ["url"]),
    _schema("comet_browser_select_tab", "Select/activate a Comet tab by target_id, title/URL query, or URL substring; optionally marks it in the title to avoid wrong-tab actions.", {"target_id": {"type": "string"}, "query": {"type": "string"}, "url": {"type": "string"}, "mark": {"type": "boolean", "default": True}, "include_internal": {"type": "boolean", "default": False}}),
    _schema("comet_browser_navigate", "Navigate through CDP using Comet local profile. Defaults to a new tab so user work is not clobbered; records per-site learning.", {"url": {"type": "string"}, "new_tab": {"type": "boolean", "default": True}, "query": {"type": "string"}, "target_id": {"type": "string"}, "timeout": {"type": "number", "default": 15}, "settle": {"type": "number", "default": 1.2}, "mark": {"type": "boolean", "default": True}, "learn": {"type": "boolean", "default": True}}, ["url"]),
    _schema("comet_browser_snapshot", "Capture a semantic DOM/ARIA snapshot from a real Comet tab and return stored site-learning for that domain.", {"target_id": {"type": "string"}, "query": {"type": "string"}, "url": {"type": "string"}, "activate": {"type": "boolean", "default": False}, "timeout": {"type": "number", "default": 8}}),
    _schema("comet_browser_click", "Click a visible element in Comet by text or aria-label using semantic lookup plus compositor-level CDP mouse events; records success/failure learning by site.", {"target_id": {"type": "string"}, "query": {"type": "string"}, "url": {"type": "string"}, "text": {"type": "string"}, "aria": {"type": "string"}, "match": {"type": "string", "default": "contains"}, "clicks": {"type": "integer", "default": 1}, "settle": {"type": "number", "default": 0.5}, "activate": {"type": "boolean", "default": True}, "timeout": {"type": "number", "default": 8}}),
    _schema("comet_browser_fill", "Fill a visible input/editor in Comet by label, placeholder, or aria-label using focus + real CDP text input; records success/failure learning by site.", {"target_id": {"type": "string"}, "query": {"type": "string"}, "url": {"type": "string"}, "label": {"type": "string"}, "placeholder": {"type": "string"}, "aria": {"type": "string"}, "value": {"type": "string"}, "match": {"type": "string", "default": "contains"}, "clear_first": {"type": "boolean", "default": True}, "settle": {"type": "number", "default": 0.3}, "activate": {"type": "boolean", "default": True}, "timeout": {"type": "number", "default": 8}}, ["value"]),
    _schema("comet_browser_wait_state", "Wait for a material terminal state on a Comet tab using success/failure text and/or success selectors; records missing-state lessons on timeout.", {"target_id": {"type": "string"}, "query": {"type": "string"}, "url": {"type": "string"}, "success_text": {"type": "array", "items": {"type": "string"}}, "failure_text": {"type": "array", "items": {"type": "string"}}, "success_selectors": {"type": "array", "items": {"type": "string"}}, "timeout": {"type": "number", "default": 20}, "interval": {"type": "number", "default": 0.5}, "sample_chars": {"type": "integer", "default": 1200}}),
    _schema("comet_browser_extract", "Extract structured data from a Comet tab using CSS selectors plus optional headings, links, and text sample; includes site learning.", {"target_id": {"type": "string"}, "query": {"type": "string"}, "url": {"type": "string"}, "selectors": {"type": "object"}, "include_headings": {"type": "boolean", "default": True}, "include_links": {"type": "boolean", "default": False}, "include_html": {"type": "boolean", "default": False}, "text_sample": {"type": "integer", "default": 0}, "limit": {"type": "integer", "default": 20}, "timeout": {"type": "number", "default": 10}}),
    _schema("comet_browser_learn_site", "Persist a non-secret site-specific lesson: stable selectors, workflows, pitfalls, or framework/API patterns learned while navigating.", {"domain": {"type": "string"}, "url": {"type": "string"}, "title": {"type": "string"}, "note": {"type": "string"}, "selectors": {"type": "string", "description": "Safe durable selector lesson or JSON list string"}, "workflows": {"type": "string", "description": "Safe durable workflow lesson or JSON list string"}, "pitfalls": {"type": "string", "description": "Safe durable pitfall lesson or JSON list string"}, "patterns": {"type": "object"}, "mode": {"type": "string", "default": "manual-learning"}}),
    _schema("comet_browser_site_memory", "Read per-site browser learning, or list known learned sites when no domain/url is supplied.", {"domain": {"type": "string"}, "url": {"type": "string"}, "limit": {"type": "integer", "default": 20}}),
]


HANDLERS = {
    "comet_cdp_prepare": comet_cdp_prepare,
    "comet_cdp_status": comet_cdp_status,
    "comet_cdp_list_tabs": comet_cdp_list_tabs,
    "comet_browser_http_probe": comet_browser_http_probe,
    "comet_browser_select_tab": comet_browser_select_tab,
    "comet_browser_navigate": comet_browser_navigate,
    "comet_browser_snapshot": comet_browser_snapshot,
    "comet_browser_click": comet_browser_click,
    "comet_browser_fill": comet_browser_fill,
    "comet_browser_wait_state": comet_browser_wait_state,
    "comet_browser_extract": comet_browser_extract,
    "comet_browser_learn_site": comet_browser_learn_site,
    "comet_browser_site_memory": comet_browser_site_memory,
}


def register(ctx):
    for schema in SCHEMAS:
        name = schema["name"]
        ctx.register_tool(name=name, toolset="comet_cdp", schema=schema, handler=HANDLERS[name])
