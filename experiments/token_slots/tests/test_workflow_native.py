"""Exercise Omega's real workflow loader and Python bridge with native PeTTa.

No LLM/channel/embedding process is started. Set PETTA_PATH and make swipl
available to run; ordinary dependency-light Python test runs skip this check.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]


class NativeWorkflowTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("PETTA_PATH") and shutil.which("swipl"),
                         "requires native PeTTa and SWI-Prolog")
    def test_real_workflow_load_accessor_and_unload(self):
        petta = Path(os.environ["PETTA_PATH"]).resolve()
        self.assertTrue((petta / "run.sh").is_file())
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            (temp / "anchor").mkdir()
            (temp / "Omega").symlink_to(ROOT, target_is_directory=True)
            # Register the same named-library relationship that git-import!
            # establishes, without cloning or modifying the tested checkout.
            q = json.dumps
            statements = [
                f'!(translatePredicate (asserta (Predicate (library_path {q(str(temp / "anchor"))}))))',
            ]
            for path in ("tests/lib/utils", "src/helper.py", "src/fileio.py", "src/utils",
                         "src/logger.py", "src/log", "src/skills",
                         "plugins/workflow/workflow", "plugins/workflow/skill_catalog.py"):
                statements.append(f"!(import! &self (library Omega ./{path}))")
            instructions = ROOT / "plugins/workflow/instructions"
            statements += [
                f'(= (pluginWorkflowInstructionsDir) {q(str(instructions))})',
                '(= (send $msg) ())',
                '!(change-state! &workflow_active_name "")',
                f'!(test (string_length (workflow-load-problem {q(str(instructions / "token-slot-audit"))})) 0)',
                '!(test (contains-text (workflow-catalog (instructionsDir)) "token-slot-audit") True)',
                '!(collapse (workflow-load-instructions token-slot-audit))',
                '!(test (get-state &workflow_active_name) token-slot-audit)',
                '!(test (collapse (match &self (dynamic-skill token-slot-audit-case $details) registered)) (registered))',
                '!(test (contains-text (token-slot-audit-case "../../bad") "ERROR: invalid case ID") True)',
                '!(test (contains-text (token-slot-audit-case "c_0123456789abcdef01234567") "ERROR: set OMEGA_SLOT_AUDIT_DIR") True)',
                '!(collapse (workflow-unload-instructions))',
                '!(test (get-state &workflow_active_name) "")',
                '!(test (collapse (match &self (dynamic-skill token-slot-audit-case $details) registered)) ())',
            ]
            program = temp / "workflow_smoke.metta"
            program.write_text("\n".join(statements) + "\n", encoding="utf-8")
            env = os.environ.copy()
            env.pop("OMEGA_SLOT_AUDIT_DIR", None)
            env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
            result = subprocess.run(["sh", str(petta / "run.sh"), str(program)],
                                    cwd=ROOT, env=env, text=True, capture_output=True, timeout=30)
            output = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout + result.stderr)
            self.assertEqual(result.returncode, 0, output[-5000:])
            self.assertNotIn("❌", output, output[-5000:])
            self.assertIsNone(re.search(r"^ERROR:", output, re.M), output[-5000:])
            self.assertEqual(output.count("✅"), 8, output[-5000:])


if __name__ == "__main__":
    unittest.main()
