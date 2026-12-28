"""Forward a temporary host-loopback callback to Codex's own login server.

Codex binds to 127.0.0.1 inside the container, so Docker cannot publish its
port directly. The one-off login service publishes 1456/1458 as host ports
1455/1457; these relays forward the byte streams to Codex unchanged.
"""
import asyncio
import sys

DRAIN_TIMEOUT = 2


async def _copy(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()
    except (ConnectionError, OSError):
        pass


async def _relay(reader, writer, target_port):
    writers = [writer]
    try:
        target_reader, target_writer = await asyncio.open_connection("127.0.0.1", target_port)
        writers.append(target_writer)
        await asyncio.gather(_copy(reader, target_writer), _copy(target_reader, writer))
    except asyncio.CancelledError:
        for stream in writers:
            stream.transport.abort()
        raise
    except (ConnectionError, OSError):
        pass
    finally:
        for stream in writers:
            stream.close()
        try:
            await asyncio.gather(*(stream.wait_closed() for stream in writers), return_exceptions=True)
        except asyncio.CancelledError:
            # A peer that stops reading must not prevent the one-off container exiting.
            for stream in writers:
                stream.transport.abort()
            raise


async def start_relay(host, port, target_port, connections=None):
    connections = connections if connections is not None else set()

    def connected(reader, writer):
        task = asyncio.create_task(_relay(reader, writer, target_port))
        connections.add(task)

        def finished(done):
            connections.discard(done)
            if not done.cancelled():
                done.exception()

        task.add_done_callback(finished)

    return await asyncio.start_server(connected, host, port)


async def run_login():
    servers = []
    connections = set()
    process = None
    try:
        # Bind before starting Codex: a port error must not revoke an existing login.
        for port, target in ((1456, 1455), (1458, 1457)):
            servers.append(await start_relay("0.0.0.0", port, target, connections=connections))
        # The pinned Codex 0.156.1 uses browser login here even when headless.
        # Recheck this behavior when upgrading the CLI.
        process = await asyncio.create_subprocess_exec("codex", "login")
        return await process.wait()
    finally:
        for server in servers:
            server.close()
        if process is not None and process.returncode is None:
            try:
                process.terminate()
                await asyncio.wait_for(process.wait(), timeout=3)
            except ProcessLookupError:
                pass
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
        if connections:
            _, pending = await asyncio.wait(connections, timeout=DRAIN_TIMEOUT)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        for server in servers:
            await server.wait_closed()


def main():
    try:
        return asyncio.run(run_login())
    except OSError as exc:
        print(f"Cannot start Codex browser login: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
