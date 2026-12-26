import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

import proxy_hub as hub


def reader(data):
    stream = asyncio.StreamReader()
    stream.feed_data(data)
    stream.feed_eof()
    return stream


def writer():
    return Mock(get_extra_info=Mock(return_value=None), drain=AsyncMock(), wait_closed=AsyncMock())


class TunnelTest(unittest.IsolatedAsyncioTestCase):
    async def test_handshake(self):
        head = b"CONNECT api.openai.com:443 HTTP/1.1\r\n\r\n"
        ok = b"HTTP/1.1 200 OK\r\n\r\n"
        denied = b"HTTP/1.1 407 Auth required\r\n\r\n"
        for first in (b"HTTP/1.1 502 Bad Gateway\r\n\r\n", b"", b"bad response\r\n\r\n", denied, ok):
            with self.subTest(first=first):
                primary, backup, client = writer(), writer(), writer()
                with patch.object(hub, "lookup_tcp_client_pid", return_value=None), \
                     patch.object(hub, "classify_pid", return_value=("other", "test", None)), \
                     patch.object(hub, "STATE", hub.HubState()) as state, \
                     patch("asyncio.open_connection", side_effect=[(reader(first), primary), (reader(ok), backup)]) as connect:
                    await hub.handle_client(reader(head + b"payload"), client)
                retry = first not in (ok, denied)
                reason = state.connections[0].get("fallback_reason")
                if retry:
                    self.assertIn("502" if first.startswith(b"HTTP") else "CONNECT", reason)
                else:
                    self.assertIsNone(reason)
                self.assertEqual(connect.call_count, 2 if retry else 1)
                self.assertEqual(client.write.call_args_list[0].args[0], denied if first == denied else ok)
                if retry:
                    primary.write.assert_called_once_with(head)
                    primary.close.assert_called()
                if first != denied:
                    (backup if retry else primary).write.assert_any_call(b"payload")

    async def test_handshake_timeout_and_backup_failure(self):
        primary = writer()
        primary.drain.side_effect = asyncio.TimeoutError()
        with patch("asyncio.open_connection", side_effect=[(reader(b""), primary), ConnectionRefusedError()]) as connect:
            with self.assertRaises(OSError):
                await hub.open_upstream_for_target("api.openai.com:443", b"CONNECT api.openai.com:443 HTTP/1.1\r\n\r\n")
        self.assertEqual(connect.call_count, 2)
        primary.close.assert_called_once()

    async def test_local_failure_reports_reason_on_zeus_fallback(self):
        for error, expected in [(ConnectionRefusedError(), "代理连接失败"), (asyncio.TimeoutError(), "连接超时")]:
            with self.subTest(error=error), patch("asyncio.open_connection", side_effect=[
                error, (reader(b"HTTP/1.1 200 OK\r\n\r\n"), writer()),
            ]):
                _, _, route, _, reason = await hub.open_upstream_for_target(
                    "example.org:443", b"CONNECT example.org:443 HTTP/1.1\r\n\r\n")
                self.assertEqual((route, reason), ("zeus-fallback", expected))

    async def test_plain_http_does_not_send_a_handshake(self):
        proxy = writer()
        with patch("asyncio.open_connection", return_value=(reader(b""), proxy)):
            _, _, route, reply, reason = await hub.open_upstream_for_target("http://example.org/", b"")
        self.assertEqual((route, reply), ("local", b""))
        self.assertIsNone(reason)
        proxy.write.assert_not_called()
