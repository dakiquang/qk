import contextlib
import fcntl
import gc
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import qk_run  # noqa: E402


def run(cwd, *args):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def result(**fields):
    payload = {"status": "done", "summary": "ok", "files": [], "evidence": [], "findings": []}
    payload.update(fields)
    return f"work\n```qk-result\n{json.dumps(payload)}\n```\n"


PLAN = "# Add greeting\n\n```qk-verify\ntest -f greeting.txt\n```\n"


def planned(text=PLAN):
    return f"<<<QK-PLAN\n{text}QK-PLAN>>>\n" + result()


FAILED_EVAL = {"case": "csv-export", "criteria": [{"name": "b", "passed": False}]}

class Agent:
    """Scripted fake runtime: each stage name maps to a behaviour."""

    def __init__(self, **behaviour):
        self.behaviour = behaviour
        self.calls = []

    def __call__(self, spec, prompt, cwd, write, timeout, extra_dirs, **_):
        if "Independent read-only review" in prompt:
            stage = "review"
        elif "qk-plan" in prompt:
            stage = "plan"
        elif "Fix only the problems" in prompt:
            stage = "fix"
        else:
            stage = "cook"
        self.calls.append((stage, spec, write))
        action = self.behaviour.get(stage, "default")
        if callable(action):
            out = action(Path(cwd), Path(extra_dirs[0]))
            return out if isinstance(out, tuple) else (out, None)
        if stage == "plan":
            return planned(), None
        if stage in ("cook", "fix"):
            (Path(cwd) / "greeting.txt").write_text("hello\n")
        return result(), None


class RepoLocalGitEnvTest(unittest.TestCase):
    """From inside a git hook, GIT_DIR and friends point at the outer repository; child commands must use their cwd."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.repos = {}
        for name in ("a", "b"):
            repo = self.repos[name] = root / name
            run(root, "git", "init", "-q", str(repo))
            run(repo, "git", "-c", "user.email=t@example.invalid", "-c", "user.name=t",
                "commit", "-q", "--allow-empty", "-m", "commit " + name)
        outer = self.repos["b"] / ".git"
        environment = mock.patch.dict(os.environ, {"GIT_DIR": str(outer), "GIT_INDEX_FILE": str(outer / "index"),
                                                   "GIT_SSH_COMMAND": "ssh -o BatchMode=yes"})
        environment.start()
        self.addCleanup(environment.stop)

    def test_each_entry_point_drops_the_outer_repository(self):
        scripts = str(Path(qk_run.__file__).parent)
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
            self.addCleanup(sys.path.remove, scripts)
        import qk  # noqa: E402
        import qk_eval  # noqa: E402
        for main in (qk.main, qk_run.main, qk_eval.main):
            os.environ["GIT_DIR"] = str(self.repos["b"] / ".git")
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                main(["--help"])
            # assertNotIn would print the whole environment, secrets included, on failure.
            self.assertFalse("GIT_DIR" in os.environ, main.__module__)
            self.assertEqual(os.environ["GIT_SSH_COMMAND"], "ssh -o BatchMode=yes")

    def test_git_and_verification_act_on_their_cwd_after_the_drop(self):
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            qk_run.main(["--help"])
        a = self.repos["a"]
        self.assertEqual(Path(qk_run.sh(["git", "rev-parse", "--absolute-git-dir"], a).stdout.strip()).resolve(),
                         (a / ".git").resolve())
        shell = subprocess.run("git log -1 --format=%s", shell=True, cwd=str(a), capture_output=True, text=True)
        self.assertEqual(shell.stdout.strip(), "commit a")


class SlugTest(unittest.TestCase):
    def test_vietnamese_letters_survive_without_diacritics(self):
        cases = {
            "Thêm nút xuất CSV cho báo cáo đơn hàng": "them-nut-xuat-csv-cho-bao-cao-don-hang",
            "Đăng nhập bằng Google": "dang-nhap-bang-google",
            "Sửa lỗi ĐĂNG KÝ": "sua-loi-dang-ky",
            "Add CSV export": "add-csv-export",
            "!!!": "task",
            "導出": "task",
        }
        for text, slug in cases.items():
            self.assertEqual(qk_run.slugify(text), slug, text)


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        from unittest import mock
        environment = mock.patch.dict(os.environ, {"QK_STATE_DIR": str(root / "ledger")})
        environment.start()
        self.addCleanup(environment.stop)
        self.remote = root / "remote.git"
        run(root, "git", "init", "-q", "--bare", "-b", "main", str(self.remote))
        seed = self.seed = root / "seed"
        run(root, "git", "clone", "-q", str(self.remote), str(seed))
        self.identity(seed)
        (seed / "README").write_text("seed\n")
        run(seed, "git", "add", "README")
        run(seed, "git", "commit", "-q", "-m", "seed")
        run(seed, "git", "push", "-q", "origin", "HEAD:main")
        self.repo = root / "repo"
        run(root, "git", "clone", "-q", str(self.remote), str(self.repo))
        self.identity(self.repo)
        os.environ["QK_RUN_STATE_DIR"] = str(root / "state")
        os.environ["GIT_AUTHOR_NAME"] = os.environ["GIT_COMMITTER_NAME"] = "qk test"
        os.environ["GIT_AUTHOR_EMAIL"] = os.environ["GIT_COMMITTER_EMAIL"] = "qk@example.invalid"
        self.gh_calls = []
        self.originals = (qk_run.call_agent, qk_run.gh, qk_run.check_identity)
        qk_run.gh = self.fake_gh

    def tearDown(self):
        qk_run.call_agent, qk_run.gh, qk_run.check_identity = self.originals
        self.tmp.cleanup()

    @staticmethod
    def identity(repo):
        run(repo, "git", "config", "user.name", "qk test")
        run(repo, "git", "config", "user.email", "qk@example.invalid")

    def fake_gh(self, cwd, *args, check=True):
        self.gh_calls.append(args)
        if args == ("api", "user", "--jq", ".login"):
            return "active-user"
        if args[:2] == ("api", "repos/example/repo"):
            return "true"
        if args[:2] == ("pr", "create"):
            return "https://github.com/example/repo/pull/7"
        return ""

    def cli(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()):
            return qk_run.main(list(argv))

    def start(self, agent, **kwargs):
        qk_run.call_agent = agent
        self.cli("start", "add a greeting file", "--repo", str(self.repo), *kwargs.get("extra", []))
        return self.latest()

    def latest(self):
        runs = sorted(Path(os.environ["QK_RUN_STATE_DIR"]).iterdir())
        return json.loads((runs[-1] / "state.json").read_text())

    def remote_branches(self):
        return run(self.repo, "git", "ls-remote", "--heads", "origin")

    def push_history(self, *subjects):
        for subject in subjects:
            run(self.seed, "git", "commit", "--allow-empty", "-q", "-m", subject)
        run(self.seed, "git", "push", "-q", "origin", "HEAD:main")

    def push_merged(self, *subjects):
        for n, subject in enumerate(subjects, 1):
            run(self.seed, "git", "checkout", "-q", "-b", f"topic-{n}")
            run(self.seed, "git", "commit", "--allow-empty", "-q", "-m", subject)
            run(self.seed, "git", "checkout", "-q", "-")
            run(self.seed, "git", "merge", "-q", "--no-ff", "--no-edit",
                "-m", f"Merge pull request #{n} from example/topic-{n}", f"topic-{n}")
        run(self.seed, "git", "push", "-q", "origin", "HEAD:main")

    def published_titles(self):
        state = self.latest()
        self.assertEqual(state["stage"], "done")
        commit = run(Path(state["worktree"]), "git", "log", "-1", "--format=%B")
        creates = [c for c in self.gh_calls if c[:2] == ("pr", "create")]
        self.assertEqual(len(creates), 1)
        return commit, creates[0][creates[0].index("--title") + 1]

    def test_full_run_stops_at_plan_then_opens_one_pr(self):
        state = self.start(Agent())
        self.assertEqual(state["stage"], "awaiting_approval")
        self.assertNotIn("qk/", self.remote_branches())
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "done")
        self.assertEqual(state["pr_url"], "https://github.com/example/repo/pull/7")
        self.assertEqual(state["diff_stat"], {"files": ["greeting.txt"], "added": 1, "deleted": 0})
        import qk_ledger
        data = [record["data"] for record in qk_ledger.records() if record["kind"] == "run"][-1]
        self.assertEqual(data["changed_files"], ["greeting.txt"])
        self.assertEqual((data["lines_added"], data["lines_deleted"]), (1, 0))
        self.assertEqual(data["task"], "add a greeting file")
        self.assertIn(state["branch"], self.remote_branches())
        log = run(Path(state["worktree"]), "git", "log", "-1", "--format=%B")
        self.assertEqual(log.strip(), "Add greeting")
        self.assertEqual(run(self.repo, "git", "status", "--porcelain"), "")
        creates = [c for c in self.gh_calls if c[:2] == ("pr", "create")]
        self.assertEqual(len(creates), 1)
        self.assertNotIn("--draft", creates[0])
        self.assertEqual(creates[0][creates[0].index("--title") + 1], "Add greeting")

    def test_diff_stat_counts_binary_and_uses_latest_review(self):
        def cook(cwd, state_dir):
            (cwd / "greeting.txt").write_text("hello\n")
            (cwd / "image.bin").write_bytes(b"\0binary")
            (cwd / "README").write_text("new\nlines\n")
            return result()

        def fix(cwd, state_dir):
            (cwd / "greeting.txt").write_text("hello\nfixed\n")
            return result()

        reviews = iter([
            result(findings=[{"severity": "important", "file": "greeting.txt", "line": 1,
                              "claim": "needs fix", "fix": "fix it"}]),
            result(),
        ])
        agent = Agent(cook=cook, fix=fix, review=lambda cwd, state_dir: next(reviews))
        state = self.start(agent)
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "done")
        self.assertEqual(state["diff_stat"], {
            "files": ["README", "greeting.txt", "image.bin"], "added": 4, "deleted": 1})
        self.assertEqual([call[0] for call in agent.calls].count("review"), 2)

    def test_diff_stat_keeps_both_sides_of_a_rename(self):
        (self.seed / "auth.py").write_text("token = 1\n")
        run(self.seed, "git", "add", "auth.py")
        run(self.seed, "git", "commit", "-q", "-m", "auth")
        run(self.seed, "git", "push", "-q", "origin", "HEAD:main")
        run(self.repo, "git", "pull", "-q", "origin", "main")

        def cook(cwd, state_dir):
            run(cwd, "git", "mv", "auth.py", "helper.py")
            return result()

        state = self.start(Agent(cook=cook))
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "done")
        self.assertTrue({"auth.py", "helper.py"} <= set(state["diff_stat"]["files"]))

    def test_approve_later_freezes_plan_without_running_agent(self):
        import hashlib
        agent = Agent()
        state = self.start(agent)
        self.assertEqual(self.cli("approve", state["id"], "--later"), 0)
        queued = qk_run.load(state["id"])
        self.assertEqual(queued["stage"], "queued")
        self.assertIsInstance(queued["queued_at"], float)
        self.assertEqual(queued["verify"], ["test -f greeting.txt"])
        self.assertEqual((qk_run.run_dir(state["id"]) / "approved-plan.md").read_text(), PLAN)
        self.assertEqual(queued["approved_plan_sha"], hashlib.sha256(PLAN.encode()).hexdigest())
        self.assertEqual([call[0] for call in agent.calls], ["plan"])
        with self.assertRaises(SystemExit):
            self.cli("resume", state["id"])

    def test_approve_later_checks_stage_and_edited_verify_block(self):
        agent = Agent()
        state = self.start(agent)
        plan = qk_run.run_dir(state["id"]) / "plan.md"
        plan.write_text("# No commands\n```qk-verify\n\n```\n")
        with self.assertRaises(SystemExit):
            self.cli("approve", state["id"], "--later")
        self.assertEqual(qk_run.load(state["id"])["stage"], "awaiting_approval")
        self.assertFalse((plan.parent / "approved-plan.md").exists())
        plan.write_text(PLAN)
        self.cli("approve", state["id"], "--later")
        with self.assertRaises(SystemExit):
            self.cli("approve", state["id"], "--later")
        self.assertEqual([call[0] for call in agent.calls], ["plan"])

    def test_advance_holds_run_lock_and_refuses_a_second_process(self):
        import fcntl
        from unittest import mock
        state = {"id": "locked", "stage": "verifying"}
        qk_run.save(state)
        lock_path = qk_run.run_dir("locked") / "run.lock"
        seen = []

        def probe(current):
            with lock_path.open("r") as other:
                try:
                    fcntl.flock(other, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    seen.append("free")
                except BlockingIOError:
                    seen.append("held")
            return "done"

        with mock.patch.dict(qk_run.STAGES, verifying=probe):
            self.assertEqual(qk_run.advance(state), 0)
        self.assertEqual((seen, qk_run.load("locked")["stage"]), (["held"], "done"))
        with lock_path.open("r") as other:
            fcntl.flock(other, fcntl.LOCK_SH | fcntl.LOCK_NB)  # released once advance returns

        state = {"id": "probed", "stage": "verifying"}
        qk_run.save(state)
        probe = (qk_run.run_dir("probed") / "run.lock").open("a")
        fcntl.flock(probe, fcntl.LOCK_SH | fcntl.LOCK_NB)  # a `qk brief` probe at the moment the runner starts
        import threading
        threading.Timer(0.2, probe.close).start()
        with mock.patch.dict(qk_run.STAGES, verifying=lambda current: "done"):
            self.assertEqual(qk_run.advance(state), 0)
        self.assertEqual(qk_run.load("probed")["stage"], "done")

        state = {"id": "moved", "stage": "verifying"}
        qk_run.save(state)
        held = (qk_run.run_dir("moved") / "run.lock").open("a")
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)  # another runner, which finishes the stage meanwhile

        def finish():
            qk_run.save(dict(state, stage="done"))
            held.close()

        threading.Timer(0.2, finish).start()
        with mock.patch.dict(qk_run.STAGES, verifying=lambda current: self.fail("stale copy repeated a stage")), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(qk_run.advance(state), 1)
        self.assertIn("changed while waiting for run.lock", errors.getvalue())
        self.assertEqual(qk_run.load("moved")["stage"], "done")

        state = {"id": "busy", "stage": "verifying"}
        qk_run.save(state)
        with (qk_run.run_dir("busy") / "run.lock").open("a") as held, \
                mock.patch.object(qk_run, "RUN_LOCK_WAIT_SECONDS", 0.2), \
                mock.patch.dict(qk_run.STAGES, verifying=lambda current: self.fail("stage ran under a held lock")), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(qk_run.advance(state), 1)
        self.assertIn("another process is running busy", errors.getvalue())
        self.assertEqual(qk_run.load("busy")["stage"], "verifying")

    def test_drain_runs_queued_in_timestamp_order_and_creates_both_prs(self):
        from unittest import mock
        order = []

        def cook(cwd, state_dir):
            order.append(state_dir.name)
            (cwd / "greeting.txt").write_text("hello\n")
            return result()

        agent = Agent(cook=cook)
        first = self.start(agent)
        self.cli("approve", first["id"], "--later")
        # Discover the second run by its planning turn, independent of random id order.
        agent.behaviour["plan"] = lambda cwd, state_dir: (order.append(state_dir.name) or planned())
        self.start(agent)
        second_id = order.pop()
        self.cli("approve", second_id, "--later")
        for run_id, timestamp in ((first["id"], 20.0), (second_id, 10.0)):
            state = qk_run.load(run_id)
            state["queued_at"] = timestamp
            qk_run.save(state)
        with mock.patch.object(qk_run, "notify") as notification:
            self.assertEqual(self.cli("drain"), 0)
        notification.assert_not_called()
        self.assertEqual(order, [second_id, first["id"]])
        for run_id in order:
            self.assertEqual(qk_run.load(run_id)["stage"], "done")
        self.assertEqual(len([c for c in self.gh_calls if c[:2] == ("pr", "create")]), 2)

    def test_drain_skips_unapproved_aborted_and_invalid_states(self):
        agent = Agent()
        unapproved = self.start(agent)
        self.cli("approve", unapproved["id"], "--later")
        self.cli("abort", unapproved["id"])
        aborted_id = unapproved["id"]
        self.start(agent)
        root = qk_run.state_root()
        for name, content in (("invalid", "{bad"), ("not-object", "[]"),
                              ("bad-time", '{"id":"bad-time","stage":"queued","queued_at":"bad"}')):
            (root / name).mkdir()
            (root / name / "state.json").write_text(content)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(qk_run.main(["drain"]), 0)
        self.assertIn("Nothing is queued", output.getvalue())
        self.assertEqual(qk_run.load(aborted_id)["stage"], "aborted")
        self.assertEqual([c[0] for c in agent.calls], ["plan", "plan"])
        self.assertFalse([c for c in self.gh_calls if c[:2] == ("pr", "create")])

    def test_drain_rescans_for_runs_queued_and_aborted_while_running(self):
        from unittest import mock
        for run_id, timestamp in (("first", 1.0), ("abort-me", 2.0)):
            qk_run.save({"id": run_id, "stage": "queued", "queued_at": timestamp})
        order = []

        def advance(state):
            order.append(state["id"])
            if state["id"] == "first":
                self.cli("abort", "abort-me")
                qk_run.save({"id": "new", "stage": "queued", "queued_at": 3.0})
            state["stage"] = "done"
            qk_run.save(state)
            return 0

        with mock.patch.object(qk_run, "advance", side_effect=advance):
            self.assertEqual(self.cli("drain"), 0)
        self.assertEqual(order, ["first", "new"])

    def test_next_queued_breaks_timestamp_ties_by_id(self):
        for run_id in ("b", "a"):
            qk_run.save({"id": run_id, "stage": "queued", "queued_at": 1.0})
        state, count = qk_run.next_queued()
        self.assertEqual(state["id"], "a")
        self.assertEqual(count, 2)

    def test_drain_until_leaves_second_run_queued(self):
        from unittest import mock
        agent = Agent()
        first = self.start(agent)
        self.cli("approve", first["id"], "--later")
        ids = []
        agent.behaviour["plan"] = lambda cwd, state_dir: (ids.append(state_dir.name) or planned())
        self.start(agent)
        second_id = ids[0]
        self.cli("approve", second_id, "--later")
        for run_id, timestamp in ((first["id"], 1.0), (second_id, 2.0)):
            state = qk_run.load(run_id)
            state["queued_at"] = timestamp
            qk_run.save(state)
        with mock.patch.object(qk_run, "datetime") as clock, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            clock.now.side_effect = [datetime(2026, 11, 18, 6), datetime(2026, 11, 18, 6, 59),
                                     datetime(2026, 11, 18, 7)]
            self.assertEqual(qk_run.main(["drain", "--until", "07:00"]), 0)
        self.assertEqual(qk_run.load(first["id"])["stage"], "done")
        self.assertEqual(qk_run.load(second_id)["stage"], "queued")
        self.assertIn("1 queued runs left", output.getvalue())
        self.assertIn("1 done, 0 blocked, 1 left queued", output.getvalue())

    def test_drain_deadline(self):
        cases = [(datetime(2026, 11, 18, 6), datetime(2026, 11, 18, 7)),
                 (datetime(2026, 11, 18, 22), datetime(2026, 11, 19, 7)),
                 (datetime(2026, 11, 18, 7), datetime(2026, 11, 19, 7))]
        for now, expected in cases:
            self.assertEqual(qk_run.drain_deadline("07:00", now), expected)
        for value in ("7:00", "24:00", "07:60", "07:00:00", "noon", "07:00\n"):
            with self.assertRaises(ValueError):
                qk_run.drain_deadline(value, cases[0][0])

    def test_drain_lock_refuses_second_drain_and_invalid_until_precedes_lock(self):
        agent = Agent()
        state = self.start(agent)
        self.cli("approve", state["id"], "--later")
        with (qk_run.state_root() / "drain.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(SystemExit) as caught:
                self.cli("drain")
            self.assertIn("another drain", str(caught.exception.code))
            with self.assertRaises(SystemExit) as caught:
                self.cli("drain", "--until", "bad")
            self.assertIn("HH:MM", str(caught.exception.code))
        self.assertEqual(qk_run.load(state["id"])["stage"], "queued")
        self.assertEqual([c[0] for c in agent.calls], ["plan"])
        self.assertEqual(self.cli("drain"), 0)

    def queue_runs(self, agent, count):
        """Start and queue `count` runs; returns their ids in queue order."""
        ids = []
        agent.behaviour["plan"] = lambda cwd, state_dir: (ids.append(state_dir.name) or planned())
        qk_run.call_agent = agent
        for n in range(count):
            self.cli("start", "add a greeting file", "--repo", str(self.repo))
            self.cli("approve", ids[-1], "--later")
            state = qk_run.load(ids[-1])
            state["queued_at"] = float(n + 1)
            qk_run.save(state)
        return ids

    def drain_events(self):
        """The one drain session log and its events, each line checked for its timestamp."""
        logs = sorted(qk_run.state_root().glob("drain-*.log"))
        self.assertEqual(len(logs), 1)
        lines = logs[0].read_text(encoding="utf-8").splitlines()
        for line in lines:
            self.assertRegex(line, r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] ")
        return logs[0], [line[22:] for line in lines]

    def run_start(self, run_id):
        return f"run {run_id} start (queued) at implementing; log {qk_run.run_dir(run_id) / 'run.log'}"

    def test_drain_session_log_records_start_runs_and_end(self):
        ids = self.queue_runs(Agent(), 2)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(qk_run.main(["drain"]), 0)
        path, events = self.drain_events()
        self.assertIn(f"Drain log: {path}\n", output.getvalue())
        self.assertEqual(events, [
            f"drain start: until none, wait-limits off, notify off, queued 2: {ids[0]} {ids[1]}",
            self.run_start(ids[0]), f"run {ids[0]} end: done",
            self.run_start(ids[1]), f"run {ids[1]} end: done",
            "drain end (queue empty): Drain: 2 done, 0 blocked, 0 left queued."])

    def test_drain_end_line_written_when_interrupted(self):
        ids = self.queue_runs(Agent(), 1)
        with mock.patch.object(qk_run, "advance", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.cli("drain")
        _, events = self.drain_events()
        self.assertIn(self.run_start(ids[0]), events)
        self.assertEqual(events[-1], "drain end (error): KeyboardInterrupt")

    def test_second_drain_losing_the_lock_writes_nothing_to_the_log(self):
        qk_run.save({"id": "first", "stage": "queued", "queued_at": 1.0})
        seen = []

        def logs():
            return {path: path.read_text(encoding="utf-8") for path in qk_run.state_root().glob("drain-*.log")}

        def advance(state):
            before = logs()
            try:
                self.cli("drain")
            except SystemExit as refused:
                seen.append(str(refused.code))
            seen.append(logs() == before)
            state["stage"] = "done"
            qk_run.save(state)
            return 0

        with mock.patch.object(qk_run, "advance", side_effect=advance):
            self.assertEqual(self.cli("drain"), 0)
        self.assertEqual(len(seen), 2)
        self.assertIn("another drain", seen[0])
        self.assertTrue(seen[1])
        _, events = self.drain_events()
        self.assertEqual(sum(event.startswith("drain start") for event in events), 1)
        self.assertEqual(sum(event.startswith("drain end") for event in events), 1)

    def test_drain_started_in_the_same_second_gets_its_own_log(self):
        fixed = qk_run.state_root() / "drain-20261127-060000.log"
        with mock.patch.object(qk_run, "drain_log_path", return_value=fixed):
            for _ in range(2):
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(qk_run.main(["drain"]), 0)
        second = fixed.with_name("drain-20261127-060000-2.log")
        self.assertIn(f"Drain log: {second}\n", output.getvalue())
        for path in (fixed, second):
            events = [line[22:] for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(sum(event.startswith("drain start") for event in events), 1, path)
            self.assertEqual(sum(event.startswith("drain end") for event in events), 1, path)

    def test_drain_log_that_cannot_be_opened_stops_before_any_agent(self):
        agent = Agent()
        ids = self.queue_runs(agent, 1)
        unwritable = qk_run.state_root() / "drain-unwritable.log"
        unwritable.mkdir()
        with mock.patch.object(qk_run, "drain_log_path", return_value=unwritable), \
                self.assertRaises(SystemExit) as caught:
            self.cli("drain")
        self.assertIn("cannot open the drain log", str(caught.exception.code))
        self.assertEqual([call[0] for call in agent.calls], ["plan"])
        self.assertEqual(qk_run.load(ids[0])["stage"], "queued")
        self.assertEqual(self.cli("drain"), 0)  # drain.lock was released
        self.assertEqual(qk_run.load(ids[0])["stage"], "done")

    def test_drain_identity_failure_blocks_at_implementing_and_next_run_runs(self):
        cooked = []

        def cook(cwd, state_dir):
            cooked.append(state_dir.name)
            (cwd / "greeting.txt").write_text("hello\n")
            return result()

        ids = self.queue_runs(Agent(cook=cook), 2)
        report = ("Active gh account | night-user\nPush permission | false\n"
                  "The active account does not have push permission.")
        qk_run.check_identity = lambda repo, gh_call=None, git_call=None: \
            (False, report) if ids[0] in str(repo) else (True, "ok")
        self.assertEqual(self.cli("drain"), 1)
        first, second = (qk_run.load(run_id) for run_id in ids)
        self.assertEqual((first["stage"], first["blocked_at"], first["reason"]), ("blocked", "implementing", report))
        self.assertEqual(cooked, [ids[1]])
        self.assertEqual(run(Path(first["worktree"]), "git", "status", "--porcelain"), "")
        self.assertEqual(second["stage"], "done")
        _, events = self.drain_events()
        self.assertIn(f"run {ids[0]} end: blocked at implementing: Active gh account | night-user "
                      "Push permission | false The active account does not have push permission.", events)

    def test_drain_log_never_contains_environment_tokens(self):
        canary = "qk-drain-canary-value"
        ids = self.queue_runs(Agent(), 1)
        with mock.patch.dict(os.environ, {"GH_TOKEN": canary, "QK_TEST_CANARY": canary}):
            self.assertEqual(self.cli("drain"), 0)
        self.assertEqual(qk_run.load(ids[0])["stage"], "done")
        path, _ = self.drain_events()
        text = path.read_text(encoding="utf-8")
        for absent in (canary, "qk-result", "Work only inside"):
            self.assertNotIn(absent, text)

    def test_drain_log_keeps_agent_reported_reason_out(self):
        canary = "qk-drain-agent-reason-canary"
        ids = self.queue_runs(Agent(cook=lambda cwd, state_dir: result(status="blocked", reason=canary)), 1)
        self.assertEqual(self.cli("drain"), 1)
        state = qk_run.load(ids[0])
        self.assertEqual((state["stage"], state["blocked_at"]), ("blocked", "implementing"))
        self.assertIn(canary, state["reason"])
        self.assertIn(canary, (qk_run.run_dir(ids[0]) / "run.log").read_text(encoding="utf-8"))
        path, events = self.drain_events()
        self.assertNotIn(canary, path.read_text(encoding="utf-8"))
        self.assertIn(f"run {ids[0]} end: blocked at implementing: agent reported blocked", events)

    def test_drain_blocked_exit_and_optional_notifications(self):
        from unittest import mock
        for enabled in (False, True):
            ids = []
            agent = Agent(plan=lambda cwd, state_dir: (ids.append(state_dir.name) or planned()),
                          cook=lambda cwd, state_dir: "missing result")
            qk_run.call_agent = agent
            self.cli("start", "add a greeting file", "--repo", str(self.repo))
            state = qk_run.load(ids[0])
            self.cli("approve", state["id"], "--later")
            with mock.patch.object(qk_run, "notify") as notification:
                self.assertEqual(self.cli("drain", *(["--notify"] if enabled else [])), 1)
            self.assertEqual(qk_run.load(state["id"])["stage"], "blocked")
            if enabled:
                self.assertEqual(notification.call_count, 2)
                self.assertIn(state["id"], notification.call_args_list[0].args[0])
                self.assertIn("qk-result", notification.call_args_list[0].args[0])
                self.assertEqual(notification.call_args_list[1].args[0],
                                 "Drain: 0 done, 1 blocked, 0 left queued.")
            else:
                notification.assert_not_called()

    def test_drain_blocks_a_crashing_run_and_continues(self):
        ids = []
        agent = Agent(plan=lambda cwd, state_dir: (ids.append(state_dir.name) or planned()))
        qk_run.call_agent = agent
        for _ in range(2):
            self.cli("start", "add a greeting file", "--repo", str(self.repo))
            self.cli("approve", ids[-1], "--later")
        crashes = [subprocess.TimeoutExpired("git push", 600)]
        original = qk_run.call_agent

        def flaky(*args, **kwargs):
            if crashes:
                raise crashes.pop()
            return original(*args, **kwargs)

        qk_run.call_agent = flaky
        self.assertEqual(self.cli("drain"), 1)
        first, second = (qk_run.load(run_id) for run_id in ids)
        self.assertEqual(first["stage"], "blocked")
        self.assertIn("TimeoutExpired", first["reason"])
        self.assertEqual(second["stage"], "done")

    def test_drain_continues_when_recording_a_block_cannot_snapshot_the_tree(self):
        from unittest import mock
        ids = []
        qk_run.call_agent = Agent(plan=lambda cwd, state_dir: (ids.append(state_dir.name) or planned()))
        for _ in range(2):
            self.cli("start", "add a greeting file", "--repo", str(self.repo))
            self.cli("approve", ids[-1], "--later")
        verifying, snapshot = qk_run.verifying, qk_run.tree_snapshot
        failures = {"stage": 1, "snapshot": 1}

        def flaky_verifying(state):
            if failures["stage"]:
                failures["stage"] = 0
                raise subprocess.TimeoutExpired("git add", 600)
            return verifying(state)

        def flaky_snapshot(worktree):
            if not failures["stage"] and failures["snapshot"]:
                failures["snapshot"] = 0
                raise subprocess.TimeoutExpired("git add", 600)
            return snapshot(worktree)

        with mock.patch.dict(qk_run.STAGES, verifying=flaky_verifying), \
                mock.patch.object(qk_run, "tree_snapshot", flaky_snapshot):
            self.assertEqual(self.cli("drain"), 1)
        first, second = (qk_run.load(run_id) for run_id in ids)
        self.assertEqual(first["stage"], "blocked")
        self.assertEqual(first["blocked_at"], "verifying")
        self.assertNotIn("blocked_tree", first)
        self.assertEqual(second["stage"], "done")

    def test_notify_escapes_message_and_warns_on_failure(self):
        from unittest import mock
        with mock.patch.object(qk_run.subprocess, "run") as command:
            qk_run.notify('a "quote" and \\ path')
        self.assertEqual(command.call_args.args[0],
                         ["osascript", "-e", 'display notification "a \\"quote\\" and \\\\ path" with title "qk-run"'])
        for error in (FileNotFoundError("osascript"), subprocess.CalledProcessError(1, "osascript")):
            with mock.patch.object(qk_run.subprocess, "run", side_effect=error), \
                    contextlib.redirect_stderr(io.StringIO()) as warnings:
                qk_run.notify("summary")
            self.assertIn("notification warning", warnings.getvalue())

    def limited_run(self, reviews):
        """Start and queue a run whose review turns follow `reviews`: a reset time, or None for no time named."""
        ids = []

        def review(cwd, state_dir):
            if reviews:
                reset = reviews.pop(0)
                raise qk_run.Limited("claude: exited 1: You've hit your 5-hour limit",
                                     {"runtime": "claude", "reset_at": reset and reset.isoformat(),
                                      "message": "You've hit your 5-hour limit"})
            return result()

        qk_run.call_agent = Agent(plan=lambda cwd, state_dir: (ids.append(state_dir.name) or planned()),
                                  review=review)
        self.cli("start", "add a greeting file", "--repo", str(self.repo))
        self.cli("approve", ids[-1], "--later")
        return ids[-1]

    def drain(self, *argv):
        from unittest import mock
        with mock.patch.object(qk_run, "wait_until") as wait, mock.patch.object(qk_run, "notify") as notice, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            status = qk_run.main(["drain", "--notify", *argv])
        return status, [call.args[0] for call in wait.call_args_list], \
            [call.args[0] for call in notice.call_args_list], output.getvalue()

    def test_limited_run_records_the_limit_and_resume_clears_it(self):
        reset = (datetime.now() + timedelta(hours=1)).replace(microsecond=0).astimezone()
        run_id = self.limited_run([reset])
        self.cli("drain", "--no-wait-limits")
        state = qk_run.load(run_id)
        self.assertEqual((state["stage"], state["blocked_at"]), ("blocked", "reviewing"))
        self.assertEqual(state["limited"], {"runtime": "claude", "reset_at": reset.isoformat()})
        self.assertEqual(self.cli("resume", run_id), 0)
        self.assertNotIn("limited", qk_run.load(run_id))
        self.assertEqual(qk_run.load(run_id)["stage"], "done")

    def test_drain_waits_for_the_reset_and_resumes_only_limited_queued_runs(self):
        qk_run.save({"id": "other", "stage": "blocked", "blocked_at": "reviewing", "reason": "tests failed",
                     "queued_at": 1.0})  # blocked for another reason: left for a person
        reset = (datetime.now() + timedelta(hours=1)).replace(second=0, microsecond=0)
        qk_run.save({"id": "by-hand", "stage": "blocked", "blocked_at": "reviewing",  # never queued: left alone
                     "limited": {"runtime": "claude", "reset_at": reset.isoformat()}})
        run_id = self.limited_run([reset])
        status, waits, notices, output = self.drain("--wait-limits")
        self.assertEqual(status, 0)
        self.assertEqual(waits, [reset + qk_run.LIMIT_GRACE])
        self.assertEqual(qk_run.load(run_id)["stage"], "done")
        self.assertNotIn("limited", qk_run.load(run_id))
        untouched = qk_run.load("other")
        self.assertEqual((untouched["stage"], untouched["reason"], untouched["ledger_revision"]),
                         ("blocked", "tests failed", 1))
        self.assertEqual(qk_run.load("by-hand")["stage"], "blocked")
        self.assertIn(f"claude limited; 1 runs waiting until {reset + qk_run.LIMIT_GRACE:%H:%M}.", notices)
        self.assertIn("Retrying 1 runs stopped by a usage limit.", notices)
        self.assertNotIn(run_id + " blocked", " ".join(notices))
        self.assertIn("Drain: 1 done, 0 blocked, 0 left queued.", output)

    def test_drain_gives_up_when_the_limit_resets_after_until(self):
        now = datetime.now()
        until = (now + timedelta(hours=1)).strftime("%H:%M")
        run_id = self.limited_run([now + timedelta(hours=3)])
        status, waits, notices, output = self.drain("--until", until)
        self.assertEqual((status, waits), (1, []))
        state = qk_run.load(run_id)
        self.assertEqual((state["stage"], state["limited"]["runtime"]), ("blocked", "claude"))
        self.assertIn(f"Gave up: claude limit resets after the {until} deadline; 1 limited runs left for "
                      "qk-run resume.", notices)
        self.assertIn("Drain: 0 done, 1 blocked (1 by a usage limit), 0 left queued.", output)

    def test_drain_stops_retrying_at_the_deadline(self):
        from unittest import mock
        past = datetime.now() - timedelta(minutes=10)
        ids, limited = [], []

        class Clock(datetime):
            shift = timedelta(0)

            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz) + cls.shift

        def review(cwd, state_dir):
            if state_dir.name not in limited:
                limited.append(state_dir.name)
                raise qk_run.Limited("limited", {"runtime": "claude", "reset_at": past.isoformat(), "message": ""})
            Clock.shift = timedelta(hours=3)  # the first resumed run works past the deadline
            return result()

        qk_run.call_agent = Agent(plan=lambda cwd, state_dir: (ids.append(state_dir.name) or planned()),
                                  review=review)
        for _ in range(2):
            self.cli("start", "add a greeting file", "--repo", str(self.repo))
            self.cli("approve", ids[-1], "--later")
        until = (datetime.now() + timedelta(hours=1)).strftime("%H:%M")
        with mock.patch.object(qk_run, "datetime", Clock):
            status, waits, notices, output = self.drain("--until", until)
        self.assertEqual((status, waits), (1, []))
        first, second = (qk_run.load(run_id) for run_id in ids)
        self.assertEqual((first["stage"], second["stage"], second["limited"]["runtime"]),
                         ("done", "blocked", "claude"))
        self.assertIn("Deadline reached; runs stopped by a usage limit are left for qk-run resume.", notices)

    def test_limit_of_ignores_replies_that_only_mention_limits(self):
        for text in ("Added a rate limit to the API; tests fail", "the usage limit field is missing"):
            self.assertIsNone(qk_run.limit_of("codex", text))

    def test_drain_runs_a_run_queued_while_it_waits_first(self):
        from unittest import mock
        reset = (datetime.now() + timedelta(hours=1)).replace(second=0, microsecond=0)
        first = self.limited_run([reset])
        queued = []

        def wait(moment):
            if queued:
                return True
            self.cli("start", "add a greeting file", "--repo", str(self.repo))
            queued.extend(path.parent.name for path in qk_run.state_root().glob("*/state.json")
                          if json.loads(path.read_text())["stage"] == "awaiting_approval")
            self.cli("approve", queued[0], "--later")
            return False

        with mock.patch.object(qk_run, "wait_until", side_effect=wait), mock.patch.object(qk_run, "notify"), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(qk_run.main(["drain", "--wait-limits"]), 0)
        self.assertEqual([qk_run.load(run_id)["stage"] for run_id in (first, queued[0])], ["done", "done"])
        self.assertIn("Drain: 2 done, 0 blocked, 0 left queued.", output.getvalue())

    def test_wait_until_returns_early_when_a_run_is_queued(self):
        from unittest import mock
        self.assertTrue(qk_run.wait_until(datetime.now() - timedelta(seconds=1)))
        qk_run.save({"id": "late", "stage": "queued", "queued_at": 1.0})
        with mock.patch.object(qk_run.time, "sleep") as sleep:
            self.assertFalse(qk_run.wait_until(datetime.now() + timedelta(hours=5)))
        self.assertEqual(sleep.call_count, 1)

    def test_drain_counts_limited_runs_left_from_an_earlier_drain(self):
        now = datetime.now()
        qk_run.save({"id": "earlier", "stage": "blocked", "blocked_at": "reviewing", "queued_at": 1.0,
                     "limited": {"runtime": "claude", "reset_at": (now + timedelta(hours=3)).isoformat()}})
        status, waits, notices, output = self.drain("--until", (now + timedelta(hours=1)).strftime("%H:%M"))
        self.assertEqual((status, waits), (1, []))
        self.assertNotIn("Nothing is queued", output)
        self.assertIn("Drain: 0 done, 1 blocked (1 by a usage limit), 0 left queued.", output)

    def test_drain_retries_a_limit_without_reset_time_a_few_times(self):
        run_id = self.limited_run([None] * 5)
        status, waits, notices, _ = self.drain("--wait-limits")
        self.assertEqual((status, len(waits)), (1, qk_run.LIMIT_TRIES))
        self.assertEqual(waits[1] - waits[0], qk_run.LIMIT_RETRY_GAP)  # spaced, not a tight loop
        self.assertIn(f"Gave up on {run_id}: still limited after {qk_run.LIMIT_TRIES} tries.", notices)
        self.assertEqual(qk_run.load(run_id)["stage"], "blocked")

    def test_limit_of_reads_the_runtimes_messages(self):
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            zone = ZoneInfo("Asia/Saigon")
        except ZoneInfoNotFoundError:  # a zone database without the old name: limit_of reads local time instead
            zone = None
        at = datetime(2026, 11, 23, 22, 3, tzinfo=zone) if zone else datetime(2026, 11, 23, 22, 3).astimezone()
        cases = [
            ("claude: exited 1: You've hit your 5-hour limit \u00b7 resets 11:50pm (Asia/Saigon)",
             at.replace(hour=23, minute=50)),
            ("You've hit your session limit \u00b7 resets 10am (Asia/Saigon)", at.replace(day=24, hour=10, minute=0)),
            ("You've hit your 5-hour limit \u00b7 resets 9:30pm (Asia/Saigon)", at.replace(day=24, hour=21, minute=30)),
            ("You've hit your monthly spend limit \u00b7 raise it at claude.ai/settings/usage", None),
        ]
        for text, reset in cases:
            with self.subTest(text=text):
                limit = qk_run.limit_of("claude", text, at)
                self.assertEqual((limit["runtime"], limit["reset_at"]),
                                 ("claude", reset and reset.isoformat(timespec="seconds")))
        evening = datetime(2026, 11, 23, 22, 3).astimezone()
        codex = ("You’ve hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro) or try again "
                 "at 6:52 PM.")
        self.assertEqual(qk_run.limit_of("codex", codex, evening)["reset_at"],
                         evening.replace(day=24, hour=18, minute=52, second=0).isoformat())
        dated = "You've hit your usage limit... try again at Nov 21st, 2026 1:41 AM."
        self.assertEqual(qk_run.limit_of("codex", dated, evening)["reset_at"],
                         evening.replace(day=21, hour=1, minute=41, second=0).isoformat())
        self.assertIsNone(qk_run.limit_of("claude", "tests failed: 3 errors", evening))

    def test_ledger_failure_does_not_change_published_run(self):
        from unittest import mock
        invalid_directory = Path(self.tmp.name) / "not-a-directory"
        invalid_directory.write_text("keep this file")
        with mock.patch.dict(os.environ, {"QK_STATE_DIR": str(invalid_directory)}), \
                contextlib.redirect_stderr(io.StringIO()) as warnings:
            state = self.start(Agent())
            self.assertEqual(self.cli("approve", state["id"]), 0)
        state = self.latest()
        self.assertEqual(state["stage"], "done")
        self.assertEqual(state["pr_url"], "https://github.com/example/repo/pull/7")
        self.assertIn("ledger warning", warnings.getvalue())
        self.assertIn("ledger warning", (qk_run.run_dir(state["id"]) / "run.log").read_text())
        self.assertEqual(invalid_directory.read_text(), "keep this file")

    def test_turns_in_the_same_second_keep_separate_records(self):
        from unittest import mock
        finding = {"severity": "blocker", "file": "greeting.txt", "line": 1, "claim": "x", "fix": "y"}
        agent = Agent(review=lambda cwd, state_dir: result(findings=[finding]))
        with mock.patch.object(qk_run.time, "time", return_value=1_800_000_000.0):
            state = self.start(agent)
            self.cli("approve", state["id"])
        outs = list(qk_run.run_dir(state["id"]).glob("*.out.md"))
        self.assertEqual([c[0] for c in agent.calls].count("review"), 2)
        self.assertEqual(len(outs), len(agent.calls), sorted(p.name for p in outs))

    def test_conventional_history_types_commit_and_pr_title(self):
        self.push_history("feat: a", "fix(x): b", "docs!: c")
        state = self.start(Agent())
        self.cli("approve", state["id"])
        self.assertEqual(self.published_titles(), ("feat: add greeting", "feat: add greeting"))

    def test_only_the_last_20_subjects_decide_the_convention(self):
        self.push_history(*[f"feat: old {i}" for i in range(15)], *[f"Plain {i}" for i in range(11)],
                          *[f"fix: new {i}" for i in range(9)])
        state = self.start(Agent())
        self.cli("approve", state["id"])
        self.assertEqual(self.published_titles(), ("Add greeting", "Add greeting"))

    def test_merge_commits_do_not_count_toward_the_convention(self):
        self.push_merged("feat: a", "fix: b", "docs: c")
        state = self.start(Agent())
        self.cli("approve", state["id"])
        self.assertEqual(self.published_titles(), ("feat: add greeting", "feat: add greeting"))

    def test_conventional_title_rules(self):
        half = ["feat: x"] * 10 + ["plain"] * 10
        most = ["feat: x"] * 11 + ["plain"] * 9
        self.assertEqual(qk_run.conventional_title("Add greeting", half), "Add greeting")
        self.assertEqual(qk_run.conventional_title("Add greeting", most), "feat: add greeting")
        cases = {"Fix crash on resume": "fix: fix crash on resume",
                 "Document runner": "docs: document runner",
                 "A greeting": "feat: a greeting",
                 "README badges": "feat: README badges",
                 "CI cache for tests": "feat: CI cache for tests",
                 "E2E runner tests": "feat: E2E runner tests",
                 "fix(runner): keep title": "fix(runner): keep title"}
        for title, expected in cases.items():
            self.assertEqual(qk_run.conventional_title(title, most), expected, title)
        self.assertEqual(qk_run.conventional_title("Add greeting", []), "Add greeting")
        self.assertLessEqual(len(qk_run.conventional_title("Add " + "x" * 68, most)), 72)
        move = "Move blocked-card paragraph above terminal heading"  # the first overnight PR was typed feat
        for files, expected in (({"docs/en/overnight.md", "docs/vi/overnight.md"}, "docs: "),
                                ({"README.md", "CHANGELOG.md", "doc/guide.rst"}, "docs: "),
                                ({"docs/en/overnight.md", "scripts/qk.py"}, "feat: "),
                                ({"requirements.txt"}, "feat: "), (set(), "feat: "),
                                ({"lib/docs/generator.py"}, "feat: "), ({"docs/conf.py"}, "docs: ")):
            with self.subTest(files=sorted(files)):
                self.assertEqual(qk_run.conventional_title(move, most, files), expected + "move" + move[4:])
        self.assertEqual(qk_run.conventional_title("Fix typo in guide", most, {"docs/guide.md"}),
                         "fix: fix typo in guide")  # a named type still wins

    def test_titles_cut_at_word_boundary_and_drop_foreign_prefix(self):
        half = ["feat: x"] * 10 + ["plain"] * 10
        most = ["feat: x"] * 11 + ["plain"] * 9
        regression = "waf-upgrade-check: `versions` and `diff` commands (project plan step 3)"
        self.assertEqual(qk_run.conventional_title(regression, most),
                         "feat: `versions` and `diff` commands (project plan step 3)")
        self.assertEqual(qk_run.conventional_title(regression, half), regression)
        self.assertLessEqual(len(regression), 72)
        full = "feat: add " + "word " * 20
        typed = qk_run.conventional_title("Add " + "word " * 20, most)
        self.assertLessEqual(len(typed), 72)
        self.assertTrue(typed.endswith("word"), typed)
        self.assertTrue(full.startswith(typed), typed)
        long_title = "Stream agent progress and stop timed-out agents cleanly in the runner loop"
        self.assertGreater(len(long_title), 72)
        clipped = qk_run.clip_title(long_title)
        self.assertLessEqual(len(clipped), 72)
        self.assertEqual(long_title[len(clipped)], " ")
        self.assertTrue(long_title.startswith(clipped))

    def test_long_foreign_prefix_is_dropped_before_clipping(self):
        most = ["feat: a", "fix: b", "docs: c"]
        title = "some-very-long-project-name-prefix: Add streaming of agent progress to the runner loop"
        self.assertGreater(len(title), 72)
        self.push_history(*most)
        plan = f"# {title}\n\n```qk-verify\ntest -f greeting.txt\n```\n"
        state = self.start(Agent(plan=lambda cwd, state_dir: planned(plan)))
        self.cli("approve", state["id"])
        expected = "feat: add streaming of agent progress to the runner loop"
        self.assertEqual(self.published_titles(), (expected, expected))

    def test_verification_artifacts_are_not_committed(self):
        def plan(cwd, state_dir):
            return planned("# Add greeting\n\n```qk-verify\nmkdir -p cache && touch cache/a.tmp && test -f greeting.txt\n```\n")
        state = self.start(Agent(plan=plan))
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "done")
        files = run(Path(state["worktree"]), "git", "show", "--name-only", "--format=", "HEAD").split()
        self.assertEqual(files, ["greeting.txt"])

    def test_verification_editing_tracked_files_blocks(self):
        def plan(cwd, state_dir):
            return planned("# Add greeting\n\n```qk-verify\necho changed >> README\n```\n")
        state = self.start(Agent(plan=plan))
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "blocked")
        self.assertIn("modified the worktree", state["reason"])

    def test_verification_deleting_a_new_file_blocks(self):
        def plan(cwd, state_dir):
            return planned("# Add greeting\n\n```qk-verify\nrm greeting.txt\n```\n")
        state = self.start(Agent(plan=plan))
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "blocked")
        self.assertIn("modified the worktree", state["reason"])
        self.cli("resume", state["id"])
        self.assertEqual(self.latest()["stage"], "blocked")
        self.assertNotIn(state["branch"], self.remote_branches())

    def test_persistent_verification_failure_blocks_after_one_fix_without_publishing(self):
        def cook(cwd, state_dir):
            (cwd / "other.txt").write_text("wrong\n")
            return result()
        agent = Agent(cook=cook, fix=cook)
        state = self.start(agent)
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "blocked")
        self.assertEqual(state["blocked_at"], "verifying")
        self.assertEqual(state["fix_rounds"], 1)
        self.assertEqual([c[0] for c in agent.calls].count("fix"), 1)
        self.assertNotIn(state["branch"], self.remote_branches())
        self.assertFalse(self.gh_calls[1:])

    def test_one_failed_verification_is_fixed_then_published(self):
        def cook(cwd, state_dir):
            (cwd / "other.txt").write_text("wip\n")
            return result()
        state = self.start(Agent(cook=cook))
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "done")
        self.assertEqual(state["fix_rounds"], 1)

    def test_agent_commit_is_blocked(self):
        def cook(cwd, state_dir):
            (cwd / "greeting.txt").write_text("hello\n")
            run(cwd, "git", "add", "-A")
            run(cwd, "git", "commit", "-q", "-m", "sneaky")
            return result()
        state = self.start(Agent(cook=cook))
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "blocked")
        self.assertIn("HEAD", state["reason"])
        self.assertNotIn(state["branch"], self.remote_branches())

    def test_resume_after_agent_commit_stays_blocked(self):
        def cook(cwd, state_dir):
            (cwd / "greeting.txt").write_text("hello\n")
            run(cwd, "git", "add", "-A")
            run(cwd, "git", "commit", "-q", "-m", "sneaky")
            (cwd / "extra.txt").write_text("more\n")
            return result()
        state = self.start(Agent(cook=cook))
        self.cli("approve", state["id"])
        self.cli("resume", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "blocked")
        self.assertIn("HEAD", state["reason"])
        self.assertNotIn(state["branch"], self.remote_branches())

    def test_agent_commit_before_failing_is_still_reported(self):
        def cook(cwd, state_dir):
            (cwd / "greeting.txt").write_text("hello\n")
            run(cwd, "git", "add", "-A")
            run(cwd, "git", "commit", "-q", "-m", "sneaky")
            raise qk_run.Blocked("omp exited 1: crashed")
        state = self.start(Agent(cook=cook))
        self.cli("approve", state["id"])
        self.assertIn("HEAD", self.latest()["reason"])

    def test_agent_branch_switch_at_same_commit_is_blocked(self):
        def cook(cwd, state_dir):
            run(cwd, "git", "switch", "-q", "-c", "elsewhere")
            (cwd / "greeting.txt").write_text("hello\n")
            return result()
        state = self.start(Agent(cook=cook))
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "blocked")
        self.assertIn("elsewhere", state["reason"])

    def test_agent_commit_in_clean_primary_checkout_is_blocked(self):
        def cook(cwd, state_dir):
            (self.repo / "touched.txt").write_text("x\n")
            run(self.repo, "git", "add", "-A")
            run(self.repo, "git", "commit", "-q", "-m", "agent wrote here")
            (cwd / "greeting.txt").write_text("hello\n")
            return result()
        state = self.start(Agent(cook=cook))
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "blocked")
        self.assertIn("primary checkout", state["reason"])

    def test_review_finding_triggers_single_fix(self):
        reviews = iter([
            result(findings=[{"severity": "important", "file": "greeting.txt", "line": 1, "claim": "x", "fix": "y"}]),
            result(),
        ])
        agent = Agent(review=lambda cwd, state_dir: next(reviews))
        state = self.start(agent)
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "done")
        self.assertEqual([c[0] for c in agent.calls].count("fix"), 1)
        review_writes = [c[2] for c in agent.calls if c[0] == "review"]
        self.assertEqual(review_writes, [False, False])

    def test_second_review_with_serious_finding_blocks_without_publishing(self):
        finding = {"severity": "blocker", "file": "greeting.txt", "line": 1, "claim": "x", "fix": "y"}
        agent = Agent(review=lambda cwd, state_dir: result(findings=[finding]))
        state = self.start(agent)
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "blocked")
        self.assertEqual(state["blocked_at"], "reviewing")
        self.assertEqual(state["fix_rounds"], 1)
        self.assertNotIn(state["branch"], self.remote_branches())

    def test_finding_paths_and_severity_are_normalised(self):
        reviews = iter([
            result(findings=[{"severity": "Important", "file": "./greeting.txt", "line": 1, "claim": "x", "fix": "y"}]),
            result(),
        ])
        agent = Agent(review=lambda cwd, state_dir: next(reviews))
        state = self.start(agent)
        self.cli("approve", state["id"])
        self.assertEqual([c[0] for c in agent.calls].count("fix"), 1)
        body = (Path(os.environ["QK_RUN_STATE_DIR"]) / state["id"] / "pr-body.md").read_text()
        self.assertIn("[important] greeting.txt:1 x", body)

    def test_finding_outside_diff_does_not_trigger_fix(self):
        review = lambda cwd, state_dir: result(findings=[{"severity": "blocker", "file": "README", "line": 1}])
        agent = Agent(review=review)
        state = self.start(agent)
        self.cli("approve", state["id"])
        self.assertEqual(self.latest()["stage"], "done")
        self.assertNotIn("fix", [c[0] for c in agent.calls])

    def test_every_agent_stage_is_told_to_run_commands_in_the_foreground(self):
        reviews = iter([
            result(findings=[{"severity": "important", "file": "greeting.txt", "line": 1,
                              "claim": "needs fix", "fix": "fix it"}]),
            result(),
        ])
        agent = Agent(review=lambda cwd, state_dir: next(reviews))
        prompts = []

        def recording(spec, prompt, *args, **kwargs):
            prompts.append(prompt)
            return agent(spec, prompt, *args, **kwargs)
        state = self.start(recording)
        self.cli("approve", state["id"])
        self.assertEqual(self.latest()["stage"], "done")
        self.assertEqual([call[0] for call in agent.calls], ["plan", "cook", "review", "fix", "review"])
        foreground = "run every command in the foreground and wait for it to finish"
        no_decisions = "Never merge pull requests or record decisions (no `gh pr merge`, `qk decide` or `qk brief`)"
        for stage, prompt in zip([call[0] for call in agent.calls], prompts):
            with self.subTest(stage=stage):
                self.assertIn(foreground, prompt)
                self.assertIn(no_decisions, prompt)

    def test_review_prompt_text_is_pinned_and_used_by_the_runner(self):
        pinned = """Independent read-only review. Do not edit files and do not run commands that write.
Repository: /w. Approved plan: /r/approved-plan.md. Full diff: /r/review.diff.
Check correctness, security, regressions, scope versus the plan, and missing tests. Re-read every line you cite.
Read files only; do not call MCP or other external tools.
Review by defect class: when you find a problem, name its class and search the whole diff for every other
instance of that class in this same pass, and report each instance as its own finding.
Severity: blocker = data loss, a security hole, or the change does not do what the plan requires;
important = a wrong result, or a crash or unhandled error on input the code accepts from outside (files, APIs,
users, other tools), or a missing check or test the plan requires; nit = style, wording, or a minor gap.
Report only verified problems introduced by this diff. Put them in "findings" as
{"severity": "blocker|important|nit", "class": "...", "file": "<repo-relative path>", "line": N, "claim": "...",
"fix": "..."}.
Use status "done" when the review itself completed, even if there are findings.
This is one non-interactive turn that ends with your reply: run every command in the foreground and wait for it to finish; do not start background jobs or say you will report later.
Never merge pull requests or record decisions (no `gh pr merge`, `qk decide` or `qk brief`): a person makes those.
End your reply with exactly one fenced block:
```qk-result
{"status": "done|blocked|needs_input", "summary": "...", "files": [], "evidence": [], "reason": "", "findings": []}
```
Use "blocked" or "needs_input" with a reason instead of guessing. Respond in the user's language."""
        self.assertEqual(qk_run.review_prompt(Path("/w"), Path("/r/approved-plan.md"), Path("/r/review.diff")), pinned)
        prompts, agent = [], Agent()

        def recording(spec, prompt, *args, **kwargs):
            prompts.append(prompt)
            return agent(spec, prompt, *args, **kwargs)
        state = self.start(recording)
        self.cli("approve", state["id"])
        state = self.latest()
        directory = Path(os.environ["QK_RUN_STATE_DIR"]) / state["id"]
        expected = qk_run.review_prompt(Path(state["worktree"]), directory / "approved-plan.md", directory / "review.diff")
        self.assertEqual([p for p in prompts if p.startswith("Independent read-only review")], [expected])

    @staticmethod
    def active_lesson(scope, rule):
        ledger = qk_run.qk_ledger
        evidence = [ledger.append(kind, FAILED_EVAL if kind == "eval" else {})["id"] for kind in ("eval", "finding")]
        proposal = ledger.append("lesson", {"status": "proposed", "class": "test", "rule": rule, "scope": scope,
                                            "evidence": evidence, "case": "csv-export", "measured": []},
                                 source="model")
        measured = dict(proposal, id=proposal["id"] + "m", data=dict(proposal["data"], measured=[{"at": qk_run.qk_ledger.datetime.now(qk_run.qk_ledger.timezone.utc).isoformat(), "helps": True}]))
        with ledger.store_path().open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(measured) + "\n")
        ledger.append("lesson", {"lesson_id": proposal["id"], "status": "active"}, source="user")
        return proposal["id"]

    def test_lessons_flag_adds_stage_scoped_lessons_and_records_their_ids(self):
        lessons = {stage: self.active_lesson([f"stage:{stage}", "repo:repo"], f"{stage} rule.")
                   for stage in ("plan", "impl", "review")}
        self.active_lesson(["stage:review", "repo:other"], "other repo rule.")
        prompts, agent = [], Agent()

        def recording(spec, prompt, *args, **kwargs):
            prompts.append(prompt)
            return agent(spec, prompt, *args, **kwargs)
        state = self.start(recording, extra=["--lessons"])
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "done")
        self.assertEqual(state["lessons_used"], {stage: [lesson] for stage, lesson in lessons.items()})
        directory = Path(os.environ["QK_RUN_STATE_DIR"]) / state["id"]
        block = qk_run.qk_ledger.lessons_block([(lessons["review"], "review rule.")])
        expected = qk_run.review_prompt(Path(state["worktree"]), directory / "approved-plan.md",
                                        directory / "review.diff", block)
        self.assertEqual([p for p in prompts if p.startswith("Independent read-only review")], [expected])
        plan, impl = prompts[0], prompts[1]
        self.assertIn("- plan rule.\n", plan)
        self.assertIn("- impl rule.\n", impl)
        self.assertNotIn("other repo rule.", "".join(prompts))
        self.assertEqual(sum("Verified lessons" in p for p in prompts), 3)

    def test_repeated_stage_turns_keep_every_lesson_id_used(self):
        from unittest import mock
        state = {"lessons": True, "repo": "/tmp/repo"}
        selections = iter([[("a", "rule a.")], [], [("b", "rule b."), ("a", "rule a.")]])
        with mock.patch.object(qk_run.qk_ledger, "lessons_for", lambda stage, repo: next(selections)):
            for _ in range(3):
                qk_run.stage_lessons(state, "impl")
        self.assertEqual(state["lessons_used"], {"impl": ["a", "b"]})

    def test_without_lessons_flag_prompts_ignore_active_lessons(self):
        for stage in ("plan", "impl", "review"):
            self.active_lesson([f"stage:{stage}"], f"{stage} rule.")
        prompts, agent = [], Agent()

        def recording(spec, prompt, *args, **kwargs):
            prompts.append(prompt)
            return agent(spec, prompt, *args, **kwargs)
        state = self.start(recording)
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertNotIn("lessons_used", state)
        self.assertFalse(any("Verified lessons" in p for p in prompts))

    def test_reviewer_editing_files_is_blocked(self):
        def review(cwd, state_dir):
            (cwd / "greeting.txt").write_text("changed by reviewer\n")
            return result()
        state = self.start(Agent(review=review))
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "blocked")
        self.assertIn("read-only agent", state["reason"])

    def test_resume_after_reviewer_edit_stays_blocked(self):
        def review(cwd, state_dir):
            (cwd / "greeting.txt").write_text("changed by reviewer\n")
            return result()
        state = self.start(Agent(review=review))
        self.cli("approve", state["id"])
        (Path(self.latest()["worktree"]) / "notes.txt").write_text("hand fix\n")
        self.cli("resume", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "blocked")
        self.assertIn("read-only stage expects", state["reason"])
        self.assertNotIn(state["branch"], self.remote_branches())

    def test_resume_after_hand_fix_verifies_and_publishes(self):
        finding = {"severity": "blocker", "file": "greeting.txt", "line": 1, "claim": "x", "fix": "y"}
        serious = {"on": True}
        agent = Agent(review=lambda cwd, state_dir: result(findings=[finding] if serious["on"] else []))
        state = self.start(agent)
        self.cli("approve", state["id"])
        blocked = self.latest()
        self.assertEqual(blocked["blocked_at"], "reviewing")
        worktree = Path(blocked["worktree"])
        (worktree / "greeting.txt").write_text("hello, fixed by hand\n")
        (worktree / "notes.txt").write_text("why\n")
        serious["on"] = False
        self.cli("resume", state["id"])
        self.assertEqual(self.latest()["stage"], "done")
        self.assertEqual([c[0] for c in agent.calls].count("fix"), 1)
        run_log = (qk_run.run_dir(state["id"]) / "run.log").read_text()
        recorded = run_log.index("manual changes recorded: greeting.txt, notes.txt")
        self.assertIn("$ test -f greeting.txt", run_log[recorded:])
        files = run(worktree, "git", "show", "--name-only", "--format=", "HEAD").split()
        self.assertEqual(sorted(files), ["greeting.txt", "notes.txt"])

    def test_agent_usage_is_stored_per_stage(self):
        usage = {"input": 100, "cached": 40, "output": 7}
        state = self.start(Agent(review=lambda cwd, state_dir: (result(), dict(usage))))
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "done")
        self.assertEqual(state["usage"], {"reviewing": [{"spec": "codex:", **usage}]})

    def test_read_only_mcp_is_refused_when_codex_runs_a_read_only_stage(self):
        qk_run.call_agent = Agent()
        for roles in ([], ["--impl", "codex:", "--review", "claude:"]):
            with self.assertRaises(SystemExit) as caught:
                self.cli("start", "task", "--repo", str(self.repo), "--read-only-mcp", "aws-mcp", *roles)
            self.assertIn("not supported for codex", str(caught.exception.code))
        with self.assertRaises(SystemExit) as caught:
            self.cli("start", "task", "--repo", str(self.repo), "--read-only-mcp", "",
                     "--review", "omp:openai-codex/gpt-6.1-sol")
        self.assertIn("needs a server name", str(caught.exception.code))
        state = self.start(Agent(), extra=["--read-only-mcp", "aws-mcp", "--review", "omp:openai-codex/gpt-6.1-sol"])
        self.assertEqual(state["stage"], "awaiting_approval")
        self.assertEqual(state["read_only_mcp"], ["aws-mcp"])

    def test_plan_without_verify_block_cannot_be_approved(self):
        def plan(cwd, state_dir):
            return planned("# No checks\n")
        state = self.start(Agent(plan=plan))
        self.assertEqual(state["stage"], "blocked")
        self.assertIn("qk-verify", state["reason"])

    def test_planner_editing_repo_is_blocked(self):
        def plan(cwd, state_dir):
            (cwd / "notes.txt").write_text("scratch\n")
            return planned()
        state = self.start(Agent(plan=plan))
        self.assertEqual(state["stage"], "blocked")
        self.assertEqual(state["blocked_at"], "planning")

    def test_missing_result_block_blocks(self):
        state = self.start(Agent(plan=lambda cwd, state_dir: "I am done!"))
        self.assertEqual(state["stage"], "blocked")
        self.assertIn("qk-result", state["reason"])

    def test_dirty_primary_checkout_is_refused_without_stash(self):
        (self.repo / "local.txt").write_text("user work\n")
        state = self.start(Agent())
        self.assertEqual(state["stage"], "blocked")
        self.assertEqual(state["blocked_at"], "preflight")
        self.assertTrue((self.repo / "local.txt").is_file())
        self.assertEqual(run(self.repo, "git", "stash", "list"), "")

    def test_identity_failure_blocks_before_worktree(self):
        run(self.repo, "git", "remote", "set-url", "origin", "git@github.com:example/repo.git")

        def denied_gh(cwd, *args, check=True):
            if args[:2] == ("api", "repos/example/repo"):
                return "false"
            if args[:2] == ("auth", "status"):
                return "Logged in to github.com account active-user\nLogged in to github.com account other-user"
            return self.fake_gh(cwd, *args, check=check)

        qk_run.gh = denied_gh
        state = self.start(Agent())
        self.assertEqual(state["stage"], "blocked")
        self.assertEqual(state["blocked_at"], "preflight")
        self.assertIn("Push permission | false", state["reason"])
        self.assertIn("other-user", state["reason"])
        self.assertNotIn("worktree", state)
        self.assertEqual(run(self.repo, "git", "worktree", "list", "--porcelain").count("worktree "), 1)

    def test_identity_failure_at_publishing_prevents_push(self):
        checks = []

        def changing_identity(repo, gh_call=None, git_call=None):
            checks.append(Path(repo))
            return (True, "checks passed") if len(checks) < 3 else (False, "publishing identity denied")

        qk_run.check_identity = changing_identity
        state = self.start(Agent())
        self.cli("approve", state["id"])
        blocked = self.latest()
        self.assertEqual(blocked["stage"], "blocked")
        self.assertEqual(blocked["blocked_at"], "publishing")
        self.assertEqual(blocked["reason"], "publishing identity denied")
        worktree = Path(blocked["worktree"]).resolve()
        self.assertEqual([path.resolve() for path in checks], [self.repo.resolve(), worktree, worktree])
        self.assertNotIn(blocked["branch"], self.remote_branches())

    def test_approve_now_checks_identity_before_implementing(self):
        agent = Agent()
        state = self.start(agent)
        report = "Active gh account | night-user\nPush permission | false"
        qk_run.check_identity = lambda repo, gh_call=None, git_call=None: (False, report)
        self.assertEqual(self.cli("approve", state["id"]), 1)
        blocked = qk_run.load(state["id"])
        self.assertEqual((blocked["stage"], blocked["blocked_at"], blocked["reason"]),
                         ("blocked", "implementing", report))
        self.assertEqual([call[0] for call in agent.calls], ["plan"])
        qk_run.check_identity = lambda repo, gh_call=None, git_call=None: (True, "ok")
        self.assertEqual(self.cli("resume", state["id"]), 0)
        self.assertEqual(qk_run.load(state["id"])["stage"], "done")
        self.assertEqual([call[0] for call in agent.calls].count("cook"), 1)

    def test_passing_identity_check_changes_nothing(self):
        events, checked = [], []

        def passing(repo, gh_call=None, git_call=None):
            events.append("identity")
            checked.append(Path(repo).resolve())
            return True, "ok"

        def cook(cwd, state_dir):
            events.append("cook")
            (cwd / "greeting.txt").write_text("hello\n")
            return result()

        agent = Agent(cook=cook)
        state = self.start(agent)
        qk_run.check_identity = passing
        self.assertEqual(self.cli("approve", state["id"]), 0)
        done = qk_run.load(state["id"])
        self.assertEqual(done["stage"], "done")
        self.assertEqual(events, ["identity", "cook", "identity"])
        self.assertEqual(checked, [Path(done["worktree"]).resolve()] * 2)
        self.assertEqual([call[0] for call in agent.calls], ["plan", "cook", "review"])
        self.assertEqual(len([c for c in self.gh_calls if c[:2] == ("pr", "create")]), 1)

    def test_hidden_repository_blocks_with_identity_report(self):
        run(self.repo, "git", "remote", "set-url", "origin", "git@github.com:example/repo.git")

        def hidden_gh(cwd, *args, check=True):
            if args[:2] == ("api", "repos/example/repo"):
                raise qk_run.Blocked("gh api repos/example/repo failed (1): gh: Not Found (HTTP 404)")
            if args[:2] == ("auth", "status"):
                return "Logged in to github.com account active-user\nLogged in to github.com account other-user"
            return self.fake_gh(cwd, *args, check=check)

        qk_run.gh = hidden_gh
        state = self.start(Agent())
        self.assertEqual(state["stage"], "blocked")
        self.assertIn("not visible to the active account", state["reason"])
        self.assertIn("other-user", state["reason"])
        self.assertNotIn("worktree", state)

    def test_same_model_family_is_rejected(self):
        qk_run.call_agent = Agent()
        with self.assertRaises(SystemExit):
            self.cli("start", "task", "--repo", str(self.repo), "--impl", "claude:opus",
                     "--review", "omp:anthropic/claude-opus-5-5")

    def test_family_check_fails_closed(self):
        for spec in ("omp:", "omp:mystery-model"):
            with self.assertRaises(SystemExit):
                qk_run.family(spec)
        self.assertEqual(qk_run.family("omp:opus"), qk_run.family("claude:"))
        self.assertEqual(qk_run.family("omp:openai-codex/gpt-6.1-sol"), qk_run.family("codex:"))
        self.assertEqual(qk_run.family("omp:google-antigravity/claude-sonnet-4-6"), "anthropic")
        self.assertNotEqual(qk_run.family(qk_run.DEFAULT_IMPL), qk_run.family(qk_run.DEFAULT_REVIEW))
        self.assertEqual(qk_run.family("codex:openrouter/anthropic/claude-sonnet-x"), "anthropic")

    def test_fixer_updating_the_plan_status_still_publishes(self):
        def cook(cwd, state_dir):
            (cwd / "other.txt").write_text("wip\n")
            return result()

        def fix(cwd, state_dir):
            (cwd / "greeting.txt").write_text("hello\n")
            plan = state_dir / "plan.md"
            plan.write_text(plan.read_text().replace("# Add greeting", "# Add greeting (done)"))
            return result()
        state = self.start(Agent(cook=cook, fix=fix))
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "done")
        self.assertEqual(state["fix_rounds"], 1)

    def test_existing_branch_is_refused(self):
        original = qk_run.secrets.token_hex
        qk_run.secrets.token_hex = lambda n: "abc123"
        try:
            run(self.repo, "git", "branch", "qk/add-a-greeting-file-abc123")
            state = self.start(Agent())
        finally:
            qk_run.secrets.token_hex = original
        self.assertEqual(state["stage"], "blocked")
        self.assertEqual(state["blocked_at"], "preflight")
        self.assertIn("already exists", state["reason"])

    def test_approve_uses_the_edited_plan_and_freezes_it(self):
        def cook(cwd, state_dir):
            (cwd / "greeting.txt").write_text("hello\n")
            (state_dir / "plan.md").write_text("# Rewritten by agent\n")
            return result()
        state = self.start(Agent(cook=cook))
        plan = Path(os.environ["QK_RUN_STATE_DIR"]) / state["id"] / "plan.md"
        plan.write_text("# Add greeting\n\n```qk-verify\ntest -f greeting.txt\ntest -f README\n```\n")
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "done")
        self.assertEqual(state["verify"], ["test -f greeting.txt", "test -f README"])
        body = (plan.parent / "pr-body.md").read_text()
        self.assertIn("test -f README", body)
        self.assertNotIn("Rewritten by agent", body)

    def test_editing_the_approved_plan_blocks(self):
        def cook(cwd, state_dir):
            (cwd / "greeting.txt").write_text("hello\n")
            (state_dir / "approved-plan.md").write_text("# Widened scope\n")
            return result()
        state = self.start(Agent(cook=cook))
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["stage"], "blocked")
        self.assertIn("approved-plan.md", state["reason"])

    def test_existing_pr_is_reused(self):
        def gh_with_pr(cwd, *args, check=True):
            self.gh_calls.append(args)
            if args[:2] == ("pr", "list"):
                return "https://github.com/example/repo/pull/3"
            return ""
        qk_run.gh = gh_with_pr
        state = self.start(Agent())
        self.cli("approve", state["id"])
        state = self.latest()
        self.assertEqual(state["pr_url"], "https://github.com/example/repo/pull/3")
        self.assertFalse([c for c in self.gh_calls if c[:2] == ("pr", "create")])

    def test_resume_after_push_does_not_recommit_or_repush(self):
        state = self.start(Agent())
        calls = {"n": 0}

        def flaky_gh(cwd, *args, check=True):
            if args[:2] == ("pr", "create"):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise qk_run.Blocked("network down")
            return self.fake_gh(cwd, *args)
        qk_run.gh = flaky_gh
        self.cli("approve", state["id"])
        blocked = self.latest()
        self.assertEqual(blocked["stage"], "blocked")
        self.assertEqual(blocked["blocked_at"], "publishing")
        qk_run.check_identity = lambda *args, **kwargs: self.fail("identity rechecked after push")
        self.cli("resume", state["id"])
        done = self.latest()
        self.assertEqual(done["stage"], "done")
        self.assertEqual(done["commit"], blocked["commit"])
        count = run(Path(done["worktree"]), "git", "rev-list", "--count", f"{done['base_sha']}..HEAD")
        self.assertEqual(count, "1")

    def test_revise_replans_with_feedback(self):
        agent = Agent()
        state = self.start(agent)
        self.cli("revise", state["id"], "keep it smaller")
        self.assertEqual(self.latest()["stage"], "awaiting_approval")
        self.assertEqual([c[0] for c in agent.calls], ["plan", "plan"])
        self.assertEqual([c[2] for c in agent.calls], [False, False])


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "agent-streams"


class AgentStreamTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.originals = (qk_run.agent_command, qk_run.HEARTBEAT_SECONDS, qk_run.KILL_GRACE_SECONDS)
        self.progress = []

    def tearDown(self):
        qk_run.agent_command, qk_run.HEARTBEAT_SECONDS, qk_run.KILL_GRACE_SECONDS = self.originals
        self.tmp.cleanup()

    def fake_agent(self, script, *args):
        qk_run.agent_command = (lambda spec, write, cwd, extra_dirs, read_only_mcp=(), claude_skills=None:
                                ([sys.executable, "-c", script, *args], None, None))

    def call(self, timeout=30, spec="omp:anthropic/x", write=True, read_only_mcp=(), prompt="prompt"):
        return qk_run.call_agent(spec, prompt, self.dir, write, timeout, [self.dir],
                                 events=self.dir / "events.jsonl", progress=self.progress.append,
                                 read_only_mcp=read_only_mcp)

    def test_agent_turn_closes_pipes_on_all_exit_paths(self):
        done = (FIXTURES / "omp.jsonl").read_text(encoding="utf-8").splitlines()[3]
        cases = (("success", f"print({done!r}, flush=True)", True, None),
                 ("timeout", "import time; time.sleep(60)", True, "timed out"),
                 ("mcp", f"import time; print({MCP_WRITE!r}, flush=True); time.sleep(60)", False,
                  "read-only stage called mcp"),
                 ("failure", "import sys; print('diagnostic', file=sys.stderr); sys.exit(7)", True,
                  "exited 7: diagnostic"))
        for name, script, write, expected in cases:
            with self.subTest(name=name):
                self.fake_agent(script)
                unraisable = []
                with warnings.catch_warnings(), mock.patch.object(sys, "unraisablehook", unraisable.append):
                    warnings.simplefilter("error", ResourceWarning)
                    if expected:
                        with self.assertRaises(qk_run.Blocked) as caught:
                            self.call(timeout=1, write=write)
                        self.assertIn(expected, str(caught.exception))
                        del caught
                    else:
                        self.assertEqual(self.call(timeout=1, write=write)[0], "DONE")
                    gc.collect()
                self.assertEqual(unraisable, [])

    def test_agent_turn_closes_stdin_when_the_agent_exits_before_reading_the_prompt(self):
        self.fake_agent("import sys; sys.exit(7)")
        unraisable = []
        with warnings.catch_warnings(), mock.patch.object(sys, "unraisablehook", unraisable.append):
            warnings.simplefilter("error", ResourceWarning)
            with self.assertRaises(qk_run.Blocked) as caught:
                self.call(prompt="x" * 300000)  # larger than a pipe buffer, so writing it fails
            self.assertIn("exited 7", str(caught.exception))
            del caught
            gc.collect()
        self.assertEqual(unraisable, [])

    def test_pipe_cleanup_is_bounded_when_descendant_keeps_stderr_open(self):
        self.fake_agent("import subprocess, sys\n"
                        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(5)'], "
                        "stdout=subprocess.DEVNULL)\n"
                        "print('diagnostic', file=sys.stderr, flush=True)\n"
                        "sys.exit(7)\n")
        started = time.monotonic()
        with mock.patch.object(qk_run, "STDERR_DRAIN_SECONDS", 0.1):
            with self.assertRaises(qk_run.Blocked) as caught:
                self.call()
        self.assertIn("exited 7: diagnostic", str(caught.exception))
        self.assertLess(time.monotonic() - started, 3)  # the descendant holds stderr for 5s

    def test_event_parsers_match_captured_streams(self):
        expected = {"claude": ["read /work/a.txt", "run ls"],
                    "codex": ["run /bin/zsh -lc 'cat a.txt'", "run /bin/zsh -lc 'cat a.txt' -> exit 0"],
                    "omp": ["read a.txt", "run ls"]}
        for runtime, displays in expected.items():
            shown, final = [], None
            for line in (FIXTURES / f"{runtime}.jsonl").read_text(encoding="utf-8").splitlines():
                display, text = qk_run.EVENT_PARSERS[runtime](json.loads(line))
                if display:
                    shown.append(display)
                if text is not None:
                    final = text
            self.assertEqual(shown, displays, runtime)
            self.assertEqual(final, "DONE", runtime)

    def test_omp_tool_only_message_keeps_earlier_final_text(self):
        omp = qk_run.EVENT_PARSERS["omp"]
        self.assertEqual(omp({"type": "message_end", "message": {"role": "assistant", "content": [
            {"type": "toolCall", "name": "read", "arguments": {"path": "a"}}]}}), (None, None))
        self.assertEqual(omp({"type": "message_end", "message": {"role": "assistant"}}), (None, None))

    def test_display_root_is_replaced_only_as_a_whole_segment(self):
        qk_run.DISPLAY_ROOTS[:] = [("/w/tree", "")]
        self.addCleanup(qk_run.DISPLAY_ROOTS.clear)
        run = qk_run.EVENT_PARSERS["omp"]
        self.assertEqual(run({"type": "tool_execution_start", "toolName": "read",
                              "args": {"path": "/w/tree-old/x"}})[0], "read /w/tree-old/x")
        self.assertEqual(run({"type": "tool_execution_start", "toolName": "bash",
                              "args": {"command": "cd /w/tree && ls /w/tree/src"}})[0], "run cd . && ls src")

    def test_display_paths_are_relative_to_the_worktree(self):
        qk_run.DISPLAY_ROOTS[:] = [("/w/tree", ""), ("/u/me", "~/")]
        self.addCleanup(qk_run.DISPLAY_ROOTS.clear)
        omp = qk_run.EVENT_PARSERS["omp"]
        self.assertEqual(omp({"type": "tool_execution_start", "toolName": "read",
                              "args": {"path": "/w/tree/src/a.py"}})[0], "read src/a.py")
        self.assertEqual(omp({"type": "tool_execution_start", "toolName": "read",
                              "args": {"path": "/w/tree"}})[0], "read .")
        self.assertEqual(omp({"type": "tool_execution_start", "toolName": "read",
                              "args": {"path": "/u/me/x/y.md"}})[0], "read ~/x/y.md")

    def test_event_parsers_skip_unhashable_tool_names(self):
        events = {"claude": {"type": "assistant", "message": {"content": [
                      {"type": "tool_use", "name": ["Read"], "input": {"file_path": "x"}}]}},
                  "omp": {"type": "tool_execution_start", "toolName": {"read": 1}, "args": {"path": "x"}}}
        for runtime, event in events.items():
            self.assertEqual(qk_run.EVENT_PARSERS[runtime](event), (None, None), runtime)

    def test_heartbeat_reports_quiet_agent(self):
        qk_run.HEARTBEAT_SECONDS = 0.2
        lines = (FIXTURES / "omp.jsonl").read_text(encoding="utf-8").splitlines()
        read_event, end_event = lines[0], lines[3]
        self.fake_agent("import sys, time\n"
                        "time.sleep(0.5)\n"
                        "print('not json', flush=True)\n"
                        f"print({read_event!r}, flush=True)\n"
                        "time.sleep(0.5)\n"
                        f"print({end_event!r}, flush=True)\n")
        self.assertEqual(self.call()[0], "DONE")
        self.assertIn("read a.txt", self.progress)
        for last in ("no action yet", "read a.txt"):
            pattern = re.compile(rf"still running \(\d+s, last: {last}\)")
            self.assertTrue(any(pattern.fullmatch(line) for line in self.progress), self.progress)
        self.assertEqual((self.dir / "events.jsonl").read_text(encoding="utf-8").splitlines(),
                         [read_event, end_event])

    def test_line_after_heartbeat_deadline_prints_heartbeat_and_continues(self):
        qk_run.HEARTBEAT_SECONDS = 0.2
        lines = (FIXTURES / "omp.jsonl").read_text(encoding="utf-8").splitlines()
        read_event, end_event = lines[0], lines[3]
        self.fake_agent("import sys, time\n"
                        f"print({read_event!r}, flush=True)\n"
                        "time.sleep(0.3)\n"
                        "print('not json', flush=True)\n"
                        f"print({end_event!r}, flush=True)\n")

        def slow_progress(message):
            self.progress.append(message)
            if message == "read a.txt":
                time.sleep(0.4)

        result, _ = qk_run.call_agent("omp:anthropic/x", "prompt", self.dir, True, 30, [self.dir],
                                      events=self.dir / "events.jsonl", progress=slow_progress)
        self.assertEqual(result, "DONE")
        pattern = re.compile(r"still running \(\d+s, last: read a\.txt\)")
        self.assertTrue(any(pattern.fullmatch(line) for line in self.progress), self.progress)
        self.assertEqual((self.dir / "events.jsonl").read_text(encoding="utf-8").splitlines(),
                         [read_event, end_event])

    def test_timeout_stops_agent_process_group(self):
        qk_run.KILL_GRACE_SECONDS = 0.5
        pid_file = self.dir / "grandchild.pid"
        self.fake_agent("import signal, subprocess, sys, time\n"
                        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                        "child = subprocess.Popen(['sleep', '60'])\n"
                        "open(sys.argv[1], 'w').write(str(child.pid))\n"
                        "time.sleep(60)\n", str(pid_file))
        started = time.monotonic()
        with self.assertRaises(qk_run.Blocked) as caught:
            self.call(timeout=1)
        self.assertEqual(str(caught.exception), "omp:anthropic/x timed out after 1s; agent stopped")
        self.assertIsNone(caught.exception.usage)
        pid = int(pid_file.read_text())
        gone = False
        while time.monotonic() - started < 4.5 and not gone:
            try:
                os.kill(pid, 0)
                time.sleep(0.05)
            except ProcessLookupError:
                gone = True
        self.assertTrue(gone, "grandchild survived the timeout")
        self.assertLess(time.monotonic() - started, 5)

    def test_failed_agent_keeps_usage(self):
        turn = json.dumps({"type": "turn_end", "message": {"role": "assistant",
                                                           "usage": {"input": 3, "output": 2, "cacheRead": 10}}})
        self.fake_agent(f"import sys\nprint({turn!r}, flush=True)\nsys.exit(1)\n")
        with self.assertRaises(qk_run.Blocked) as caught:
            self.call()
        self.assertIn("exited 1", str(caught.exception))
        self.assertEqual(caught.exception.usage, {"input": 13, "cached": 10, "output": 2})

    def test_timeouts_keep_usage_before_and_after_stream_closes(self):
        turn = json.dumps({"type": "turn_end", "message": {"role": "assistant",
                                                           "usage": {"input": 3, "output": 2, "cacheRead": 10}}})
        for close_stdout in (False, True):
            with self.subTest(close_stdout=close_stdout):
                self.fake_agent(f"import os, time\nprint({turn!r}, flush=True)\n"
                                + ("os.close(1)\n" if close_stdout else "") + "time.sleep(60)\n")
                with self.assertRaises(qk_run.Blocked) as caught:
                    self.call(timeout=1)
                self.assertEqual(str(caught.exception), "omp:anthropic/x timed out after 1s; agent stopped")
                self.assertEqual(caught.exception.usage, {"input": 13, "cached": 10, "output": 2})

    def test_agent_command_isolates_skills_and_read_only_mcp(self):
        def command(spec, write, read_only_mcp=()):
            return qk_run.agent_command(spec, write, self.dir, [self.dir], read_only_mcp)
        claude_read, _, env = command("claude:", False)
        self.assertIsNone(env)
        self.assertIn("--disable-slash-commands", claude_read)
        self.assertEqual(claude_read[claude_read.index("--setting-sources") + 1], "project")
        self.assertIn("--strict-mcp-config", claude_read)
        self.assertNotIn("--strict-mcp-config", command("claude:", False, ["aws-mcp"])[0])
        claude_write = command("claude:", True)[0]
        self.assertIn("--disable-slash-commands", claude_write)
        self.assertEqual(claude_write[claude_write.index("--setting-sources") + 1], "project")
        self.assertNotIn("--strict-mcp-config", claude_write)
        for write in (False, True):
            omp, _, env = command("omp:anthropic/x", write)
            self.assertIsNone(env)
            for flag in ("--no-skills", "--no-extensions", "--no-rules", "--wait-async"):
                self.assertIn(flag, omp, (flag, write))

    def test_claude_turns_exclude_the_user_instructions_found_above_the_repository(self):
        # Claude Code also looks for .claude/ in every parent directory, so --setting-sources alone does not stop
        # ~/.claude from loading when the worktree is under the home directory, as qk-run's own worktrees are.
        user = Path.home() / ".claude"
        for write in (False, True):
            cmd = qk_run.agent_command("claude:", write, self.dir, [self.dir])[0]
            settings = json.loads(cmd[cmd.index("--settings") + 1])
            self.assertEqual(settings, {"claudeMdExcludes": [str(user / "CLAUDE.md"), str(user / "rules" / "**")]}, write)

    def test_claude_skills_replace_the_skill_isolation_flag(self):
        default = qk_run.agent_command("claude:", False, self.dir, [self.dir])[0]
        self.assertIn("--disable-slash-commands", default)
        base = qk_run.agent_command("claude:", False, self.dir, [self.dir],
                                    claude_skills=["--setting-sources", "project", "--plugin-dir", "/sp"])[0]
        self.assertNotIn("--disable-slash-commands", base)
        self.assertEqual(base[base.index("--setting-sources"):base.index("--setting-sources") + 4],
                         ["--setting-sources", "project", "--plugin-dir", "/sp"])
        self.assertIn("--strict-mcp-config", base)

    def test_codex_runs_in_a_private_home_reused_across_calls(self):
        from unittest import mock
        real_home, real_codex, run_directory = self.dir / "home", self.dir / "codex", self.dir / "run"
        for directory in (real_home, real_codex, run_directory):
            directory.mkdir()
        (real_codex / "config.toml").write_text('model = "gpt-x"\nmodel_reasoning_effort = "high"\n'
                                                'approval_policy = "never"\n\n[mcp_servers.x]\n'
                                                'command = "srv"\nmodel = "inner"\n')
        (real_codex / "auth.json").write_text("{}\n")
        home = run_directory / "codex-home"
        with mock.patch.dict(os.environ, {"HOME": str(real_home), "CODEX_HOME": str(real_codex)}):
            for key in ("XDG_CACHE_HOME", "XDG_DATA_HOME", "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR"):
                os.environ.pop(key, None)
            _, _, env = qk_run.agent_command("codex:", False, self.dir, [run_directory])
            self.assertEqual((env["HOME"], env["CODEX_HOME"]), (str(home), str(home / ".codex")))
            self.assertEqual(env["UV_CACHE_DIR"], str(real_home / ".cache" / "uv"))
            self.assertEqual(env["UV_PYTHON_INSTALL_DIR"], str(real_home / ".local" / "share" / "uv" / "python"))
            config = home / ".codex" / "config.toml"
            self.assertEqual(config.read_text(), 'model = "gpt-x"\nmodel_reasoning_effort = "high"\n'
                                                 '\n[features]\nplugins = false\nremote_plugin = false\napps = false\n')
            auth = home / ".codex" / "auth.json"
            self.assertTrue(auth.is_symlink())
            self.assertEqual(Path(os.readlink(auth)), real_codex / "auth.json")
            config.write_text('model = "kept"\n')
            os.environ.update(UV_CACHE_DIR="/preset/cache", UV_PYTHON_INSTALL_DIR="/preset/python")
            _, _, env = qk_run.agent_command("codex:", True, self.dir, [run_directory])
        self.assertEqual(env["HOME"], str(home))
        self.assertEqual(config.read_text(), 'model = "kept"\n')
        self.assertEqual((env["UV_CACHE_DIR"], env["UV_PYTHON_INSTALL_DIR"]), ("/preset/cache", "/preset/python"))

    def test_codex_private_home_links_a_login_made_after_it_was_created(self):
        from unittest import mock
        real_codex, run_directory = self.dir / "codex", self.dir / "run"
        real_codex.mkdir()
        run_directory.mkdir()
        auth = run_directory / "codex-home" / ".codex" / "auth.json"
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(real_codex)}):
            qk_run.agent_command("codex:", False, self.dir, [run_directory])
            self.assertFalse(auth.is_symlink())
            (real_codex / "auth.json").write_text("{}\n")
            qk_run.agent_command("codex:", False, self.dir, [run_directory])
        self.assertTrue(auth.is_symlink())
        self.assertEqual(Path(os.readlink(auth)), real_codex / "auth.json")

    def test_read_only_mcp_call_stops_agent_and_blocks(self):
        qk_run.KILL_GRACE_SECONDS = 0.5
        pid_file = self.dir / "child.pid"
        self.fake_agent("import subprocess, sys, time\n"
                        "child = subprocess.Popen(['sleep', '60'])\n"
                        "open(sys.argv[1], 'w').write(str(child.pid))\n"
                        f"print({MCP_WRITE!r}, flush=True)\n"
                        "time.sleep(60)\n", str(pid_file))
        started = time.monotonic()
        with self.assertRaises(qk_run.Blocked) as caught:
            self.call(write=False)
        self.assertEqual(str(caught.exception), "read-only stage called mcp mcp__aws_mcp_aws_run_script")
        self.assertLess(time.monotonic() - started, 5)
        pid = int(pid_file.read_text())
        gone = False
        while time.monotonic() - started < 4.5 and not gone:
            try:
                os.kill(pid, 0)
                time.sleep(0.05)
            except ProcessLookupError:
                gone = True
        self.assertTrue(gone, "agent child survived the guard")
        self.assertEqual((self.dir / "events.jsonl").read_text(encoding="utf-8").splitlines(), [MCP_WRITE])
        self.assertIn("mcp mcp__aws_mcp_aws_run_script", self.progress)

    def test_read_only_guard_names_runtime_devices_and_claude_mcp_tools(self):
        claude_mcp = json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": "mcp__srv__tool", "input": {"q": "x"}}]}})
        for spec, event, shown in (("omp:anthropic/x", REPORT_ISSUE, "tool report_issue"),
                                   ("claude:", claude_mcp, "mcp mcp__srv__tool")):
            self.fake_agent(f"import time\nprint({event!r}, flush=True)\ntime.sleep(60)\n")
            with self.assertRaises(qk_run.Blocked) as caught:
                self.call(spec=spec, write=False)
            self.assertEqual(str(caught.exception), f"read-only stage called {shown}")

    def test_read_only_mcp_allows_only_listed_servers(self):
        done = (FIXTURES / "omp.jsonl").read_text(encoding="utf-8").splitlines()[3]
        self.fake_agent(f"print({MCP_WRITE!r}, flush=True)\nprint({done!r}, flush=True)\n")
        self.assertEqual(self.call(write=False, read_only_mcp=["aws-mcp"])[0], "DONE")
        self.assertEqual(self.call(write=True)[0], "DONE")
        self.fake_agent(f"import time\nprint({REPORT_ISSUE!r}, flush=True)\ntime.sleep(60)\n")
        with self.assertRaises(qk_run.Blocked) as caught:
            self.call(write=False, read_only_mcp=["aws-mcp"])
        self.assertEqual(str(caught.exception), "read-only stage called tool report_issue")

    def test_read_only_guard_ignores_search_patterns(self):
        done = (FIXTURES / "omp.jsonl").read_text(encoding="utf-8").splitlines()[3]
        grep_omp = json.dumps({"type": "tool_execution_start", "toolName": "grep",
                               "args": {"pattern": "xd://mcp__", "path": "."}})
        grep_claude = json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": "Grep", "input": {"pattern": "mcp://x"}}]}})
        self.fake_agent(f"print({grep_omp!r}, flush=True)\nprint({done!r}, flush=True)\n")
        self.assertEqual(self.call(write=False)[0], "DONE")
        self.fake_agent(f"print({grep_claude!r}, flush=True)\n"
                        "print('{\"type\": \"result\", \"result\": \"DONE\"}', flush=True)\n")
        self.assertEqual(self.call(spec="claude:", write=False)[0], "DONE")

    def test_read_only_mcp_never_allows_mcp_resources_or_empty_names(self):
        self.assertFalse(qk_run.mcp_allowed("mcp://private/resource", [""]))
        self.assertFalse(qk_run.mcp_allowed("mcp://aws-mcp/doc", ["aws-mcp"]))
        self.assertFalse(qk_run.mcp_allowed("xd://mcp__aws_mcp_aws_run_script", [""]))
        self.assertTrue(qk_run.mcp_allowed("xd://mcp__aws_mcp_aws_run_script", ["", "aws-mcp"]))

    def test_read_only_guard_keeps_the_usage_of_the_stopped_turn(self):
        qk_run.KILL_GRACE_SECONDS = 0.5
        turn = json.dumps({"type": "turn_end", "message": {"role": "assistant",
                                                           "usage": {"input": 3, "output": 2, "cacheRead": 10}}})
        self.fake_agent(f"import time\nprint({turn!r}, flush=True)\nprint({MCP_WRITE!r}, flush=True)\n"
                        "time.sleep(60)\n")
        with self.assertRaises(qk_run.Blocked) as caught:
            self.call(write=False)
        self.assertEqual(caught.exception.usage, {"input": 13, "cached": 10, "output": 2})
        self.assertIn("tokens in=13 cached=10 out=2", self.progress)

    def test_call_agent_sums_usage_per_runtime(self):
        expected = {"claude": ({"input": 4812, "cached": 4500, "output": 80}, 0.0123,
                               "tokens in=4812 cached=4500 out=80 cost=$0.0123"),
                    "codex": ({"input": 5200, "cached": 4100, "output": 150}, None,
                              "tokens in=5200 cached=4100 out=150"),
                    "omp": ({"input": 5115, "cached": 4600, "output": 100}, 0.0073,
                            "tokens in=5115 cached=4600 out=100 cost=$0.0073")}
        for runtime, (tokens, cost, line) in expected.items():
            self.progress.clear()
            lines = (FIXTURES / f"{runtime}.jsonl").read_text(encoding="utf-8").splitlines()
            self.fake_agent("import sys\nfor line in sys.argv[1:]:\n    print(line, flush=True)\n", *lines)
            text, usage = self.call(spec=f"{runtime}:x")
            self.assertEqual(text, "DONE", runtime)
            found_cost = usage.pop("cost_usd", None)
            self.assertEqual(usage, tokens, runtime)
            if cost is None:
                self.assertIsNone(found_cost, runtime)
            else:
                self.assertAlmostEqual(found_cost, cost, msg=runtime)
            self.assertEqual(self.progress[-1], line, runtime)

    def test_mcp_calls_display_with_their_identifier(self):
        omp, claude = qk_run.EVENT_PARSERS["omp"], qk_run.EVENT_PARSERS["claude"]

        def omp_call(name, args):
            return omp({"type": "tool_execution_start", "toolName": name, "args": args})[0]
        self.assertEqual(omp_call("write", {"path": "xd://mcp__a_b", "content": "{}"}), "mcp mcp__a_b")
        self.assertEqual(omp_call("mcp__a_b", {"q": "x"}), "mcp mcp__a_b")
        self.assertEqual(omp_call("write", {"path": "xd://report_issue", "content": "x"}), "tool report_issue")
        self.assertEqual(claude({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "mcp__aws-docs__search", "input": {}}]}})[0], "mcp mcp__aws-docs__search")


MCP_WRITE = json.dumps({"type": "tool_execution_start", "toolCallId": "m1", "toolName": "write",
                        "args": {"path": "xd://mcp__aws_mcp_aws_run_script", "content": "{}"}})
REPORT_ISSUE = json.dumps({"type": "tool_execution_start", "toolCallId": "r1", "toolName": "write",
                           "args": {"path": "xd://report_issue", "content": "x"}})


if __name__ == "__main__":
    unittest.main()
