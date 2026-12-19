"""架空のワークスペースで導入から承認までを確認する。"""

from datetime import date, timedelta
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


KIT = Path(__file__).resolve().parents[1]


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name)
        self.feedback = self.workspace / "Memory" / "feedback.md"
        self.preferences = self.workspace / "Memory" / "preferences.md"

    def run_tool(self, *args, name="feedback", workspace=None, success=True):
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(KIT / "Tools" / f"{name}.py"),
             "--workspace", str(self.workspace if workspace is None else workspace), *args],
            capture_output=True, encoding="utf-8",
        )
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout
        self.assertNotEqual(result.returncode, 0, result.stdout)
        return result.stderr

    def record(self, condition, *args):
        output = self.run_tool(
            "record", "--condition", condition,
            "--prevention", "先に読み手を確認する",
            "--check", "案内文の冒頭を見直す", *args,
        )
        return output.strip().split()[-1]

    def test_既存の会社ルールを保持して追記(self):
        agents = self.workspace / "AGENTS.md"
        original_agents = "# 組織の指示\r\n"
        original_feedback = "# 振り返り\r\n\r\n週次で確認する。\r\n"
        original_preferences = "# 運用方針\r\n\r\n- 既存の承認を得てから変更する。\r\n"
        self.feedback.parent.mkdir()
        agents.write_bytes(original_agents.encode("utf-8"))
        self.feedback.write_bytes(original_feedback.encode("utf-8"))
        self.preferences.write_bytes(original_preferences.encode("utf-8-sig"))

        self.run_tool("init", "--with-agents")
        self.run_tool("init", "--with-agents")
        self.assertEqual(agents.read_bytes(), original_agents.encode("utf-8"))
        self.assertEqual(self.feedback.read_bytes(), original_feedback.encode("utf-8"))
        self.assertEqual(self.preferences.read_bytes(), original_preferences.encode("utf-8-sig"))
        self.assertTrue((self.feedback.parent / "current.md").is_file())

        key = self.record("架空の手順書を提出するとき")
        self.assertTrue(self.feedback.read_bytes().startswith(original_feedback.encode("utf-8")))
        self.assertEqual(self.preferences.read_bytes(), original_preferences.encode("utf-8-sig"))
        self.run_tool("approve", key)
        updated = self.preferences.read_bytes()
        self.assertTrue(updated.startswith(original_preferences.encode("utf-8-sig")))
        self.assertIn("適用条件　架空の手順書".encode("utf-8"), updated)
        self.run_tool("approve", key)
        self.assertEqual(self.preferences.read_bytes(), updated)

    def test_重複と案件固有の扱い(self):
        self.run_tool("init")
        first = self.record("架空の説明資料を確認するとき")
        duplicate = self.record("  架空の説明資料を確認するとき  ")
        paraphrase = self.record("説明用の架空資料を確認するとき")
        project = self.record("架空の説明資料を確認するとき", "--project", "架空案件")
        self.assertEqual(first, duplicate)
        self.assertNotEqual(first, project)
        self.assertIn("別案件", self.run_tool("merge", project, "--into", first, success=False))
        self.run_tool("merge", paraphrase, "--into", first)
        self.assertIn("整理済み", self.run_tool("approve", paraphrase, success=False))
        self.assertIn("案件固有", self.run_tool("approve", project, success=False))
        self.assertEqual(self.feedback.read_text(encoding="utf-8").count('"kind":"record"'), 3)

        review = self.run_tool(name="review")
        self.assertIn("重複 → " + first, review)
        self.assertIn("案件: 架空案件", review)
        self.assertIn("共通の承認待ち", review)
        later_date = (date.today() + timedelta(days=7)).isoformat()
        next_week = self.run_tool("--week-of", later_date, name="review")
        self.assertIn(first, next_week)
        self.assertNotIn(project, next_week)

    def test_配布フォルダ内には記録しない(self):
        error = self.run_tool("init", workspace=KIT, success=False)
        self.assertIn("配布フォルダの外", error)

    def test_空のワークスペース指定を拒否(self):
        self.assertIn("フォルダを指定", self.run_tool("init", workspace="", success=False))
        self.assertIn("フォルダを指定", self.run_tool(name="review", workspace="", success=False))

    def test_ハードリンクのファイルを更新しない(self):
        self.run_tool("init")
        outside = self.workspace / "別の記録.md"
        outside.write_text("# 架空の既存ルール\n", encoding="utf-8")
        self.feedback.unlink()
        try:
            os.link(outside, self.feedback)
        except OSError as error:
            self.skipTest(f"テスト環境のハードリンクが利用できません: {error}")
        original = outside.read_bytes()
        error = self.run_tool(
            "record", "--condition", "架空の適用条件", "--prevention", "再発防止策",
            "--check", "次回の確認", success=False,
        )
        self.assertIn("ハードリンク", error)
        self.assertEqual(outside.read_bytes(), original)

    def test_ロック中に追加しない(self):
        self.run_tool("init")
        lock = self.workspace / ".ai-workspace-kit.lock"
        lock.touch()
        original = self.feedback.read_bytes()
        error = self.run_tool(
            "record", "--condition", "架空の適用条件", "--prevention", "再発防止策",
            "--check", "次回の確認", success=False,
        )
        self.assertIn("ロック", error)
        self.assertEqual(self.feedback.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
