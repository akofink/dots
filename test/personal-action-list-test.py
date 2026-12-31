#!/usr/bin/env python3
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "bin" / "personal-action-list.py"


class PersonalActionListTests(unittest.TestCase):
    def run_helper(self, path: Path, host: str = "akmac", machine_class: str = "personal") -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["PERSONAL_ACTION_LIST_FILE"] = str(path)
        env["PERSONAL_ACTION_HOST"] = host
        env["MACHINE_CLASS"] = machine_class
        return subprocess.run(["python3", str(SCRIPT)], env=env, text=True, capture_output=True, check=True)

    def test_selects_current_and_any_host_open_actions_without_consuming(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "actions.md"
            source = (
                "## Machine-wide actions (by host)\n"
                "### Operator actions\n"
                "#### akmac\n- [ ] local action\n"
                "#### akwin\n- [ ] other host action\n"
                "#### any host\n- [ ] shared action\n"
                "### Agent follow-ups\n"
                "#### akmac\n- [x] resolved action\n- [ ] local follow-up\n"
                "#### any host\n- [ ] shared follow-up\n"
            )
            path.write_text(source, encoding="utf-8")

            result = self.run_helper(path)

            self.assertIn("local action", result.stdout)
            self.assertIn("shared action", result.stdout)
            self.assertIn("local follow-up", result.stdout)
            self.assertIn("shared follow-up", result.stdout)
            self.assertNotIn("other host action", result.stdout)
            self.assertNotIn("resolved action", result.stdout)
            self.assertEqual(path.read_text(encoding="utf-8"), source)

    def test_generic_local_pointer_resolves_the_source_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            action_file = root / "source.md"
            action_file.write_text("## Machine-wide actions (by host)\n### Operator actions\n#### any host\n- [ ] configured action\n")
            pointer = root / "config" / "action-path"
            pointer.parent.mkdir()
            pointer.write_text(str(action_file) + "\n")
            env = os.environ.copy()
            env.pop("PERSONAL_ACTION_LIST_FILE", None)
            env["DOTS_PERSONAL_ACTION_POINTER"] = str(pointer)
            env["PERSONAL_ACTION_HOST"] = "akmac"
            result = subprocess.run(["python3", str(SCRIPT)], env=env, text=True, capture_output=True, check=True)
            self.assertIn("configured action", result.stdout)

    def test_work_machine_does_not_surface_personal_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "actions.md"
            path.write_text("## Machine-wide actions (by host)\n### Operator actions\n#### any host\n- [ ] personal action\n")
            result = self.run_helper(path, machine_class="work")
            self.assertEqual(result.stdout, "")

    def test_missing_file_prints_one_line_on_a_personal_machine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.md"
            self.assertEqual(self.run_helper(missing).stdout, f"Personal action list not found: {missing}\n")
            self.assertEqual(self.run_helper(missing, machine_class="agent").stdout, "")

    def run_unconfigured(self, root: Path) -> str:
        env = {"PATH": os.environ["PATH"], "HOME": str(root), "PERSONAL_ACTION_HOST": "akwin"}
        return subprocess.run(["python3", str(SCRIPT)], env=env, text=True, capture_output=True, check=True).stdout

    def test_without_a_pointer_the_notes_checkout_names_the_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(self.run_unconfigured(root), "Personal action list not found: nothing names it\n")
            notes = root / "dev/repos/notes"
            (notes / "agents").mkdir(parents=True)
            (notes / "agents/personal-action-list-path").write_text("list.md\n")
            (notes / "list.md").write_text(
                "## Machine-wide actions (by host)\n### Operator actions\n#### akwin\n- [ ] default action\n")
            self.assertIn("default action", self.run_unconfigured(root))


if __name__ == "__main__":
    unittest.main()
