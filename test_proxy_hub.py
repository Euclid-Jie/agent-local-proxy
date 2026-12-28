import asyncio
import os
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
                     patch.object(hub, "FAST_LANE_ENABLED", True), \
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
        with patch.object(hub, "FAST_LANE_ENABLED", True), \
             patch("asyncio.open_connection", side_effect=[(reader(b""), primary), ConnectionRefusedError()]) as connect:
            with self.assertRaises(OSError):
                await hub.open_upstream_for_target("api.openai.com:443", b"CONNECT api.openai.com:443 HTTP/1.1\r\n\r\n")
        self.assertEqual(connect.call_count, 2)
        primary.close.assert_called_once()

    async def test_local_failure_reports_reason_on_fast_fallback(self):
        for error, expected in [(ConnectionRefusedError(), "代理连接失败"), (asyncio.TimeoutError(), "连接超时")]:
            with self.subTest(error=error), \
                 patch.object(hub, "FAST_LANE_ENABLED", True), \
                 patch("asyncio.open_connection", side_effect=[
                     error, (reader(b"HTTP/1.1 200 OK\r\n\r\n"), writer()),
                 ]):
                _, _, route, _, reason = await hub.open_upstream_for_target(
                    "example.org:443", b"CONNECT example.org:443 HTTP/1.1\r\n\r\n")
                self.assertEqual((route, reason), ("fast-fallback", expected))

    async def test_plain_http_does_not_send_a_handshake(self):
        proxy = writer()
        with patch("asyncio.open_connection", return_value=(reader(b""), proxy)):
            _, _, route, reply, reason = await hub.open_upstream_for_target("http://example.org/", b"")
        self.assertEqual((route, reply), ("local", b""))
        self.assertIsNone(reason)
        proxy.write.assert_not_called()

    async def test_disabled_fast_lane_never_touches_fast_lane(self):
        # A plain install has no ssh host configured: no candidate may point at :10812, so
        # there is no failed connect (and no ECONNREFUSED) on every OpenAI request.
        ok = b"HTTP/1.1 200 OK\r\n\r\n"
        for target, head in [
            ("api.openai.com:443", b"CONNECT api.openai.com:443 HTTP/1.1\r\n\r\n"),
            ("example.org:443", b"CONNECT example.org:443 HTTP/1.1\r\n\r\n"),
        ]:
            with self.subTest(target=target), \
                 patch.object(hub, "FAST_LANE_ENABLED", False), \
                 patch("asyncio.open_connection", return_value=(reader(ok), writer())) as connect:
                _, _, route, _, _ = await hub.open_upstream_for_target(target, head)
            self.assertEqual(route, "local")
            self.assertEqual(connect.call_count, 1)
            self.assertEqual(connect.call_args.args, (hub.BULK_UPSTREAM_HOST, hub.BULK_UPSTREAM_PORT))


class FastLaneDetectionTest(unittest.TestCase):
    def test_disabled_by_default_without_ssh_host(self):
        with patch.dict("os.environ", {}, clear=False):
            os.environ.pop(hub.FAST_LANE_ENV, None)
            os.environ.pop(hub.FAST_SSH_HOST_ENV, None)
            enabled, reason = hub.detect_fast_lane()
        self.assertFalse(enabled)
        self.assertIn(hub.FAST_SSH_HOST_ENV, reason)

    def test_no_ssh_host_entry_disables_fast_lane(self):
        # `ssh -G <alias>` with no config entry echoes hostname back as the alias itself.
        with patch.dict("os.environ", {hub.FAST_SSH_HOST_ENV: "myhost", hub.FAST_LANE_ENV: "auto"}, clear=False), \
             patch.object(hub.shutil, "which", return_value="ssh"), \
             patch.object(hub.subprocess, "run", return_value=Mock(returncode=0, stdout="hostname myhost\nuser me\n")):
            enabled, reason = hub.detect_fast_lane()
        self.assertFalse(enabled)
        self.assertIn("Host myhost", reason)

    def test_unresolvable_ssh_target_disables_fast_lane(self):
        with patch.dict("os.environ", {hub.FAST_SSH_HOST_ENV: "myhost", hub.FAST_LANE_ENV: "auto"}, clear=False), \
             patch.object(hub.shutil, "which", return_value="ssh"), \
             patch.object(hub.subprocess, "run", return_value=Mock(returncode=0, stdout="hostname myhost.example.invalid\n")), \
             patch.object(hub.socket, "gethostbyname", side_effect=OSError("no such host")):
            enabled, reason = hub.detect_fast_lane()
        self.assertFalse(enabled)
        self.assertIn("does not resolve", reason)

    def test_resolvable_ssh_alias_enables_fast_lane(self):
        with patch.dict("os.environ", {hub.FAST_SSH_HOST_ENV: "myhost", hub.FAST_LANE_ENV: "auto"}, clear=False), \
             patch.object(hub.shutil, "which", return_value="ssh"), \
             patch.object(hub.subprocess, "run", return_value=Mock(returncode=0, stdout="hostname 203.0.113.7\n")), \
             patch.object(hub.socket, "gethostbyname", return_value="203.0.113.7"):
            enabled, reason = hub.detect_fast_lane()
        self.assertTrue(enabled)
        self.assertIn("203.0.113.7", reason)

    def test_env_override(self):
        with patch.dict("os.environ", {hub.FAST_SSH_HOST_ENV: "myhost"}, clear=False):
            os.environ[hub.FAST_LANE_ENV] = "off"
            enabled, reason = hub.detect_fast_lane()
            self.assertFalse(enabled)
            self.assertIn("AGENT_LOCAL_PROXY_FAST_LANE", reason)
            os.environ[hub.FAST_LANE_ENV] = "on"
            self.assertTrue(hub.detect_fast_lane()[0])
