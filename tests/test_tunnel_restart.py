"""クイックトンネル（cloudflared）が落ちたときの起動し直し：理由を出す・429 は間を空ける・つながったら回数を数え直す。
本物の cloudflared は起動しない（Cloudflare に断られないよう、作ったふりの相手を使う）。STATE_MACHINES.md の 19-3。"""
import io
import sys
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import studio  # noqa: E402


class FakeProc:
    def __init__(self, lines, code=1):
        self.stdout = iter(lines)
        self.code = code

    def wait(self, *a):
        return self.code


class TunnelRestartTest(unittest.TestCase):
    def run_tunnel(self, scripts):
        """scripts：起動するたびに cloudflared が出す行の並び。起動し直しは sleep を止めて、そのまま次を起動する"""
        procs = iter([FakeProc(x) for x in scripts])
        started, waits = [], []
        out = io.StringIO()

        def popen(*a, **k):
            p = next(procs, None)
            if p is None:
                raise RuntimeError("起動しすぎ")
            started.append(p)
            return p

        class SyncThread:                       # 読む処理をその場で動かす（テストを待たせない）
            def __init__(self, target, daemon=None):
                self.target = target

            def start(self):
                self.target()

        with mock.patch.object(studio, "find_cloudflared", return_value="cloudflared"), \
             mock.patch.object(studio.subprocess, "Popen", side_effect=popen), \
             mock.patch.object(studio, "_end_with_me", lambda p: None), \
             mock.patch.object(studio.threading, "Thread", SyncThread), \
             mock.patch.object(studio.time, "sleep", side_effect=lambda s: waits.append(s)), \
             mock.patch.dict(studio.TUNNEL, {"url": None, "proc": None, "restarts": 0, "stopping": False}, clear=True), \
             redirect_stdout(out):
            try:
                studio.start_quick_tunnel(8798)
            except RuntimeError:
                pass
            url = studio.TUNNEL["url"]
        return out.getvalue(), waits, len(started), url

    def test_429_waits_longer_and_says_why(self):
        busy = ["INF Requesting new quick Tunnel on trycloudflare.com...",
                "quick tunnel provisioning failed with status 429: [10000] Tunnelstore request failed"]
        ok = ["INF |  https://abc-def.trycloudflare.com  |"]
        text, waits, n, url = self.run_tunnel([busy, busy, ok + []])
        self.assertIn("作りすぎ", text)
        self.assertNotIn("渡し直して", text.split("トンネルのアドレス")[0])   # まだ配っていないので「渡し直し」とは言わない
        self.assertEqual(waits[:2], [90, 90])
        self.assertEqual(n, 3)

    def test_other_failure_shows_reason(self):
        bad = ["2026 ERR failed to dial to edge with quic: timeout"]
        text, waits, n, url = self.run_tunnel([bad])
        self.assertIn("failed to dial", text)
        self.assertEqual(waits[0], 20)

    def test_success_resets_count(self):
        ok = ["INF |  https://abc-def.trycloudflare.com  |"]
        # つながっては落ちる、を6回：つながるたびに数え直すので、5回であきらめない
        text, waits, n, url = self.run_tunnel([ok] * 7)
        self.assertNotIn("あきらめました", text)
        self.assertGreaterEqual(n, 7)
        self.assertIn("渡し直して", text)


if __name__ == "__main__":
    unittest.main()
