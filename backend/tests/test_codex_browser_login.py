"""Browser-login forwarding uses local test servers, never real Codex credentials."""
import asyncio
import socket

import pytest

from backend.cli_runner import browser_login


@pytest.mark.asyncio
async def test_relay_forwards_callback_and_response():
    received = []

    async def callback(reader, writer):
        received.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    target = await asyncio.start_server(callback, "127.0.0.1", 0)
    target_port = target.sockets[0].getsockname()[1]
    relay = await browser_login.start_relay("127.0.0.1", 0, target_port)
    relay_port = relay.sockets[0].getsockname()[1]
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", relay_port)
        writer.write(b"GET /auth/callback?code=synthetic HTTP/1.1\r\nHost: localhost\r\n\r\n")
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), timeout=2)
        writer.close()
        await writer.wait_closed()
        assert response.endswith(b"\r\n\r\nOK")
        assert received == [b"GET /auth/callback?code=synthetic HTTP/1.1\r\nHost: localhost\r\n\r\n"]
    finally:
        relay.close()
        target.close()
        await relay.wait_closed()
        await target.wait_closed()


@pytest.mark.asyncio
async def test_relay_closes_connection_when_callback_server_is_unavailable():
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        unavailable_port = unused.getsockname()[1]
        relay = await browser_login.start_relay("127.0.0.1", 0, unavailable_port)
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", relay.sockets[0].getsockname()[1])
            assert await asyncio.wait_for(reader.read(), timeout=2) == b""
            writer.close()
            await writer.wait_closed()
        finally:
            relay.close()
            await relay.wait_closed()


@pytest.mark.asyncio
async def test_cancelling_a_stalled_close_aborts_both_sockets(monkeypatch):
    class Writer:
        def __init__(self):
            self.transport = self
            self.closing = asyncio.Event()
            self.closed = asyncio.Event()
            self.aborted = False

        def close(self):
            self.closing.set()

        def abort(self):
            self.aborted = True
            self.closed.set()

        async def wait_closed(self):
            await self.closed.wait()

    client_writer = Writer()
    target_writer = Writer()

    async def fake_connect(*args):
        return object(), target_writer

    async def fake_copy(*args):
        pass

    monkeypatch.setattr(asyncio, "open_connection", fake_connect)
    monkeypatch.setattr(browser_login, "_copy", fake_copy)
    task = asyncio.create_task(browser_login._relay(object(), client_writer, 1455))
    await client_writer.closing.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert client_writer.aborted and target_writer.aborted


@pytest.mark.asyncio
async def test_relay_failure_does_not_start_login(monkeypatch):
    started = False

    async def fake_start(*args, **kwargs):
        raise OSError("port is busy")

    async def fake_process(*args, **kwargs):
        nonlocal started
        started = True

    monkeypatch.setattr(browser_login, "start_relay", fake_start)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_process)
    with pytest.raises(OSError, match="port is busy"):
        await browser_login.run_login()
    assert not started


@pytest.mark.asyncio
async def test_second_relay_failure_closes_the_first_without_starting_codex(monkeypatch):
    class Server:
        closed = False

        def close(self):
            self.closed = True

        async def wait_closed(self):
            pass

    server = Server()
    calls = 0
    started = False

    async def fake_start(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("fallback port is busy")
        return server

    async def fake_process(*args, **kwargs):
        nonlocal started
        started = True

    monkeypatch.setattr(browser_login, "start_relay", fake_start)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_process)
    with pytest.raises(OSError, match="fallback port is busy"):
        await browser_login.run_login()
    assert server.closed
    assert not started


@pytest.mark.asyncio
async def test_login_closes_both_relays_after_codex_exits(monkeypatch):
    ports = []
    servers = []

    class Server:
        closed = False

        def close(self):
            self.closed = True

        async def wait_closed(self):
            pass

    async def fake_start(host, port, target, **kwargs):
        ports.append((host, port, target))
        server = Server()
        servers.append(server)
        return server

    class Process:
        returncode = 7

        async def wait(self):
            return self.returncode

    async def fake_process(*args):
        assert args == ("codex", "login")
        return Process()

    monkeypatch.setattr(browser_login, "start_relay", fake_start)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_process)
    assert await browser_login.run_login() == 7
    assert ports == [("0.0.0.0", 1456, 1455), ("0.0.0.0", 1458, 1457)]
    assert all(server.closed for server in servers)


@pytest.mark.asyncio
async def test_cancelling_login_terminates_codex_and_closes_relays(monkeypatch):
    started = asyncio.Event()
    terminated = asyncio.Event()
    servers = []

    class Server:
        closed = False

        def close(self):
            self.closed = True

        async def wait_closed(self):
            pass

    class Process:
        returncode = None

        async def wait(self):
            await terminated.wait()
            return self.returncode

        def terminate(self):
            self.returncode = -15
            terminated.set()

    async def fake_start(*args, **kwargs):
        server = Server()
        servers.append(server)
        return server

    async def fake_process(*args):
        started.set()
        return Process()

    monkeypatch.setattr(browser_login, "start_relay", fake_start)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_process)
    task = asyncio.create_task(browser_login.run_login())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert terminated.is_set()
    assert all(server.closed for server in servers)


@pytest.mark.asyncio
async def test_login_drains_an_active_callback_after_codex_exits(monkeypatch):
    relay_started = asyncio.Event()
    allow_finish = asyncio.Event()
    ports_ready = asyncio.Event()
    relay_ports = []
    real_start = browser_login.start_relay

    async def delayed_relay(reader, writer, target):
        relay_started.set()
        await allow_finish.wait()
        writer.write(b"callback response")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def ephemeral_start(host, port, target, **kwargs):
        server = await real_start("127.0.0.1", 0, target, **kwargs)
        relay_ports.append(server.sockets[0].getsockname()[1])
        if len(relay_ports) == 2:
            ports_ready.set()
        return server

    class Process:
        returncode = 0

        async def wait(self):
            await relay_started.wait()
            return 0

    async def fake_process(*args):
        return Process()

    monkeypatch.setattr(browser_login, "_relay", delayed_relay)
    monkeypatch.setattr(browser_login, "start_relay", ephemeral_start)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_process)
    task = asyncio.create_task(browser_login.run_login())
    writer = None
    try:
        await ports_ready.wait()
        reader, writer = await asyncio.open_connection("127.0.0.1", relay_ports[0])
        await relay_started.wait()
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(task), timeout=0.1)
        allow_finish.set()
        assert await asyncio.wait_for(reader.read(), timeout=2) == b"callback response"
        assert await task == 0
    finally:
        allow_finish.set()
        if writer is not None:
            writer.close()
            await writer.wait_closed()
        await task


@pytest.mark.asyncio
async def test_login_does_not_hang_on_a_stalled_callback(monkeypatch):
    relay_started = asyncio.Event()
    ports_ready = asyncio.Event()
    relay_ports = []
    real_start = browser_login.start_relay

    async def stalled_relay(reader, writer, target):
        relay_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            writer.close()
            await writer.wait_closed()

    async def ephemeral_start(host, port, target, **kwargs):
        server = await real_start("127.0.0.1", 0, target, **kwargs)
        relay_ports.append(server.sockets[0].getsockname()[1])
        if len(relay_ports) == 2:
            ports_ready.set()
        return server

    class Process:
        returncode = 0

        async def wait(self):
            await relay_started.wait()
            return 0

    async def fake_process(*args):
        return Process()

    monkeypatch.setattr(browser_login, "_relay", stalled_relay)
    monkeypatch.setattr(browser_login, "start_relay", ephemeral_start)
    monkeypatch.setattr(browser_login, "DRAIN_TIMEOUT", 0.05, raising=False)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_process)
    task = asyncio.create_task(browser_login.run_login())
    writer = None
    try:
        await ports_ready.wait()
        reader, writer = await asyncio.open_connection("127.0.0.1", relay_ports[0])
        assert await asyncio.wait_for(task, timeout=1) == 0
        assert await asyncio.wait_for(reader.read(), timeout=1) == b""
    finally:
        if writer is not None:
            writer.close()
            await writer.wait_closed()
