#!/usr/bin/env python3
"""remix_publish 的可重复回归测试。不调用真实配音模型和发布接口。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import remix_publish as rp


class TitleAndCopyTest(unittest.TestCase):
    def test_calc_title_length_counts_chinese_as_one(self):
        self.assertEqual(rp.calc_title_length("白上衣配黑色包臀裙"), 9)
        self.assertEqual(rp.calc_title_length("abc"), 2)
        self.assertEqual(rp.calc_title_length("白a"), 2)

    def test_clip_title_respects_limit(self):
        title = rp.clip_title("这是我理想中的健身穿搭真的很好看啊！")
        self.assertLessEqual(rp.calc_title_length(title), rp.TITLE_LIMIT)
        self.assertTrue(title)

    def test_parse_content_extracts_hashtags(self):
        title, body, tags = rp.parse_content_txt(
            "这是我理想中的健身穿搭！\n\n#自信魅力展现[话题]# #气质[话题]#\n腰线干净。\n"
        )
        self.assertEqual(title, "这是我理想中的健身穿搭！")
        self.assertEqual(body, "腰线干净。")
        self.assertEqual(tags, ["自信魅力展现", "气质"])


class NoteLayoutTest(unittest.TestCase):
    def test_list_source_images_skips_theme_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            note = Path(tmp)
            (note / "01.jpg").write_bytes(b"src")
            (note / "01_theme.jpg").write_bytes(b"theme")
            (note / "video_overlay.png").write_bytes(b"overlay")
            (note / "video.mp4").write_bytes(b"video")
            images = rp.list_source_images(note)
            self.assertEqual([p.name for p in images], ["01.jpg"])
            self.assertEqual(rp.find_source_video(note).name, "video.mp4")

    def test_draft_plan_reads_content_and_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            note = Path(tmp)
            (note / "content.txt").write_text(
                "白上衣配黑色包臀裙\n\n白色修身短袖配黑色包臀裙，腰线收得很干净。\n",
                encoding="utf-8",
            )
            plan = rp.draft_plan(note)
            self.assertEqual(plan.title, "白上衣配黑色包臀裙")
            self.assertIn("腰线收得很干净", plan.content)
            self.assertTrue(plan.narration)
            self.assertTrue(plan.is_ai_generated)

            plan = rp.draft_plan(
                note,
                {
                    "title": "黑白穿搭",
                    "narration": "这套白上衣配黑裙，腰线收得很干净。",
                    "tags": "穿搭,氛围感",
                },
            )
            self.assertEqual(plan.title, "黑白穿搭")
            self.assertEqual(plan.tags, ["穿搭", "氛围感"])
            self.assertEqual(plan.narration, "这套白上衣配黑裙，腰线收得很干净。")


class OverlayTest(unittest.TestCase):
    def test_overlay_image_writes_jpeg(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow 未安装")

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "01.jpg"
            dest = Path(tmp) / "01_theme.jpg"
            Image.new("RGB", (320, 480), (240, 240, 240)).save(src, format="JPEG")
            rp.overlay_image(src, dest, "温柔御姐感", "白上衣 × 黑包臀裙")
            self.assertTrue(dest.exists())
            with Image.open(dest) as out:
                self.assertEqual(out.size, (320, 480))
                self.assertEqual(out.format, "JPEG")

    def test_video_overlay_places_text_at_bottom(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow 未安装")

        overlay = rp.make_overlay(320, 480, "粉色穿搭", "短开衫 × 阔腿裤", position="bottom")
        top_alpha = overlay.getpixel((160, 20))[3]
        bottom_alpha = overlay.getpixel((160, 460))[3]
        self.assertGreater(bottom_alpha, top_alpha)
        self.assertEqual(overlay.getpixel((160, 20)), (0, 0, 0, 0))


class PublishGuardTest(unittest.TestCase):
    def test_publish_rejects_wrong_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            note = Path(tmp)
            (note / "video_theme.mp4").write_bytes(b"video")
            plan = rp.RemixPlan(title="黑白穿搭", content="正文", tags=["穿搭"])
            with mock.patch.object(rp, "current_username", return_value="小红薯AAAA"):
                with self.assertRaisesRegex(RuntimeError, "不是指定的"):
                    rp.publish_note(note, plan, "小红薯BBBB", "http://localhost:18060")

    def test_cli_publish_requires_yes_and_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            note = Path(tmp)
            (note / "content.txt").write_text("标题\n\n正文\n", encoding="utf-8")
            with mock.patch.object(rp, "remix_note", return_value={
                "note_dir": str(note),
                "plan": {
                    "title": "标题",
                    "content": "正文",
                    "tags": [],
                    "overlay_title": "标题",
                    "overlay_subtitle": "正文",
                    "narration": "正文。",
                    "visibility": "公开可见",
                },
                "images": [],
                "video": None,
                "voice": None,
            }):
                code = rp.main([str(note), "--publish"])
            self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
