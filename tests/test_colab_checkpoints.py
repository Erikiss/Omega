import io
import os
import sqlite3
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

from colab.checkpoints import prepare_memory, save_memory


class TestColabCheckpoints(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.drive = self.root / "Drive"
        self.live = self.root / "first" / "memory"
        prepare_memory(self.live, self.drive)
        (self.live / "history.metta").write_text("first turn")

    def fresh_checkout(self):
        checkout = self.root / "second"
        memory = checkout / "memory"
        memory.mkdir(parents=True)
        (memory / "history.metta").write_text("")
        git = ["git", "-C", str(checkout)]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "memory"], check=True)
        subprocess.run([*git, "-c", "user.name=test", "-c", "user.email=test@example.org",
                        "-c", "commit.gpgsign=false", "commit", "-qm", "seed"], check=True)
        return memory

    def test_round_trip_and_resume_in_same_vm(self):
        second = self.fresh_checkout()
        workflow = self.live / "workflow_space"
        workflow.mkdir()
        (workflow / "todo").write_text("research notes")
        chroma = self.live / "chroma_db"
        chroma.mkdir()
        with sqlite3.connect(chroma / "chroma.sqlite3") as db:
            db.execute("CREATE TABLE memories (content TEXT)")
            db.execute("INSERT INTO memories VALUES ('an earlier conversation')")
        checkpoint = save_memory(self.live, self.drive)
        self.assertEqual(prepare_memory(second, self.drive), checkpoint)
        self.assertEqual((second / "history.metta").read_text(), "first turn")
        self.assertEqual((second / "workflow_space/todo").read_text(), "research notes")
        self.assertEqual((second / "history.metta").stat().st_mode & 0o777, 0o600)
        with sqlite3.connect(second / "chroma_db/chroma.sqlite3") as db:
            self.assertEqual(db.execute("SELECT content FROM memories").fetchone(),
                             ("an earlier conversation",))
        (second / "history.metta").write_text("another turn")
        self.assertIsNone(prepare_memory(second, self.drive))
        self.assertEqual((second / "history.metta").read_text(), "another turn")

    def test_conflicts_and_incomplete_saves_preserve_prior_checkpoint(self):
        second = self.fresh_checkout()
        first = save_memory(self.live, self.drive)
        prepare_memory(second, self.drive)
        newer = save_memory(self.live, self.drive)
        with self.assertRaisesRegex(RuntimeError, "another session"):
            save_memory(second, self.drive)
        (self.live / "linked-data").symlink_to(self.root)
        with self.assertRaises(ValueError):
            save_memory(self.live, self.drive)
        self.assertEqual(set(self.drive.iterdir()), {first, newer})

    def test_privileged_helper_rejects_special_permissions_and_hardlinks(self):
        history = self.live / "history.metta"
        history.chmod(0o4600)
        with self.assertRaises(ValueError):
            save_memory(self.live, self.drive)
        history.chmod(0o600)
        os.link(history, self.root / "external-link")
        with self.assertRaises(ValueError):
            save_memory(self.live, self.drive)
        self.assertEqual(list(self.drive.iterdir()), [])

    def test_bad_archives_leave_the_local_checkout_intact(self):
        second = self.fresh_checkout()
        archive = save_memory(self.live, self.drive)
        archive.write_bytes(archive.read_bytes()[:-4])
        with self.assertRaises(EOFError):
            prepare_memory(second, self.drive)
        for name, kind in [("../escaped", tarfile.REGTYPE), ("linked", tarfile.SYMTYPE),
                           ("linked", tarfile.LNKTYPE), ("/etc/invalid", tarfile.REGTYPE)]:
            with self.subTest(name=name, kind=kind):
                with tarfile.open(archive, mode="w:gz") as output:
                    entry = tarfile.TarInfo(name)
                    entry.type = kind
                    entry.linkname = "/etc"
                    output.addfile(entry, io.BytesIO())
                with self.assertRaises(ValueError):
                    prepare_memory(second, self.drive)
                self.assertEqual(list(second.iterdir()), [second / "history.metta"])
                self.assertEqual((second / "history.metta").read_text(), "")
