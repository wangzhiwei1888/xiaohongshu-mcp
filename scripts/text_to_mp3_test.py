#!/usr/bin/env python3
"""text_to_mp3 的可重复回归测试。不调用真实配音模型。"""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import text_to_mp3 as tts


class TextInputTest(unittest.TestCase):
    def test_read_text_from_argument(self):
        self.assertEqual(tts.read_text("  今天天气一般。  ", None), "今天天气一般。")

    def test_read_text_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "line.txt"
            path.write_text("路上人不多。\n", encoding="utf-8")
            self.assertEqual(tts.read_text(None, str(path)), "路上人不多。")

    def test_read_text_rejects_both_sources(self):
        with self.assertRaisesRegex(RuntimeError, "只提供"):
            tts.read_text("一句", "a.txt")

    def test_read_text_rejects_empty(self):
        with self.assertRaisesRegex(RuntimeError, "不能为空"):
            tts.read_text("   ", None)

    def test_read_text_from_stdin(self):
        with mock.patch.object(tts.sys, "stdin", io.StringIO("从标准输入朗读。\n")):
            tts.sys.stdin.isatty = lambda: False  # type: ignore[method-assign]
            self.assertEqual(tts.read_text(None, None), "从标准输入朗读。")


class OutputPathTest(unittest.TestCase):
    def test_resolve_out_path_adds_mp3_suffix(self):
        path = tts.resolve_out_path("/tmp/demo")
        self.assertEqual(path.name, "demo.mp3")

    def test_resolve_out_path_keeps_mp3(self):
        path = tts.resolve_out_path("/tmp/demo.mp3")
        self.assertEqual(path.name, "demo.mp3")


class CommandBuildTest(unittest.TestCase):
    def test_clone_cmd_uses_ref_audio_and_skips_style_flags(self):
        cmd = tts.build_tts_cmd(
            "测试克隆",
            Path("/tmp/tts"),
            ref_wav=Path("/tmp/ref.wav"),
            ref_text="参考文本",
        )
        self.assertIn("--ref_audio", cmd)
        self.assertIn("/tmp/ref.wav", cmd)
        self.assertIn("--ref_text", cmd)
        self.assertIn("参考文本", cmd)
        self.assertNotIn("--gender", cmd)
        self.assertNotIn("--pitch", cmd)
        self.assertIn("--join_audio", cmd)

    def test_default_cmd_uses_yujie_style(self):
        cmd = tts.build_tts_cmd("测试御姐", Path("/tmp/tts"))
        self.assertIn("--gender", cmd)
        self.assertEqual(cmd[cmd.index("--gender") + 1], "female")
        self.assertEqual(cmd[cmd.index("--pitch") + 1], "0.5")
        self.assertEqual(cmd[cmd.index("--speed") + 1], "0.5")
        self.assertNotIn("--ref_audio", cmd)

    def test_validate_pitch_speed_rejects_mid_values(self):
        with self.assertRaisesRegex(RuntimeError, "pitch"):
            tts.validate_pitch_speed(0.7, 0.5)
        with self.assertRaisesRegex(RuntimeError, "speed"):
            tts.validate_pitch_speed(0.5, 1.2)

    def test_prepare_ref_wav_trims_to_six_seconds(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "ref.m4a"
            dest = Path(tmp) / "ref.wav"
            src.write_bytes(b"fake")
            with mock.patch.object(tts, "run_cmd") as run_cmd, mock.patch.object(
                tts, "probe_duration", return_value=6.0
            ):
                tts.prepare_ref_wav(src, dest)
            cmd = run_cmd.call_args[0][0]
            self.assertIn("-af", cmd)
            self.assertIn("atrim=duration=6", cmd[cmd.index("-af") + 1])
            self.assertEqual(cmd[cmd.index("-ar") + 1], "16000")


class CliGuardTest(unittest.TestCase):
    def test_cli_requires_text(self):
        with mock.patch.object(tts.sys.stdin, "isatty", return_value=True):
            code = tts.main([])
        self.assertEqual(code, 1)

    def test_cli_rejects_missing_ref_audio(self):
        with mock.patch.object(tts, "require_runtime"):
            code = tts.main(["你好", "--ref-audio", "/tmp/missing-ref-audio.m4a", "-o", "/tmp/out.mp3"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
