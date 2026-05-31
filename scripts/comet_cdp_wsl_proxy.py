import asyncio, argparse, datetime, os, pathlib, sys

async def pipe(reader, writer):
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
            await writer.wait_closed()
        except Exception:
            pass

async def handle(client_reader, client_writer, target_host, target_port):
    try:
        upstream_reader, upstream_writer = await asyncio.open_connection(target_host, target_port)
    except Exception as e:
        client_writer.close(); await client_writer.wait_closed(); return
    await asyncio.gather(
        pipe(client_reader, upstream_writer),
        pipe(upstream_reader, client_writer),
        return_exceptions=True,
    )

async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--listen-address', default='127.0.0.1')
    ap.add_argument('--listen-port', type=int, default=9223)
    ap.add_argument('--target-address', default='127.0.0.1')
    ap.add_argument('--target-port', type=int, default=9222)
    args = ap.parse_args()
    log = pathlib.Path(os.environ.get('HERMES_HOME', pathlib.Path.home()/'.hermes'))/'logs'/'comet-cdp-wsl-proxy-py.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    server = await asyncio.start_server(
        lambda r,w: handle(r,w,args.target_address,args.target_port),
        args.listen_address,
        args.listen_port,
    )
    with log.open('a', encoding='utf-8') as f:
        f.write(f"{datetime.datetime.now().isoformat()} listening {args.listen_address}:{args.listen_port} -> {args.target_address}:{args.target_port}\n")
    async with server:
        await server.serve_forever()

if __name__ == '__main__':
    asyncio.run(main())
