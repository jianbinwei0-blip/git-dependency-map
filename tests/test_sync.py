import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dest = self.root / "dest"
        self.refs = self.root / "list"
        self.log = self.root / "calls"
        git = self.root / "git"
        git.write_text("""#!/bin/sh
echo "$*" >> "$LOG"
case "$1" in
  clone) [ "$FAIL" != empty ] || exit 0; [ "$FAIL" != clone ] || exit 4; mkdir -p "$4/.git"; echo "$3" > "$4/.git/origin" ;;
  -C) case "$3" in
    remote) [ "$4" = get-url ] || exit 9; cat "$2/.git/origin" ;;
    fetch) [ "$FAIL" != fetch ] ;;
    *) exit 8 ;;
  esac ;;
  *) exit 7 ;;
esac
""")
        git.chmod(0o700)
        self.env = dict(os.environ, PATH=str(self.root) + ":" + os.environ["PATH"], LOG=str(self.log))

    def sync(self, names, fail=""):
        self.refs.write_text(names)
        return subprocess.run([SCRIPTS / "sync_github_repos.sh", "--repos-file", self.refs,
                               "--dest", self.dest], env=dict(self.env, FAIL=fail),
                              capture_output=True, text=True)

    def test_collision_and_map(self):
        result = self.sync("one/same\ntwo/same\nthree/source")
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.dest / "three/source/go.mod").write_text("github.com/one/same github.com/two/same\n")
        subprocess.run(["python3", SCRIPTS / "build_cross_repo_map.py", "--repos-root", self.dest,
                        "--repo-list-file", self.dest / ".repo-list.txt"], env=self.env, check=True)
        edges = json.loads((self.dest / "_dependency_map/edges.json").read_text())["edges"]
        self.assertEqual({e["target"] for e in edges}, {"one/same", "two/same"})

    def test_success_without_checkout_is_not_proof(self):
        self.assertNotEqual(self.sync("one/empty", "empty").returncode, 0)
        self.assertEqual((self.dest / ".repo-list.txt").read_text(), "")

    def test_partial_and_failed_fetch(self):
        self.assertEqual(self.sync("one/ok").returncode, 0)
        self.assertNotEqual(self.sync("one/ok\none/bad", "clone").returncode, 0)
        self.assertEqual((self.dest / ".repo-list.txt").read_text(), "one/ok\n")
        self.assertNotEqual(self.sync("one/ok", "fetch").returncode, 0)
        self.assertEqual((self.dest / ".repo-list.txt").read_text(), "")

    def test_mismatched_flat_origin_and_bad_paths(self):
        old = self.dest / "shared/.git"
        old.mkdir(parents=True)
        (old / "origin").write_text("git@github.com:other/shared.git")
        self.assertNotEqual(self.sync("one/shared").returncode, 0)
        self.assertNotIn("set-url", self.log.read_text())
        self.assertNotIn("fetch", self.log.read_text())
        self.assertNotEqual(self.sync("../unsafe").returncode, 0)
