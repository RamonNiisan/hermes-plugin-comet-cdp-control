#!/usr/bin/env python3
import asyncio, os, pathlib, signal, sys, datetime

LISTEN_HOST = os.environ.get('COMET_CDP_PROXY_HOST', '127.0.0.1')
LISTEN_PORT = int(os.environ.get('COMET_CDP_PROXY_PORT', '9222'))
WIN_BRIDGE = os.environ.get('COMET_CDP_WIN_BRIDGE') or str(pathlib.Path(os.environ.get('HERMES_HOME', pathlib.Path.home()/'.hermes'))/'scripts'/'win_tcp_stdio_bridge.py')
TARGET_HOST = os.environ.get('COMET_CDP_TARGET_HOST', '127.0.0.1')
TARGET_PORT = os.environ.get('COMET_CDP_TARGET_PORT', '9222')
LOG = pathlib.Path.home()/'.hermes/logs/comet-cdp-stdio-proxy.log'
PID = pathlib.Path.home()/'.hermes/run/comet-cdp-stdio-proxy.pid'

async def pipe_reader_to_writer(reader, writer):
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass

async def handle(client_reader, client_writer):
    proc = await asyncio.create_subprocess_exec(
        'py.exe', '-3', WIN_BRIDGE, TARGET_HOST, str(TARGET_PORT),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await asyncio.gather(
        pipe_reader_to_writer(client_reader, proc.stdin),
        pipe_reader_to_writer(proc.stdout, client_writer),
        return_exceptions=True,
    )
    try:
        proc.kill()
    except Exception:
        pass

async def main():
    LOG.parent.mkdir(parents=True, exist_ok=True)
    PID.parent.mkdir(parents=True, exist_ok=True)
    PID.write_text(str(os.getpid()))
    server = await asyncio.start_server(handle, LISTEN_HOST, LISTEN_PORT)
    with LOG.open('a', encoding='utf-8') as f:
        f.write(f"{datetime.datetime.now().isoformat()} listening {LISTEN_HOST}:{LISTEN_PORT} -> Windows {TARGET_HOST}:{TARGET_PORT} via {WIN_BRIDGE}\n")
    async with server:
        await server.serve_forever()

if __name__ == '__main__':
    asyncio.run(main())
