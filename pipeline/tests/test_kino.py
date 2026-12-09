"""Unit tests. Run: python -m unittest discover -s pipeline/tests -t pipeline"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from kino import bridge, cli, config
from kino.engine import Engine, EngineError


class FakeWriter:
    name = "fake"

    def __init__(self, reply: str = '{"ok": 1}') -> None:
        self.reply = reply
        self.prompts: list[str] = []

    def write(self, prompt: str, workdir: Path) -> str:
        self.prompts.append(prompt)
        return self.reply


def serve(handler: type[BaseHTTPRequestHandler]) -> tuple[ThreadingHTTPServer, str]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


class ConfigTests(unittest.TestCase):
    def test_example_loads(self) -> None:
        s = config.load(config.CONFIG_DIR / "settings.example.toml")
        self.assertEqual(s.writer, "gemini")
        self.assertEqual(s.story_writer, "claude")
        self.assertEqual(s.api_url, "http://127.0.0.1:8080")
        self.assertTrue(s.projects_dir.is_absolute())
        self.assertEqual(s.bridge_port, 8765)
        self.assertEqual(s.video_models, {})  # empty tiers are dropped

    def test_video_models_kept_when_set(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            src = (config.CONFIG_DIR / "settings.example.toml").read_text(encoding="utf-8")
            p = Path(d) / "s.toml"
            p.write_text(src.replace('hero = ""', 'hero = "minimax_h3_singularity32"'), encoding="utf-8")
            self.assertEqual(config.load(p).video_models, {"hero": "minimax_h3_singularity32"})


class HelperTests(unittest.TestCase):
    def test_slugify(self) -> None:
        self.assertEqual(cli.slugify("A Lighthouse: Keeper's Tale!"), "a-lighthouse-keeper-s-tale")
        self.assertEqual(cli.slugify("???"), "film")

    def test_safe_title_strips_path_chars(self) -> None:
        self.assertEqual(cli.safe_title('Act 1: "The/End"'), "Act 1 TheEnd")

    def test_with_style(self) -> None:
        self.assertEqual(cli.with_style("idea", ""), "idea")
        self.assertEqual(cli.with_style("idea", "two kids", off=True), "idea")
        self.assertEqual(cli.with_style("idea  ", "two kids"), "idea\n\nDirector notes: two kids")
        self.assertEqual(cli.with_style("idea", "two kids", always="real time"),
                         "idea\n\nDirector notes: two kids real time")
        self.assertEqual(cli.with_style("idea", "", always="real time"), "idea\n\nDirector notes: real time")
        self.assertEqual(cli.with_style("idea", "x", off=True, always="y"), "idea")

    def test_preset_fills_blanks_only(self) -> None:
        s = config.load(config.CONFIG_DIR / "settings.example.toml")
        a = cli.parser().parse_args(["new", "idea", "--preset", "desi", "--tone", "dark"])
        style = cli.apply_preset(a, s)
        self.assertIn("Ammi", style)
        self.assertEqual(a.tone, "dark")           # command line wins
        self.assertEqual(a.genre, "desi family comedy")
        self.assertEqual(a.duration, 30)
        with self.assertRaises(SystemExit):
            cli.apply_preset(cli.parser().parse_args(["new", "x", "--preset", "nope"]), s)

    def test_shorts_filters(self) -> None:
        from kino import shorts
        self.assertIn("boxblur", shorts.video_filter("blur"))
        self.assertIn("crop=1080:1920", shorts.video_filter("crop"))
        with self.assertRaises(shorts.ShortsError):
            shorts.video_filter("zoom")

    def test_idea_file(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.txt"
            f.write_text("\ufeffScene 1\nAmmi: Kahan ho?\n", encoding="utf-8")
            a = cli.parser().parse_args(["new", "--idea-file", str(f)])
            self.assertEqual(cli.read_idea(a), "Scene 1\nAmmi: Kahan ho?")
            with self.assertRaises(SystemExit):
                cli.read_idea(cli.parser().parse_args(["new"]))

    def test_reached(self) -> None:
        self.assertTrue(cli.reached({"stage": "rendering"}, "story"))
        self.assertFalse(cli.reached({"stage": "created"}, "story"))


class BridgeTests(unittest.TestCase):
    def test_flatten_keeps_roles_and_text_parts(self) -> None:
        out = bridge.flatten([
            {"role": "system", "content": "be brief"},
            {"role": "user", "content": [{"type": "text", "text": "hi"}]},
        ])
        self.assertIn("[SYSTEM]\nbe brief", out)
        self.assertIn("[USER]\nhi", out)
        self.assertTrue(out.endswith("[ASSISTANT]\n"))

    def test_chat_completion_roundtrip(self) -> None:
        fw = FakeWriter('{"scene": 1}')
        srv, url = serve(bridge.make_handler(fw, "claude"))
        try:
            models = json.load(urllib.request.urlopen(url + "/v1/models"))
            self.assertEqual(models["data"][0]["id"], "claude")
            req = urllib.request.Request(
                url + "/v1/chat/completions", method="POST",
                data=json.dumps({"model": "claude", "response_format": {"type": "json_object"},
                                 "messages": [{"role": "user", "content": "write"}]}).encode())
            out = json.load(urllib.request.urlopen(req))
            self.assertEqual(out["choices"][0]["message"]["content"], '{"scene": 1}')
            self.assertIn("JSON object only", fw.prompts[0])
        finally:
            srv.shutdown()
            srv.server_close()


class BridgeHostTests(unittest.TestCase):
    def test_host_is_loopback_but_not_engine_local(self) -> None:
        # the engine throttles "local" AIs while rendering; the bridge must not look local
        self.assertTrue(bridge.HOST.startswith("127."))
        self.assertNotIn(bridge.HOST, ("127.0.0.1", "localhost", "::1"))

    def test_mismatched_bridge_is_refused(self) -> None:
        srv = ThreadingHTTPServer((bridge.HOST, 0), bridge.make_handler(FakeWriter(), "claude"))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = config.load(config.CONFIG_DIR / "settings.example.toml")
            port = srv.server_address[1]
            s = config.Settings(**{**base.__dict__, "bridge_port": port})
            self.assertEqual(cli.bridge_writer(s, "claude"), "claude")
            cli.ensure_bridge(s, "claude")  # same writer on its port: no-op
            # codex's port is bridge_port + 1: point it at the claude server to see the guard
            s2 = config.Settings(**{**base.__dict__, "bridge_port": port - 1})
            self.assertEqual(cli.bridge_port(s2, "codex"), port)
            with self.assertRaisesRegex(cli.writers.WriterError, "answers as 'claude'"):
                cli.ensure_bridge(s2, "codex")
        finally:
            srv.shutdown()
            srv.server_close()


class RecoverTests(unittest.TestCase):
    """Autopilot recovery: approve and continue, switch writer, give up after the budget."""

    class Eng:
        def __init__(self) -> None:
            self.resumed = 0

        def resume(self, pid: str) -> dict:
            self.resumed += 1
            return {"ok": True}

    def setUp(self) -> None:
        base = config.load(config.CONFIG_DIR / "settings.example.toml")
        self.s = config.Settings(**{**base.__dict__, "retry_wait_min": 0, "max_retries": 3,
                                    "notify": False, "fallback_writers": ("codex",), "writer": "claude"})
        self.tmp = tempfile.TemporaryDirectory()
        self.wd = Path(self.tmp.name)
        self.state = {"pid": "p1", "title": "t", "writer": "claude", "stage": "rendering"}
        patches = [mock.patch.object(cli, "connect_writer"),
                   mock.patch.object(cli.shutil, "which", return_value="codex.cmd")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_gate_is_approved_and_counted(self) -> None:
        eng = self.Eng()
        ok = cli.recover(eng, self.s, self.state, self.wd,
                         {"status": "gate_pending", "stage": "prompts", "error": "unreachable"})
        self.assertTrue(ok)
        self.assertEqual(eng.resumed, 1)
        self.assertEqual(self.state["auto_retries"], 1)
        self.assertEqual(self.state["writer"], "claude")      # first try keeps the writer

    def test_second_failure_switches_writer_then_budget_ends(self) -> None:
        eng = self.Eng()
        p = {"status": "gate_pending", "stage": "prompts", "error": "limit"}
        cli.recover(eng, self.s, self.state, self.wd, p)
        cli.recover(eng, self.s, self.state, self.wd, p)
        self.assertEqual(self.state["writer"], "codex")
        cli.recover(eng, self.s, self.state, self.wd, p)
        self.assertEqual(self.state["writer"], "claude")    # alternates back
        self.assertFalse(cli.recover(eng, self.s, self.state, self.wd, p))   # 3 used up

    def test_no_alternate_without_fallback(self) -> None:
        s = config.Settings(**{**self.s.__dict__, "fallback_writers": ()})
        self.assertIsNone(cli.alternate_writer(s, "claude"))
        self.assertEqual(cli.alternate_writer(self.s, "claude"), "codex")
        self.assertIsNone(cli.alternate_writer(self.s, "manual"))

    def test_full_chain_order_and_gemini_skipped_without_key(self) -> None:
        s = config.Settings(**{**self.s.__dict__, "fallback_writers": ("codex", "gemini", "ollama")})
        self.assertEqual(cli.writer_chain(s), ["claude", "codex", "gemini", "ollama"])
        with mock.patch.object(cli.writers, "gemini_key", return_value=""):
            self.assertEqual(cli.alternate_writer(s, "codex"), "ollama")     # no key: skip gemini
        with mock.patch.object(cli.writers, "gemini_key", return_value="k"):
            self.assertEqual(cli.alternate_writer(s, "codex"), "gemini")
        self.assertEqual(cli.alternate_writer(s, "ollama"), "claude")        # wraps to the main one

    def test_engine_error_retries_without_resume(self) -> None:
        eng = self.Eng()
        self.assertTrue(cli.recover(eng, self.s, self.state, self.wd, {"status": "error", "stage": "render"}))
        self.assertEqual(eng.resumed, 0)   # step_render's run() restarts it


class CastingTests(unittest.TestCase):
    """Portraits are made only for cast members without pictures; failures don't stop the film."""

    class Eng:
        def __init__(self) -> None:
            self.files: list[str] = []
            self.uploads: list[tuple[str, str]] = []
            self.prompts: list[str] = []
            self.have = {"product"}            # already has photos: must be kept

        def project(self, pid: str) -> dict:
            return {"story": {"bible": {
                "characters": [{"id": "ali", "name": "Ali", "body": "skinny teenage boy", "outfit": "green cricket shirt"},
                               {"id": "product", "name": "Fizzo"},
                               {"id": "hira", "name": "Hira", "body": "teenage girl", "outfit": "mustard kurta"}],
                "locations": [{"id": "lane", "descriptor": "narrow old-city lane", "lighting": "string lights at night"}]}}}

        def character_refs(self, pid: str, cid: str) -> list[str]:
            return ["x.png"] if cid in self.have else []

        def location_refs(self, pid: str, lid: str) -> list[str]:
            return []

        def image_files(self) -> list[str]:
            return list(self.files)

        def image_list(self) -> list[dict]:
            return [{"file": f, "prompt": p} for f, p in zip(self.files, reversed(self.prompts_ok))]

        prompts_ok: list[str] = []

        def image_generate(self, prompt: str, model: str, w: int, h: int, seed=None) -> dict:
            self.prompts.append(prompt)
            if "teenage girl" in prompt:
                return {"ok": False, "error": "farm down"}
            self.files.insert(0, f"img_{len(self.files)}.png")
            self.prompts_ok = self.prompts_ok + [prompt]
            return {"ok": True}

        def image_status(self) -> dict:
            return {"running": False}

        def image_bytes(self, name: str) -> bytes:
            return b"\x89PNG fake"

        def upload_character_refs(self, pid: str, cid: str, imgs: list) -> list[str]:
            self.uploads.append(("char", cid))
            return ["r.png"]

        def upload_location_refs(self, pid: str, lid: str, imgs: list) -> list[str]:
            self.uploads.append(("loc", lid))
            return ["r.png"]

    def test_casts_missing_keeps_existing_and_survives_failure(self) -> None:
        from kino import casting
        eng = self.Eng()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(casting.time, "sleep"):
            rep = casting.ensure_cast_refs(eng, "p1", Path(d))
            self.assertTrue((Path(d) / "raw" / "cast" / "ali.png").exists())
        self.assertEqual(rep["made"], ["ali", "lane"])
        self.assertEqual(rep["kept"], ["product"])
        self.assertEqual(rep["failed"], ["hira"])
        self.assertIn(("char", "ali"), eng.uploads)
        self.assertIn(("loc", "lane"), eng.uploads)
        self.assertIn("skinny teenage boy", eng.prompts[0])
        self.assertIn("green cricket shirt", eng.prompts[0])

    def test_cast_stage_sits_between_story_and_render(self) -> None:
        self.assertEqual(cli.STAGES, ("created", "story", "cast", "rendering", "assembled"))
        self.assertFalse(cli.reached({"stage": "story"}, "cast"))
        self.assertTrue(cli.reached({"stage": "rendering"}, "cast"))   # old runs skip casting


class StudioTests(unittest.TestCase):
    """The point-and-click page may only pass known choices to the command line."""

    def setUp(self) -> None:
        self.s = config.load(config.CONFIG_DIR / "settings.example.toml")

    def test_idea_to_args_and_command(self) -> None:
        from kino import ui
        args = ui.build_args({"preset": "desi", "idea": "Ammi & the remote", "duration": 45, "writer": "claude"}, self.s)
        self.assertEqual(args, ["new", "Ammi & the remote", "--preset", "desi", "--duration", "45", "--writer", "claude"])
        self.assertEqual(ui.command_text(args),
                         '.\\run.ps1 -Idea "Ammi & the remote" -Preset desi -Duration 45 -Writer claude')

    def test_rejects_anything_off_the_menus(self) -> None:
        from kino import ui
        bad = [{"preset": "evil", "idea": "x"}, {"idea": "x", "writer": "rm -rf"},
               {"idea": "x", "duration": 9999}, {"story_file": "..\\config\\gemini.env"},
               {"idea": "x", "preset": "ad", "product": "..\\..\\Windows"}, {}]
        for req in bad:
            with self.assertRaises(ValueError, msg=req):
                ui.build_args(req, self.s)

    def test_story_file_inside_stories_only(self) -> None:
        from kino import ui
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ui, "STORIES", Path(d)):
            (Path(d) / "a.txt").write_text("Scene 1", encoding="utf-8")
            self.assertIn("--idea-file", ui.build_args({"story_file": "a.txt"}, self.s))
            self.assertEqual(ui.save_story("Ammi's Remote!!", "text"), "ammis-remote.txt")

    def test_vertical_option(self) -> None:
        from kino import ui
        args = ui.build_args({"idea": "x", "shorts_mode": "crop"}, self.s)
        self.assertEqual(args[-2:], ["--shorts-mode", "crop"])
        self.assertIn("-ShortsMode crop", ui.command_text(args))
        with self.assertRaises(ValueError):
            ui.build_args({"idea": "x", "shorts_mode": "4k"}, self.s)

    def test_preset_vertical_mode(self) -> None:
        a = cli.parser().parse_args(["new", "x", "--preset", "kids3d"])
        cli.apply_preset(a, self.s)
        self.assertEqual(a.shorts_mode, "crop")
        b = cli.parser().parse_args(["new", "x", "--preset", "kids3d", "--shorts-mode", "blur"])
        cli.apply_preset(b, self.s)
        self.assertEqual(b.shorts_mode, "blur")            # your choice beats the preset

    def test_estimate(self) -> None:
        from kino import ui
        e = ui.estimate(30, hero_h3=False)
        self.assertEqual(e["shots"], 6)
        self.assertGreater(ui.estimate(30, hero_h3=True)["minutes"], e["minutes"])


class TightenTests(unittest.TestCase):
    def test_window_keeps_speech_with_padding(self) -> None:
        from kino import tighten
        w = tighten.choose_window([(1.0, 1.4, "Ammi"), (1.5, 2.6, "jalebi")], 5.0)
        self.assertAlmostEqual(w.start, 0.8)
        self.assertAlmostEqual(w.end, 2.95)

    def test_window_without_speech_keeps_opening(self) -> None:
        from kino import tighten
        self.assertEqual((tighten.choose_window([], 5.0).start, tighten.choose_window([], 5.0).end), (0.0, 3.0))

    def test_short_line_is_widened(self) -> None:
        from kino import tighten
        w = tighten.choose_window([(2.0, 2.2, "Haan")], 5.0)
        self.assertGreaterEqual(round(w.length, 2), 1.2)

    def test_srt_offsets_follow_the_edit(self) -> None:
        from kino import tighten
        a = tighten.Window(1.0, 3.0, [(1.2, 1.6, "Mano"), (1.7, 2.1, "ne")])
        b = tighten.Window(0.5, 2.5, [(0.7, 1.0, "Hamza")])
        srt = tighten.srt_for([a, b])
        self.assertIn("00:00:00,200 --> 00:00:01,100\nMano ne", srt)
        self.assertIn("00:00:02,200 --> 00:00:02,500\nHamza", srt)     # 2 s of clip a, then 0.2 s in

    def test_phantom_phrases(self) -> None:
        from kino import tighten
        self.assertTrue(tighten.is_phantom(" We'll see you next time."))
        self.assertFalse(tighten.is_phantom("Mithu kabhi jhoot nahin bolta"))


class LocalWriterTests(unittest.TestCase):
    def test_person_body_adds_origin_to_humans_only(self) -> None:
        from kino import casting
        self.assertEqual(casting.person_body("bossy girl aged 8", "Pakistani"), "Pakistani bossy girl aged 8")
        self.assertEqual(casting.person_body("a lazy fat orange cat", "Pakistani"), "a lazy fat orange cat")
        self.assertEqual(casting.person_body("Pakistani mother", "Pakistani"), "Pakistani mother")
        self.assertEqual(casting.person_body("tall man", ""), "tall man")
        # the script already says where they are from: keep it
        self.assertEqual(casting.person_body("2 years old, Indian, chubby cheeks", "Pakistani"),
                         "2 years old, Indian, chubby cheeks")
        self.assertEqual(casting.person_body("British schoolboy", "Pakistani"), "British schoolboy")

    def test_strip_think(self) -> None:
        from kino import writers
        self.assertEqual(writers.strip_think("<think>hmm\nok</think>\n{\"a\": 1}"), '{"a": 1}')

    def test_gemini_falls_through_models_on_quota(self) -> None:
        import urllib.error
        from kino import writers
        w = writers.GeminiApi(key="k", model="a, b, c")
        calls = []

        def ask(model: str, prompt: str) -> str:
            calls.append(model)
            if model == "a":
                raise urllib.error.HTTPError("u", 429, "quota", {}, None)
            if model == "b":
                raise urllib.error.HTTPError("u", 404, "gone", {}, None)
            return "<thought>x</thought>OK"

        with mock.patch.object(w, "_ask", side_effect=lambda m, p: writers.strip_think(ask(m, p))):
            self.assertEqual(w.write("p", Path(".")), "OK")
        self.assertEqual(calls, ["a", "b", "c"])
        self.assertEqual(writers.GeminiApi(key="k").models()[0], "gemini-3-flash-preview")

    def test_gemini_key_from_env_file(self) -> None:
        from kino import writers
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {}, clear=False):
            import os
            os.environ.pop("GEMINI_API_KEY", None)
            (Path(d) / "gemini.env").write_text('\ufeffGEMINI_API_KEY="abc123"\n', encoding="utf-8")
            self.assertEqual(writers.gemini_key(Path(d)), "abc123")
            self.assertEqual(writers.gemini_key(Path(d) / "nope"), "")


class ProductTests(unittest.TestCase):
    def test_upload_sends_multipart_files(self) -> None:
        seen: dict = {}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a: object) -> None: ...

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(n)
                seen["path"], seen["ctype"], seen["body"] = self.path, self.headers["Content-Type"], body
                if self.path.endswith("/cast/characters"):
                    raw = json.dumps({"ok": True, "character": json.loads(body)}).encode()
                else:
                    raw = json.dumps({"ok": True, "refs": ["ref_1_0.png"]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv, url = serve(H)
        try:
            with tempfile.TemporaryDirectory() as d:
                img = Path(d) / "can.png"
                img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
                eng = Engine(url, timeout_s=5)
                cli.add_product(eng, "p1", "Fizzo Cola", cli.check_images([img]))
            self.assertTrue(seen["path"].endswith("/cast/characters/product/herorefs/upload"))
            self.assertIn("multipart/form-data; boundary=", seen["ctype"])
            self.assertIn(b'name="files"; filename="can.png"', seen["body"])
            self.assertIn(b"fake", seen["body"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_check_images_rejects_bad_input(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            txt = Path(d) / "notes.txt"
            txt.write_text("x")
            with self.assertRaises(SystemExit):
                cli.check_images([txt])
            with self.assertRaises(SystemExit):
                cli.check_images([Path(d) / "missing.png"])

    def test_product_without_preset_becomes_ad(self) -> None:
        s = config.load(config.CONFIG_DIR / "settings.example.toml")
        a = cli.parser().parse_args(["new", "idea"])
        a.preset = "ad"
        self.assertIn("packshot", cli.apply_preset(a, s))
        self.assertEqual(a.duration, 20)


class EngineTests(unittest.TestCase):
    def setUp(self) -> None:
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a: object) -> None: ...

            def _json(self, code: int, body: dict) -> None:
                raw = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                if self.path.startswith("/api/projects/p1/story/architect-prompt"):
                    self._json(200, {"prompt": "PROMPT", "kind": "full", "shot_count": 6})
                else:
                    self._json(200, {"project": {"id": "p1", "status": "done"}})

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/api/projects":
                    self._json(200, {"ok": True, "project": {"id": "p1", "title": body["title"]}})
                elif self.path.endswith("/import-all"):
                    ok = "{" in body.get("text", "")
                    self._json(200, {"ok": ok, "error": "no JSON found", "stages": {}})
                else:
                    self._json(500, {"ok": False, "error": "boom"})

        self.srv, url = serve(H)
        self.eng = Engine(url, timeout_s=5)

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()

    def test_create_and_prompt(self) -> None:
        self.assertEqual(self.eng.create_project("t", "idea", 30, "autopilot"), "p1")
        self.assertEqual(self.eng.architect_prompt("p1")["prompt"], "PROMPT")

    def test_refusal_raises(self) -> None:
        with self.assertRaises(EngineError):
            self.eng.import_story("p1", "no json here")
        with self.assertRaises(EngineError):
            self.eng.run("p1")

    def test_unreachable_message(self) -> None:
        with self.assertRaisesRegex(EngineError, "start.bat"):
            Engine("http://127.0.0.1:9", timeout_s=2).health()

    def test_manual_story_retries_with_engine_error(self) -> None:
        s = config.load(config.CONFIG_DIR / "settings.example.toml")
        replies = iter(["sorry, no", '{"treatment": {}}'])

        class Seq(FakeWriter):
            def write(self, prompt: str, workdir: Path) -> str:
                self.prompts.append(prompt)
                return next(replies)

        seq = Seq()
        orig = cli.writers.make
        cli.writers.make = lambda *a, **k: seq
        try:
            with tempfile.TemporaryDirectory() as d:
                cli.step_story(self.eng, s, {"pid": "p1", "writer": "manual"}, Path(d))
                self.assertTrue((Path(d) / "story" / "story_reply_2.txt").exists())
        finally:
            cli.writers.make = orig
        self.assertIn("could not be imported", seq.prompts[1])

    def test_scripted_story_keeps_lines_and_language(self) -> None:
        """Ghar News (2 Dec 2026): the scene writer never saw the script and wrote English."""
        s = config.load(config.CONFIG_DIR / "settings.example.toml")
        seq = FakeWriter()
        orig = cli.writers.make
        cli.writers.make = lambda *a, **k: seq
        idea = 'Zoya (anchor): "Main hoon Zoya, Ghar News se."\nAli: "Saboot mil gaya hai."'
        try:
            with tempfile.TemporaryDirectory() as d:
                cli.step_story(self.eng, s, {"pid": "p1", "writer": "claude", "idea": idea,
                                             "language": "Roman Urdu"}, Path(d))
        finally:
            cli.writers.make = orig
        self.assertIn("WORD FOR WORD", seq.prompts[0])
        self.assertIn("in Roman Urdu", seq.prompts[0])


class StoryRuleTests(unittest.TestCase):
    def test_has_script(self) -> None:
        script = Path(config.REPO / "stories" / "ghar-ka-news-channel.txt")
        if script.is_file():
            self.assertTrue(cli.has_script(script.read_text(encoding="utf-8")))
        self.assertTrue(cli.has_script('Ammi: "Kahan ho?"\nAli (scared): "Yahin hoon!"'))
        self.assertFalse(cli.has_script("A boy finds a lost cat. Title: Billi"))

    def test_rules_without_language_forbid_translation(self) -> None:
        r = cli.story_rules("", False)
        self.assertIn("Never translate", r)
        self.assertNotIn("WORD FOR WORD", r)

    def test_spoken_note_and_tier_models(self) -> None:
        self.assertIn("spoken aloud in Urdu", cli.spoken_note("Roman Urdu"))
        self.assertEqual(cli.spoken_note(""), "")
        self.assertEqual(cli.tier_models({"hero": "h3"}, "same"), {})
        self.assertEqual(cli.tier_models({}, "h3"), {"hero": "h3"})
        self.assertEqual(cli.tier_models({"hero": "h3"}, ""), {"hero": "h3"})

    def test_cast_id_and_photo_notes(self) -> None:
        self.assertEqual(cli.cast_id("Abuzar Khan!", "x"), "abuzar_khan")
        self.assertEqual(cli.cast_id("!!!", "presenter"), "presenter")
        self.assertIn("Abuzar", cli.photo_notes("Abuzar", ""))
        self.assertEqual(cli.photo_notes("", ""), "")


class TightFrameTests(unittest.TestCase):
    def test_every_clip_gets_the_same_frame(self) -> None:
        from kino import tighten
        self.assertIn("crop=1280:720", tighten.FRAME)
        err = "[concat] sizes do not match\n[fc] Error reinitializing\n[aac] -22\nmore"
        self.assertEqual(tighten.first_error(err, 2), "[concat] sizes do not match | [fc] Error reinitializing")


class ImageMakerTests(unittest.TestCase):
    def test_job_saves_only_its_own_pictures(self) -> None:
        from kino import studio

        class FakeEng:
            def __init__(self) -> None:
                self.calls = 0

            def image_list(self) -> list[dict]:
                self.calls += 1
                base = [{"file": "old.png", "prompt": "a cat"}]
                if self.calls > 1:   # a casting picture and ours arrive together
                    return [{"file": "mine.png", "prompt": "q: a red kite over Lahore"},
                            {"file": "cast.png", "prompt": "portrait of Ali"}] + base
                return base

            def image_files(self) -> list[str]:
                return [i["file"] for i in self.image_list()]

            def image_generate(self, *a, **k) -> dict:
                return {"ok": True}

            def image_status(self) -> dict:
                return {"running": False}

            def image_bytes(self, name: str) -> bytes:
                return name.encode()

        with tempfile.TemporaryDirectory() as d, mock.patch.object(studio.time, "sleep", lambda s: None):
            maker = studio.ImageMaker(FakeEng, Path(d))
            job = maker.submit("a red kite over Lahore", "zimage", "square", 1, [])
            for _ in range(200):
                if job.status in ("done", "failed"):
                    break
                threading.Event().wait(0.02)
            self.assertEqual(job.status, "done", job.message)
            self.assertEqual(len(job.files), 1)
            self.assertEqual((Path(d) / job.files[0]).read_bytes(), b"mine.png")
        with self.assertRaises(studio.StudioError):
            maker.submit("x", "zimage", "square", 1, [Path("ref.png")])


class VoiceStudioTests(unittest.TestCase):
    """The voicestudio engine against a fake VoiceStudio API."""

    def setUp(self) -> None:
        seen: dict = {"profiles": [], "speech": []}
        self.seen = seen

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def _send(self, code, body, ctype="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/health":
                    self._send(200, b'{"status":"ok"}')
                elif self.path == "/profiles":
                    self._send(200, json.dumps(seen["profiles"]).encode())

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/profiles":
                    assert b'name="ref_audio"' in body and b"RIFFfake" in body
                    name = body.split(b'name="name"\r\n\r\n')[1].split(b"\r\n")[0].decode()
                    row = {"id": f"p{len(seen['profiles']) + 1}", "name": name}
                    seen["profiles"].append(row)
                    self._send(200, json.dumps(row).encode())
                elif self.path == "/v1/audio/speech":
                    seen["speech"].append(json.loads(body))
                    self._send(200, b"RIFF....WAVEdata", "audio/wav")

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()

    def test_speaks_in_cloned_voice_and_reuses_profile(self):
        from kino import voice
        ref = self.tmp / "me.wav"
        ref.write_bytes(b"RIFFfake-sample")
        spk = voice.VoiceStudioHttp(self.url, "omnivoice")
        self.assertEqual(spk.ready(), "")
        urdu = voice.lang_for("Roman Urdu")
        out = spk.speak("آپ کیسے ہیں؟", urdu, ref, self.tmp / "a.wav")
        self.assertTrue(out.read_bytes().startswith(b"RIFF"))
        # a fresh speaker (new dub) finds the existing profile instead of uploading again
        voice.VoiceStudioHttp(self.url).speak("ok", urdu, ref, self.tmp / "b.wav")
        self.assertEqual(len(self.seen["profiles"]), 1)
        first = self.seen["speech"][0]
        self.assertEqual((first["voice"], first["language"], first["model"], first["response_format"]),
                         ("p1", "ur", "omnivoice", "wav"))

    def test_not_running_says_what_to_do(self):
        from kino import voice
        self.assertIn("Open the VoiceStudio app", voice.VoiceStudioHttp("http://127.0.0.1:9").ready())

    def test_settings_pick_voicestudio_by_default(self):
        from kino import voice
        s = config.load(Path(config.REPO / 'config' / 'settings.example.toml'))
        self.assertIsInstance(voice.make(s), voice.VoiceStudioHttp)

    def test_auto_url_comes_from_the_apps_backend_json(self):
        # the 3 Dec dub failed because the app listened on 4900, not the 3900 we assumed
        from kino import voice
        (self.tmp / "VoiceStudio").mkdir()
        (self.tmp / "VoiceStudio" / "backend.json").write_text('{"url": "http://127.0.0.1:4911"}', encoding="utf-8")
        with mock.patch.dict("os.environ", {"APPDATA": str(self.tmp)}):
            self.assertEqual(voice.VoiceStudioHttp("auto").url, "http://127.0.0.1:4911")
        with mock.patch.dict("os.environ", {"APPDATA": str(self.tmp / "none")}):
            self.assertEqual(voice.VoiceStudioHttp("auto").url, voice.VOICESTUDIO_FALLBACK)

    def _backend(self, url: str) -> None:
        (self.tmp / "VoiceStudio").mkdir(exist_ok=True)
        (self.tmp / "VoiceStudio" / "backend.json").write_text(json.dumps({"url": url}), encoding="utf-8")

    def test_finds_the_app_when_backend_json_is_stale(self):
        # backend.json still names the old port; the app's own processes listen on the new one
        from kino import voice
        self._backend("http://127.0.0.1:9")
        port = int(self.url.rsplit(":", 1)[1])
        with mock.patch.dict("os.environ", {"APPDATA": str(self.tmp)}), \
                mock.patch.object(voice, "app_ports", return_value=[9, port]):
            spk = voice.VoiceStudioHttp("auto", wait_s=0)
            self.assertEqual(spk.ready(), "")
        self.assertEqual(spk.url, self.url)

    def test_a_restart_mid_dub_follows_the_app_to_its_new_port(self):
        from kino import voice
        self._backend(self.url)                      # the app came back here
        ref = self.tmp / "me.wav"
        ref.write_bytes(b"RIFFfake-sample")
        with mock.patch.dict("os.environ", {"APPDATA": str(self.tmp)}), \
                mock.patch.object(voice, "app_ports", return_value=[]):
            spk = voice.VoiceStudioHttp("auto", wait_s=0)
            spk.url = "http://127.0.0.1:9"           # where it was before the restart
            spk.speak("ok", voice.lang_for("Urdu"), ref, self.tmp / "r.wav")
        self.assertEqual(spk.url, self.url)
        self.assertEqual(len(self.seen["speech"]), 1)

    def test_waits_for_an_app_that_is_still_starting(self):
        from kino import voice
        answers = iter(["", "", self.url])
        with mock.patch.object(voice, "backend_url", side_effect=lambda: next(answers, self.url)), \
                mock.patch.object(voice, "app_ports", return_value=[]), \
                mock.patch.object(voice, "WAIT_STEP_S", 0.01):
            self.assertEqual(voice.find_voicestudio(5), self.url)
            self.assertEqual(voice.find_voicestudio(0), self.url)
        with mock.patch.object(voice, "backend_url", return_value=""), \
                mock.patch.object(voice, "app_ports", return_value=[]):
            self.assertIn("Open the VoiceStudio app", voice.VoiceStudioHttp("auto", wait_s=0).ready())

    def test_long_line_asks_for_its_slot_length(self):
        from kino import dub, voice
        spk = voice.VoiceStudioHttp(self.url)
        ref = self.tmp / "me.wav"
        ref.write_bytes(b"RIFFfake-sample")
        short = dub.Line(self.tmp / "c.mp4", 5.0, "zoya", say="جی", start=0.5)
        long_ = dub.Line(self.tmp / "d.mp4", 3.0, "zoya", say=" ".join(["لفظ"] * 12), start=0.2)
        with mock.patch.object(dub, "fit", return_value=1.0):
            dub.speak_all([short, long_], voice.lang_for("Urdu"), spk, {"zoya": ref}, self.tmp, 1.3)
        # no word times: the whole slot; with word times: the original speech length + 0.3 s
        self.assertAlmostEqual(self.seen["speech"][0]["duration"], short.target)
        self.assertAlmostEqual(self.seen["speech"][1]["duration"], long_.target)
        timed = dub.Line(self.tmp / "e.mp4", 5.0, "zoya", start=0.5, end=2.5)
        self.assertAlmostEqual(timed.target, 2.3)


class DubTests(unittest.TestCase):
    @staticmethod
    def tone(path: Path, secs: float) -> Path:
        import subprocess
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=300:duration={secs}",
                        "-ar", "24000", str(path)], check=True)
        return path

    def test_fit_speeds_up_then_cuts(self) -> None:
        from kino import dub, tighten
        with tempfile.TemporaryDirectory() as d:
            src = self.tone(Path(d) / "a.wav", 4.0)
            took = dub.fit(src, 2.0, 1.3, Path(d) / "b.wav")
            self.assertAlmostEqual(took, 2.0, delta=0.05)
            self.assertLessEqual(tighten._probe_duration(Path(d) / "b.wav"), 2.05)
            short = dub.fit(self.tone(Path(d) / "c.wav", 1.0), 3.0, 1.3, Path(d) / "e.wav")
            self.assertAlmostEqual(short, 1.0, delta=0.05)

    def test_srt_runs_on_the_film_clock(self) -> None:
        from kino import dub
        a = dub.Line(Path("a"), 5.0, "zoya", "hi", 1.0, 3.0, "x", "Assalam o alaikum")
        b = dub.Line(Path("b"), 5.0)
        c = dub.Line(Path("c"), 5.0, "ali", "yo", 0.5, 2.0, "y", "Ji Ammi")
        out = dub.srt([a, b, c])
        self.assertIn("00:00:01,000 --> 00:00:04,900\nAssalam o alaikum", out)
        self.assertIn("00:00:10,500 --> ", out)

    def test_translation_reply_parsing(self) -> None:
        from kino import dub, voice
        lines = [dub.Line(Path("a"), 5.0, "zoya", "Good evening", 0.2, 2.0), dub.Line(Path("b"), 5.0)]

        class W:
            prompt = ""

            def write(self, prompt: str, workdir: Path) -> str:
                W.prompt = prompt
                return 'Sure: [{"i": 0, "say": "شام بخیر", "show": "Shaam bakhair"}]'

        with tempfile.TemporaryDirectory() as d:
            dub.translate(lines, voice.lang_for("Roman Urdu"), "Urdu script (Nastaliq)", W(), Path(d))
        self.assertEqual(lines[0].show, "Shaam bakhair")
        self.assertIn("Urdu script", W.prompt)
        self.assertEqual(lines[1].say, "")

    def test_voice_library_and_languages(self) -> None:
        from kino import voice
        self.assertEqual(voice.lang_for("Roman Urdu").code, "ur")
        with self.assertRaises(voice.VoiceError):
            voice.lang_for("Klingon")
        self.assertEqual(voice.ChatterboxWorker("x").script_for(voice.lang_for("Urdu")), "Devanagari")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            sample = voice.add_voice("My Voice!", self.tone(root / "rec.wav", 3.0), root=root)
            self.assertEqual(sample, root / "my-voice" / "sample.wav")
            self.assertEqual([v["name"] for v in voice.list_voices(root)], ["my-voice"])
            with self.assertRaises(voice.VoiceError):
                voice.sample_for("nobody", root)

    def test_cli_voice_pairs(self) -> None:
        self.assertEqual(cli.parse_voices(["Zoya=me", "*=original"]), {"zoya": "me", "*": "original"})
        with self.assertRaises(SystemExit):
            cli.parse_voices(["zoya"])

    def test_studio_dub_args_are_checked(self) -> None:
        from kino import ui
        s = config.load(config.CONFIG_DIR / "settings.example.toml")
        with tempfile.TemporaryDirectory() as d:
            proj = Path(d)
            (proj / "run1").mkdir()
            (proj / "run1" / "state.json").write_text('{"pid": "p"}', encoding="utf-8")
            s2 = s.__class__(**{**s.__dict__, "projects_dir": proj})
            self.assertEqual(ui.dub_args({"folder": "run1", "language": "Urdu", "voices": {"zoya": "original"}}, s2),
                             ["dub", "run1", "--to", "Urdu"])
            for bad in ({"folder": "..", "language": "Urdu"}, {"folder": "run1", "language": "Klingon"},
                        {"folder": "run1", "language": "Urdu", "voices": {"zoya": "stranger"}}):
                with self.assertRaises(ValueError):
                    ui.dub_args(bad, s2)


class StudioUploadTests(unittest.TestCase):
    PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32

    def test_upload_checks_bytes_not_names(self) -> None:
        import base64
        from kino import studio
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            ok = studio.save_upload("person", [{"name": "me.png", "data": base64.b64encode(self.PNG).decode()}], root)
            self.assertEqual(len(studio.upload_files("person", ok["id"], root)), 1)
            with self.assertRaises(studio.StudioError):
                studio.save_upload("person", [{"name": "evil.png", "data": base64.b64encode(b"MZ...").decode()}], root)
            with self.assertRaises(studio.StudioError):
                studio.save_upload("secrets", [{"name": "a.png", "data": ""}], root)
            with self.assertRaises(studio.StudioError):
                studio.upload_dir("person", r"..\..\config", root)

    def test_build_args_takes_language_models_and_uploads(self) -> None:
        import base64
        from kino import studio, ui
        s = config.load(config.CONFIG_DIR / "settings.example.toml")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            up = studio.save_upload("person", [{"name": "me.png", "data": base64.b64encode(self.PNG).decode()}], root)
            with mock.patch.object(studio, "UPLOADS", root):
                a = ui.build_args({"idea": "I present my shop", "language": "Roman Urdu", "closeup_model": "same",
                                   "video_model": "ltx25_s6_cq_720", "story_writer": "claude",
                                   "person_upload": up["id"], "person_name": "Abuzar\nKhan"}, s)
        self.assertIn("--language", a)
        self.assertEqual(a[a.index("--closeup-model") + 1], "same")
        self.assertEqual(a[a.index("--person-name") + 1], "Abuzar Khan")
        self.assertIn("--person-image", a)
        cmd = ui.command_text(a)
        self.assertIn('-Language "Roman Urdu"', cmd)
        self.assertIn("-PersonImage", cmd)
        for bad in ({"idea": "x", "language": "Klingon"}, {"idea": "x", "video_model": "rm -rf"},
                    {"idea": "x", "story_writer": "evil"}):
            with self.assertRaises(ValueError):
                ui.build_args(bad, s)

    def test_object_photo_is_not_forced_into_an_ad(self) -> None:
        import base64
        from kino import studio, ui
        s = config.load(config.CONFIG_DIR / "settings.example.toml")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            up = studio.save_upload("product", [{"name": "guitar.png", "data": base64.b64encode(self.PNG).decode()}], root)
            with mock.patch.object(studio, "UPLOADS", root):
                a = ui.build_args({"product_upload": up["id"], "item_mode": "object", "genre": "drama",
                                   "tone": "quiet", "no_style": True}, s)
                with self.assertRaises(ValueError):
                    ui.build_args({"product_upload": up["id"], "item_mode": "evil"}, s)
        self.assertEqual(a[a.index("--item-mode") + 1], "object")
        self.assertNotIn("--product-name", a)          # name is optional now
        self.assertIn("--no-style", a)
        self.assertEqual(a[1], "A short film built around the uploaded photos.")   # no idea typed
        cmd = ui.command_text(a)
        self.assertIn("-ItemMode object", cmd)
        self.assertIn("-NoStyle", cmd)
        self.assertIn("-Genre drama", cmd)

    def test_photo_notes_leave_the_action_to_the_idea(self) -> None:
        n = cli.photo_notes("Abuzar", "", "my guitar")
        self.assertNotIn("talking", n)
        self.assertIn("my guitar (from the uploaded photos) appears", n)

    def test_vertical_copy_of_an_uploaded_video(self) -> None:
        from kino import studio, ui
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            vd = root / "video" / "20261203-120000-video"
            vd.mkdir(parents=True)
            (vd / "talk.mp4").write_bytes(b"x")
            with mock.patch.object(studio, "UPLOADS", root):
                a = ui.shorts_video_args({"video_upload": vd.name, "mode": "crop"})
                with self.assertRaises(ValueError):
                    ui.shorts_video_args({"video_upload": vd.name, "mode": "stretch"})
        self.assertEqual(a[:1] + a[2:5], ["shorts", "--mode", "crop", "--out"])


class JobTests(unittest.TestCase):
    """The Tasks panel: the Studio creates a job file, the child reports into it."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_reporter_writes_stage_progress_and_finish(self) -> None:
        from kino import jobs
        job = jobs.create("dub", "Dub: film -> Hindi", ["dub", "film", "--to", "Hindi"], self.base)
        rep = jobs.Reporter(job["id"], self.base)
        rep.step("Speaking line", 5, 10, 0.35, 0.85, "hello")
        j = jobs.read(job["id"], self.base)
        self.assertEqual((j["stage"], j["status"], j["message"]), ("Speaking line 5/10", "running", "hello"))
        self.assertAlmostEqual(j["progress"], 0.6)
        rep.finish(0, "out.mp4")
        j = jobs.read(job["id"], self.base)
        self.assertEqual((j["status"], j["progress"], j["output"]), ("done", 1.0, "out.mp4"))
        rep.finish(3)
        self.assertEqual(jobs.read(job["id"], self.base)["status"], "needs you")

    def test_reporter_is_silent_outside_the_studio(self) -> None:
        from kino import jobs
        with mock.patch.dict("os.environ", {jobs.ENV: ""}):
            rep = jobs.Reporter(base=self.base)
            rep.stage("x", 0.5)
            rep.finish(1)
        self.assertEqual(jobs.all_jobs(self.base), [])

    def test_log_handler_keeps_the_last_lines_and_errors(self) -> None:
        import logging
        from kino import jobs
        job = jobs.create("dub", "t", [], self.base)
        lg = logging.getLogger("kino.test.jobs")
        h = jobs.JobLogHandler(jobs.Reporter(job["id"], self.base))
        lg.addHandler(h)
        try:
            for i in range(jobs.LOG_LINES + 5):
                lg.warning("line %d", i)
            lg.error("voice engine is down")
        finally:
            lg.removeHandler(h)
        j = jobs.read(job["id"], self.base)
        self.assertEqual(len(j["log"]), jobs.LOG_LINES)
        self.assertTrue(j["log"][-1].endswith("voice engine is down"))
        self.assertEqual(j["error"], "voice engine is down")

    def test_bad_ids_cannot_reach_other_files(self) -> None:
        from kino import jobs
        for bad in (r"..\x", "a/b", "c:x", "", "x.json"):
            with self.assertRaises(ValueError):
                jobs._path(bad, self.base)

    def test_studio_marks_a_vanished_job_stopped_and_can_clear_and_retry(self) -> None:
        from kino import jobs, ui
        j = jobs.create("shorts", "Vertical copy", ["shorts", "a.mp4", "--mode", "blur"], self.base)
        jobs.update(j["id"], self.base, status="running", pid=999999)
        with mock.patch.object(ui.studio, "pid_alive", return_value=False):
            listed = ui.job_list(self.base)
        self.assertEqual(listed[0]["status"], "stopped")
        with mock.patch.object(ui, "start_film", return_value=42) as start:
            self.assertEqual(ui.retry_job(j["id"], mock.Mock(), self.base), 42)
        start.assert_called_once_with(["shorts", "a.mp4", "--mode", "blur"], self.base)
        self.assertEqual(ui.clear_jobs("", self.base), 1)
        self.assertEqual(jobs.all_jobs(self.base), [])

    def test_a_stopped_film_runs_again_as_resume(self) -> None:
        from kino import jobs, ui
        j = jobs.create("new", "Film", ["new", "--idea", "x"], self.base, film="20261203-1200-x")
        jobs.update(j["id"], self.base, status="failed")
        film = self.base / "projects" / "20261203-1200-x"
        film.mkdir(parents=True)
        (film / "state.json").write_text('{"pid": "p1"}', encoding="utf-8")
        with mock.patch.object(ui, "start_film", return_value=7) as start,                 mock.patch.object(ui, "engine_up", return_value=True):
            ui.retry_job(j["id"], mock.Mock(projects_dir=self.base / "projects"), self.base)
        start.assert_called_once_with(["resume", "20261203-1200-x"], self.base)

    def test_job_title_names_kind_and_language(self) -> None:
        from kino import ui
        self.assertEqual(ui.job_title(["dub", "20261203-ghar", "--to", "Hindi"]),
                         "Language change: 20261203-ghar -> Hindi")
        self.assertEqual(ui.job_title(["new", "--title", "Mano Billi"]), "Film: Mano Billi")

    def test_main_records_the_exit_code(self) -> None:
        from kino import jobs
        job = jobs.create("shorts", "t", [], self.base)
        rep = jobs.Reporter(job["id"], self.base)
        with mock.patch.object(jobs, "reporter", return_value=rep),                 mock.patch.object(cli, "cmd_shorts", return_value=1):
            parser = cli.parser()
            with mock.patch.object(cli, "parser") as p:
                ns = parser.parse_args(["shorts", "x.mp4"])
                ns.fn = cli.cmd_shorts
                p.return_value.parse_args.return_value = ns
                self.assertEqual(cli.main(["shorts", "x.mp4"]), 1)
        self.assertEqual(jobs.read(job["id"], self.base)["status"], "failed")


class LogicAndCastTests(unittest.TestCase):
    """3 Dec 2026 fixes: invented cast, said-is-seen rules, photo follow."""

    def test_story_invented_people_and_places_are_registered_first(self) -> None:
        eng = mock.Mock()
        eng.EMOTIONS = ["neutral", "calm", "happy"]
        eng.bible.return_value = {"characters": {"the_main_person": {"emotion_palette": ["neutral"]}},
                                  "locations": {}}
        reply = json.dumps({"bible": {
            "characters": [{"id": "the_main_person"},
                           {"id": "zara", "tier": "supporting", "body": "young woman", "outfit": "red dress",
                            "emotion_palette": ["tender"]}],
            "locations": {"garden_terrace": {"descriptor": "a garden", "lighting": "sunset"}}}})
        added = cli.register_new_cast(eng, "p1", "Here you go: " + reply)
        self.assertEqual(added, ["zara", "garden_terrace"])
        args = eng.create_character.call_args
        self.assertEqual(args.args[1], "zara")
        self.assertIn("tender", args.kwargs["emotions"])
        eng.create_location.assert_called_once_with("p1", "garden_terrace", "a garden", "sunset")
        # the photo person's one-word palette is widened so 'calm' no longer fails the check
        eng.update_character.assert_called_once()
        self.assertIn("calm", eng.update_character.call_args.kwargs["emotion_palette"])

    def test_empty_cast_is_left_to_the_engine(self) -> None:
        eng = mock.Mock()
        eng.bible.return_value = {"characters": {}, "locations": {}}
        self.assertEqual(cli.register_new_cast(eng, "p1", '{"bible": {"characters": [{"id": "x"}]}}'), [])
        eng.create_character.assert_not_called()

    def test_story_rules_carry_the_common_sense(self) -> None:
        text = cli.story_rules("Urdu", False)
        for words in ("WHAT IS SAID IS WHAT WE SEE", "EMPTY", "EACH PERSON APPEARS ONCE", "NAME"):
            self.assertIn(words, text)

    def test_picture_follows_the_photo_only_when_one_is_given(self) -> None:
        from kino import studio
        self.assertEqual(studio.follow_prompt("a beach", "close", 0), "a beach")
        p = studio.follow_prompt("me on a beach", "exact", 2)
        self.assertTrue(p.startswith("Picture 1 shows the main person"))
        self.assertIn("Do not change their face", p)
        self.assertIn("Pictures 2 to 2", p)
        self.assertTrue(p.endswith("me on a beach"))


class HistoryTests(unittest.TestCase):
    """Prompt history: kept in order, and carried into a film that continues another."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_prompts_come_back_newest_first(self) -> None:
        from kino import history
        history.add("film", "Ammi asks who ate the paratha", self.base, film="f1")
        history.add("picture", "a red kite over Lahore", self.base)
        (self.base / "prompts.jsonl").open("a", encoding="utf-8").close()
        with (self.base / "prompts.jsonl").open("a", encoding="utf-8") as fh:
            fh.write("not json\n")                       # a broken line is skipped, not fatal
        got = history.recent(10, root=self.base)
        self.assertEqual([h["kind"] for h in got], ["picture", "film"])
        self.assertEqual(history.recent(10, "film", self.base)[0]["film"], "f1")

    def test_a_sequel_carries_the_earlier_prompts_and_cast(self) -> None:
        from kino import history
        part1 = {"title": "Paratha Case", "idea": "Ammi asks who ate the paratha", "language": "Roman Urdu"}
        cast = history.cast_of({"characters": {"ammi": {"id": "ammi", "name": "Ammi", "body": "woman, 50s",
                                                         "outfit": "green shalwar kameez"},
                                               "product": {"id": "product", "name": "Fizzo"}}})
        items = history.chain(part1, cast)
        part2 = {"title": "Paratha Case 2", "idea": "Ammi finds the crumbs", "history": items}
        items2 = history.chain(part2, cast)
        self.assertEqual([h["title"] for h in items2], ["Paratha Case", "Paratha Case 2"])
        text = history.block(items2)
        self.assertIn("EARLIER IN THIS SERIES", text)
        self.assertIn("Ammi: woman, 50s green shalwar kameez", text)
        self.assertIn("do not retell", text)
        self.assertNotIn("Fizzo", text)                  # the product is not a person
        long = history.chain({"title": "x", "idea": "word " * 2000}, [])
        self.assertLess(len(history.block(long)), 1300)  # one earlier script never floods the prompt

    def test_new_film_after_another_puts_the_history_in_the_idea(self) -> None:
        prev = self.base / "projects" / "20261201-1000-part-1"
        prev.mkdir(parents=True)
        (prev / "state.json").write_text(json.dumps({"pid": "old", "title": "Part 1", "idea": "Zoya loses her cat",
                                                     "stage": "assembled"}), encoding="utf-8")
        s = mock.Mock(projects_dir=self.base / "projects")
        eng = mock.Mock()
        eng.bible.return_value = {"characters": {"zoya": {"id": "zoya", "name": "Zoya", "body": "girl, 8"}}}
        items = cli.earlier_films(eng, s, "20261201-1000-part-1")
        self.assertEqual(items[-1]["prompt"], "Zoya loses her cat")
        self.assertEqual(items[-1]["cast"][0]["name"], "Zoya")
        eng.bible.side_effect = EngineError("offline")
        self.assertEqual(cli.earlier_films(eng, s, "20261201-1000-part-1")[-1]["cast"], [])
        with self.assertRaises(SystemExit):
            cli.earlier_films(eng, s, "no-such-film")

    def test_studio_passes_after_only_for_a_real_film(self) -> None:
        from kino import ui
        prev = self.base / "projects" / "20261201-1000-part-1"
        prev.mkdir(parents=True)
        (prev / "state.json").write_text("{}", encoding="utf-8")
        s = mock.Mock(projects_dir=self.base / "projects", presets={})
        args = ui.build_args({"idea": "part two", "after": "20261201-1000-part-1"}, s)
        self.assertEqual(args[args.index("--after") + 1], "20261201-1000-part-1")
        self.assertIn('-After 20261201-1000-part-1', ui.command_text(args))
        with self.assertRaises(ValueError):
            ui.build_args({"idea": "x", "after": "..\\..\\Windows"}, s)


class ReviewFixTests(unittest.TestCase):
    """Bugs found in the 3 Dec 2026 code review."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_casting_does_not_break_the_progress_reporter(self) -> None:
        # the casting report used to replace the job reporter: "dict has no attribute stage"
        state = {"pid": "p1", "title": "T", "writer": "claude", "stage": "story"}
        eng = mock.Mock()
        eng.project.return_value = {"status": "done", "stage": "done"}
        eng.assemble.return_value = "E:\\out\\T.mp4"
        s = mock.Mock(auto_cast=True, cast_model="zimage", cast_people="", tight_cuts=False, shorts_mode="",
                      notify=False, max_retries=0, poll_s=0, stall_min=0, plates=True, face_retries=0,
                      own_prompts=False, prompt_checks=False, frame_check=False)
        with mock.patch.object(cli.casting, "ensure_cast_refs", return_value={"made": [], "kept": [], "failed": []}), \
                mock.patch.object(cli, "connect_writer"), mock.patch.object(cli, "tell"):
            self.assertEqual(cli.drive(eng, s, state, self.base, story_only=False), 0)
        self.assertEqual(state["stage"], "assembled")

    def test_a_missed_poll_does_not_end_the_render(self) -> None:
        eng = mock.Mock()
        eng.project.side_effect = [{"status": "running"}, EngineError("timed out"),
                                   {"status": "running"}, {"status": "done"}]
        eng.eta.return_value = {"remaining": 1, "eta_min": 5}
        s = mock.Mock(poll_s=0, stall_min=0)
        with mock.patch.object(cli.time, "sleep"):
            self.assertEqual(cli.step_render(eng, s, {"pid": "p1", "title": "T"})["status"], "done")

    def test_only_this_pc_may_drive_the_studio(self) -> None:
        from kino import ui
        self.assertTrue(ui.local_host("127.0.0.1"))
        self.assertTrue(ui.local_host("LOCALHOST"))
        self.assertFalse(ui.local_host("127.0.0.1.evil.com"))
        self.assertFalse(ui.local_host(None))

    def test_open_never_runs_a_program(self) -> None:
        from kino import ui
        s = mock.Mock(projects_dir=self.base)
        bat = self.base / "x.bat"
        bat.write_text("echo hi", encoding="utf-8")
        with mock.patch.object(ui, "REPO", self.base), mock.patch.object(ui.os, "startfile", create=True) as sf:
            with self.assertRaises(ValueError):
                ui.open_path(str(bat), s)
            with self.assertRaises(ValueError):          # a sibling folder that only starts with the same name
                ui.open_path(str(self.base) + "-other", s)
            film = self.base / "film.mp4"
            film.write_bytes(b"x")
            ui.open_path(str(film), s)
            sf.assert_called_once()

    def test_busy_film_refuses_a_second_window(self) -> None:
        from kino import ui
        film = self.base / "f1"
        film.mkdir()
        (film / "state.json").write_text(json.dumps({"pid": "p1", "driver_pid": 1234, "stage": "assembled"}),
                                         encoding="utf-8")
        s = mock.Mock(projects_dir=self.base)
        with mock.patch.object(ui.studio, "driver_alive", return_value=True):
            with self.assertRaises(ValueError):
                ui.resume_film("f1", s)
            with self.assertRaises(ValueError):
                ui.dub_args({"folder": "f1", "language": "Urdu"}, s)

    def test_translator_junk_is_a_dub_error(self) -> None:
        from kino import dub
        for reply in ("no json here", "[1, 2", '{"i": 0}'):
            with self.assertRaises(dub.DubError):
                dub.extract_json(reply)

    def test_job_files_survive_two_writers(self) -> None:
        from kino import jobs
        j = jobs.create("dub", "x", ["dub"], self.base)
        threads = [threading.Thread(target=lambda n=n: [jobs.update(j["id"], self.base, message=str(n))
                                                         for _ in range(20)]) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(jobs.read(j["id"], self.base)["id"], j["id"])
        self.assertEqual(list(self.base.glob("*.tmp")), [])

    def test_second_picture_request_does_not_wait_for_the_first(self) -> None:
        from kino import studio
        gate = threading.Event()

        class Eng:
            def image_files(self) -> list[str]:
                gate.wait(5)                              # the first picture is "rendering"
                return []

        maker = studio.ImageMaker(lambda: Eng(), self.base, timeout_s=1)
        maker.submit("a red kite", "zimage", "square", 1, [])
        t0 = threading.Event()
        threading.Thread(target=lambda: (maker.submit("a blue kite", "zimage", "square", 1, []), t0.set())).start()
        self.assertTrue(t0.wait(2), "the second request hung behind the first picture")
        gate.set()


class SeriesTests(unittest.TestCase):
    """Episodes of one show: plan, next episode, memory, same faces."""

    def setUp(self) -> None:
        from kino import series
        self.series = series
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.patch = mock.patch.object(series, "SERIES", self.base / "series")
        self.patch.start()
        self.projects = self.base / "projects"
        self.projects.mkdir()

    def tearDown(self) -> None:
        self.patch.stop()
        self.tmp.cleanup()

    def plan_reply(self, n: int = 3, script: bool = False) -> str:
        eps = [{"n": i, "title": f"Part {i}", "synopsis": f"Thing {i} happens.", "ends_with": f"end {i}",
                **({"script": f'Zoya: "Line {i}"'} if script else {})} for i in range(1, n + 1)]
        return "Sure!\n" + json.dumps({"logline": "A family and a remote.", "episodes": eps,
                                       "characters": [{"id": "zoya", "name": "Zoya", "body": "8-year-old girl",
                                                       "outfit": "yellow uniform"}, {"id": "bad id!"}],
                                       "places": [{"id": "kitchen", "descriptor": "small kitchen"}]})

    def made(self, data: dict, n: int, stage: str) -> None:
        d = self.projects / f"film{n}"
        d.mkdir()
        (d / "state.json").write_text(json.dumps({"stage": stage}), encoding="utf-8")
        self.series.mark(data, n, film=d.name, title=f"Ep {n}", status="making")

    def test_create_load_and_refuse_bad_names(self) -> None:
        d = self.series.create("Ghar Ki Baatein!", "A Lahore family.", "ur", "", 90)
        self.assertEqual(d["slug"], "ghar-ki-baatein")
        self.assertEqual(self.series.load("ghar-ki-baatein")["premise"], "A Lahore family.")
        with self.assertRaises(self.series.SeriesError):
            self.series.create("Ghar Ki Baatein", "again")
        with self.assertRaises(self.series.SeriesError):
            self.series.load("../etc")
        with self.assertRaises(self.series.SeriesError):
            self.series.create("Empty", "  ")

    def test_plan_is_parsed_and_its_people_join_the_cast(self) -> None:
        d = self.series.create("Show", "premise")
        self.assertIn("EPISODES: 3 (1 to 3)", self.series.plan_prompt(d, 3))
        with self.assertRaises(self.series.SeriesError):
            self.series.plan_prompt(d, 0)
        plan = self.series.parse_plan(self.plan_reply())
        self.series.apply_plan(d, plan)
        self.assertEqual([e["n"] for e in d["plan"]["episodes"]], [1, 2, 3])
        self.assertEqual(list(d["cast"]), ["zoya"])          # the bad id is dropped
        self.assertIn("kitchen", d["places"])
        with self.assertRaises(self.series.SeriesError):
            self.series.parse_plan("no json here")

    def test_full_script_split_keeps_the_lines(self) -> None:
        d = self.series.create("Show", "premise")
        self.assertIn("word for word", self.series.plan_prompt(d, 2, script='Zoya: "Hello"'))
        self.series.apply_plan(d, self.series.parse_plan(self.plan_reply(2, script=True)))
        idea = self.series.episode_idea(d, 2)
        self.assertTrue(idea.startswith('Zoya: "Line 2"'))

    def test_next_episode_and_series_memory(self) -> None:
        d = self.series.create("Show", "premise")
        self.series.apply_plan(d, self.series.parse_plan(self.plan_reply(4)))
        self.assertEqual(self.series.next_number(d, self.projects), 1)
        self.made(d, 1, "assembled")
        self.made(d, 2, "rendering")                         # stopped: no live driver
        self.assertEqual(self.series.episode_status(d["episodes"]["2"], self.projects), "stopped")
        self.assertEqual(self.series.next_number(d, self.projects), 2)
        idea = self.series.episode_idea(d, 3, "Ammi finds it")
        self.assertIn("Episode 3", idea)
        self.assertIn("Notes for this episode: Ammi finds it", idea)
        self.assertIn("Already happened", idea)
        self.assertIn("Thing 2 happens.", idea)
        self.assertIn('Next episode will be "Part 4"', idea)
        self.assertIn("Zoya (zoya): 8-year-old girl", idea)

    def test_planning_again_continues_after_made_episodes(self) -> None:
        d = self.series.create("Show", "premise")
        self.series.apply_plan(d, self.series.parse_plan(self.plan_reply(3)))
        self.made(d, 1, "assembled")
        self.made(d, 2, "assembled")
        self.assertIn("ALREADY MADE (episodes 1-2", self.series.plan_prompt(d, 5))
        self.assertIn("EPISODES: 5 (3 to 7)", self.series.plan_prompt(d, 5))
        self.series.apply_plan(d, self.series.parse_plan(self.plan_reply(5)))
        eps = d["plan"]["episodes"]
        self.assertEqual([e["n"] for e in eps], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(eps[1]["title"], "Part 2")          # made episode keeps its plan
        self.assertEqual(eps[2]["title"], "Part 1")          # new plan starts at 3

    def test_same_faces_carry_over(self) -> None:
        d = self.series.create("Show", "premise")
        work = self.base / "film1"
        (work / "raw" / "cast").mkdir(parents=True)
        (work / "raw" / "cast" / "zoya.png").write_bytes(b"png")
        (work / "raw" / "cast" / "loc_kitchen.png").write_bytes(b"png")
        bible = {"characters": {"zoya": {"id": "zoya", "name": "Zoya", "body": "girl", "outfit": "uniform"},
                                "product": {"id": "product", "name": "Box"}},
                 "locations": [{"id": "kitchen", "descriptor": "kitchen"}]}
        got = self.series.harvest_cast(d, bible, work)
        self.assertEqual(sorted(got), ["kitchen", "zoya"])
        self.assertNotIn("product", d["cast"])
        self.assertEqual(d["cast"]["zoya"]["photo"], "cast/zoya.png")
        eng = mock.Mock()
        eng.create_location.side_effect = EngineError("boom")   # one failure never stops the rest
        self.assertEqual(self.series.seed_cast(eng, "p2", d), ["zoya"])
        eng.create_character.assert_called_once()
        self.assertEqual(eng.upload_character_refs.call_args[0][2][0].name, "zoya.png")

    def test_cli_fills_the_episode_from_the_series(self) -> None:
        d = self.series.create("Show", "premise", "ur", "", 90)
        self.series.apply_plan(d, self.series.parse_plan(self.plan_reply(2)))
        self.series.save(d)
        a = mock.Mock(series="show", episode=0, idea="", idea_file=None, title="", duration=0, language="",
                      preset="")
        s = mock.Mock(projects_dir=self.projects)
        data, n = cli.series_episode(a, s)
        self.assertEqual(n, 1)
        self.assertEqual(a.title, "Show Ep 01 - Part 1")
        self.assertEqual((a.duration, a.language), (90, "ur"))
        self.assertIn("SERIES MEMORY", a.idea)
        a.series = "nope"
        with self.assertRaises(SystemExit):
            cli.series_episode(a, s)

    def test_studio_episode_and_plan_requests(self) -> None:
        from kino import ui
        d = self.series.create("Show", "premise")
        s = mock.Mock(projects_dir=self.projects)
        a = ui.episode_args({"slug": "show", "notes": "--rm everything"}, s)
        self.assertEqual(a[:5], ["new", "--series", "show", "--episode", "1"])
        self.assertIn("rm everything", a)                    # never read as a flag
        self.made(d, 1, "rendering")
        self.series.save(d)
        with mock.patch("kino.studio.driver_alive", return_value=True):
            with self.assertRaises(ValueError):
                ui.episode_args({"slug": "show", "episode": 1}, s)
        with self.assertRaises(ValueError):
            ui.series_plan_args({"slug": "show", "episodes": 81})
        with self.assertRaises(ValueError):
            ui.series_plan_args({"slug": "show", "episodes": 5, "story_file": "..\\x.txt"})
        self.assertEqual(ui.series_plan_args({"slug": "show", "episodes": 5}),
                         ["series", "plan", "show", "--episodes", "5"])
        view = ui.series_view(s)
        self.assertEqual(view[0]["episodes"][0]["status"], "stopped")   # no live driver outside the patch
        with self.assertRaises(ValueError):
            ui.series_photo("show", "zoya")


class LayoutAndRerunTests(unittest.TestCase):
    """One folder layout per film; a dub rerun reuses what it finished."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.w = Path(self.tmp.name) / "film"
        self.w.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_old_folder_is_organized_once_and_state_follows(self) -> None:
        from kino import layout
        w = self.w
        for rel in ("story_prompt.txt", "story_reply_1.txt", "T_tight.mp4", "T_tight.srt", "T_Urdu.mp4",
                    "cast/ali.png", "cast/loc_home.png", "dub/original.m4a", "dub/picture.mp4",
                    "dub/Urdu/Urdu.m4a", "dub/Urdu/tts/000_raw.wav", "run.log.jsonl"):
            (w / rel).parent.mkdir(parents=True, exist_ok=True)
            (w / rel).write_bytes(b"x")
        state = {"stage": "assembled", "tight": str(w / "T_tight.mp4"), "master": "E:\\Kinoloom\\m.mp4",
                 "dubs": {"Urdu": {"video": str(w / "T_Urdu.mp4"), "track": str(w / "dub" / "Urdu" / "Urdu.m4a")}}}
        (w / "state.json").write_text(json.dumps(state), encoding="utf-8")
        self.assertTrue(layout.organize(w, state, dry_run=True))
        self.assertTrue((w / "cast").is_dir())                       # a dry run moves nothing
        layout.organize(w, state)
        for rel in ("story/story_prompt.txt", "story/story_reply_1.txt", "final/T_tight.mp4", "final/T_Urdu.mp4",
                    "raw/cast/ali.png", "raw/cast/loc_home.png", "raw/audio/original.m4a",
                    "work/dub/picture.mp4", "work/dub/Urdu/Urdu.m4a", "work/dub/Urdu/tts/000_raw.wav",
                    "run.log.jsonl", "state.json"):
            self.assertTrue((w / rel).is_file(), rel)
        self.assertFalse((w / "cast").exists() or (w / "dub").exists())
        self.assertEqual(state["tight"], str(w / "final" / "T_tight.mp4"))
        self.assertEqual(state["dubs"]["Urdu"]["track"], str(w / "work" / "dub" / "Urdu" / "Urdu.m4a"))
        self.assertEqual(state["master"], "E:\\Kinoloom\\m.mp4")      # the engine's file is not ours to move
        self.assertEqual(json.loads((w / "state.json").read_text(encoding="utf-8"))["layout"], 1)
        self.assertEqual(layout.organize(w), [])                       # once only

    def test_clips_are_kept_as_links(self) -> None:
        from kino import layout
        src = Path(self.tmp.name) / "engine.mp4"
        src.write_bytes(b"clip")
        n = layout.keep_clips(self.w, [{"shot_id": "s02", "status": "passed", "final_path": str(src)},
                                       {"shot_id": "s01", "status": "failed", "final_path": str(src)}])
        self.assertEqual(n, 1)
        self.assertEqual((self.w / "clips" / "s02.mp4").read_bytes(), b"clip")

    def test_translation_is_reused_and_can_be_corrected_by_hand(self) -> None:
        from kino import dub, voice
        lines = [dub.Line(Path("a.mp4"), 4.0, "zoya", "Hello there", 0.5, 2.0)]
        writer = mock.Mock()
        writer.write.return_value = '[{"i": 0, "say": "Salam", "show": "Salam"}]'
        urdu = voice.lang_for("Urdu")
        dub.translate(lines, urdu, "Urdu script", writer, self.w)
        self.assertEqual(writer.write.call_count, 1)
        f = self.w / "translation.json"
        saved = json.loads(f.read_text(encoding="utf-8"))
        saved["lines"][0]["say"] = "Assalam o alaikum"                # fixed by hand
        f.write_text(json.dumps(saved), encoding="utf-8")
        again = [dub.Line(Path("a.mp4"), 4.0, "zoya", "Hello there", 0.5, 2.0)]
        dub.translate(again, urdu, "Urdu script", writer, self.w)
        self.assertEqual(writer.write.call_count, 1)                   # not asked again
        self.assertEqual(again[0].say, "Assalam o alaikum")
        dub.translate(again, urdu, "Urdu script", writer, self.w, fresh=True)
        self.assertEqual(writer.write.call_count, 2)

    def test_spoken_lines_are_reused_unless_something_changed(self) -> None:
        from kino import dub, voice
        spk = mock.Mock()
        spk.name, spk.model, spk.takes_duration = "voicestudio", "omnivoice", True

        def speak(text, lang, ref, out, **kw):
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"RIFF" + text.encode())
            return out
        spk.speak.side_effect = speak
        mk = lambda say: [dub.Line(Path("a.mp4"), 4.0, "zoya", "x", 0.5, 2.0, say=say, show=say)]
        urdu = voice.lang_for("Urdu")
        with mock.patch.object(dub, "fit", return_value=1.0):
            dub.speak_all(mk("Salam"), urdu, spk, {}, self.w, 1.3)
            dub.speak_all(mk("Salam"), urdu, spk, {}, self.w, 1.3)
            self.assertEqual(spk.speak.call_count, 1)
            dub.speak_all(mk("Shukriya"), urdu, spk, {}, self.w, 1.3)    # new words: spoken again
            self.assertEqual(spk.speak.call_count, 2)
            dub.speak_all(mk("Shukriya"), urdu, spk, {}, self.w, 1.3, fresh=True)
            self.assertEqual(spk.speak.call_count, 3)


class StopTests(unittest.TestCase):
    """Stop must really stop the engine, or say it didn't (3 Dec 2026)."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        d = self.base / "projects" / "f1"
        d.mkdir(parents=True)
        (d / "state.json").write_text(json.dumps({"pid": "p1"}), encoding="utf-8")
        self.s = mock.Mock(projects_dir=self.base / "projects", api_url="http://x", request_timeout_s=5)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_stop_is_confirmed(self) -> None:
        from kino import ui
        eng = mock.Mock()
        eng.project.side_effect = [{"status": "rendering"}, {"status": "stopped"}]
        with mock.patch.object(ui, "Engine", return_value=eng), mock.patch.object(ui, "STOP_WAIT_S", 0):
            ui.stop_film("f1", self.s)
        self.assertEqual(eng.stop.call_count, 2)

    def test_an_engine_that_ignores_stop_is_reported(self) -> None:
        from kino import ui
        eng = mock.Mock()
        eng.project.return_value = {"status": "rendering"}
        eng.stop.side_effect = lambda pid: (_ for _ in ()).throw(EngineError("timed out")) if eng.stop.call_count == 1 else {}
        with mock.patch.object(ui, "Engine", return_value=eng), mock.patch.object(ui, "STOP_WAIT_S", 0):
            with self.assertRaises(ValueError) as cm:
                ui.stop_film("f1", self.s)
        self.assertIn("did not stop", str(cm.exception))
        jobs_dir = self.base / "jobs"
        from kino import jobs
        jid = "20261203-1500-resume-ab12"
        jobs_dir.mkdir()
        (jobs_dir / f"{jid}.json").write_text(json.dumps({"id": jid, "kind": "resume", "film": "f1",
                                                          "status": "running"}), encoding="utf-8")
        with mock.patch.object(ui, "Engine", return_value=eng), mock.patch.object(ui, "STOP_WAIT_S", 0):
            with self.assertRaises(ValueError):
                ui.stop_job(jid, self.s, jobs_dir)
        self.assertIn("window closed, but", jobs.read(jid, jobs_dir)["message"])

    def test_card_stop_ends_a_dub_without_touching_a_finished_film_in_the_engine(self) -> None:
        from kino import ui
        f = self.base / "projects" / "f1" / "state.json"
        f.write_text(json.dumps({"pid": "p1", "stage": "assembled", "driver_pid": 4242}), encoding="utf-8")
        eng = mock.Mock()
        with mock.patch.object(ui, "Engine", return_value=eng),                 mock.patch.object(ui.studio, "pid_alive", return_value=True),                 mock.patch.object(ui, "is_kino", return_value=True),                 mock.patch.object(ui, "kill_tree") as kill:
            ui.stop_running("f1", self.s)
        eng.stop.assert_not_called()                 # a finished film must not become "paused"
        kill.assert_called_once_with(4242)
        f.write_text(json.dumps({"pid": "p1", "stage": "rendering", "driver_pid": 4242}), encoding="utf-8")
        eng.project.return_value = {"status": "stopped"}
        with mock.patch.object(ui, "Engine", return_value=eng),                 mock.patch.object(ui.studio, "pid_alive", return_value=True),                 mock.patch.object(ui, "is_kino", return_value=False),                 mock.patch.object(ui, "kill_tree") as kill:
            ui.stop_running("f1", self.s)
        eng.stop.assert_called_once()
        kill.assert_not_called()                     # that PID is no longer ours


    def test_a_film_still_being_written_just_ends(self) -> None:
        from kino import ui
        (self.base / "projects" / "f1" / "state.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(ui.NotInEngine):
            ui.stop_film("f1", self.s)


class MemoryAndTakeTests(unittest.TestCase):
    STATE = {"active_lease": {"port": 8189},
             "ports": [{"port": 8188, "state": "empty", "busy": False},
                       {"port": 8189, "state": "busy", "busy": True},
                       {"port": 8190, "state": "warm", "busy": False, "model": "qwen21_fast"},
                       {"port": 8199, "state": "empty", "busy": False}]}

    def run_tidy(self, mem, free_mb):
        from kino import memory
        calls = []

        def http(url, body=None, timeout=15):
            calls.append((url, body))
            if url.endswith("/api/gpu/evict"):
                return {"ok": self.evict_ok}
            return self.STATE if url.endswith("/api/gpu/state") else {}

        with mock.patch.object(memory, "_http", side_effect=http), \
                mock.patch.object(memory, "port_memory", return_value=mem), \
                mock.patch.object(memory, "free_ram_mb", return_value=free_mb):
            lines = memory.tidy("http://e")
        return lines, [c[0] for c in calls[1:]]

    def test_frees_only_idle_parts_holding_ram(self):
        lines, urls = self.run_tidy({8188: 20000, 8199: 2700}, free_mb=20000)
        self.assertEqual(urls, ["http://127.0.0.1:8188/free"])
        self.assertEqual(len(lines), 1)

    def test_never_touches_the_busy_part(self):
        _, urls = self.run_tidy({8188: 100, 8189: 28000, 8190: 22000}, free_mb=20000)
        self.assertEqual(urls, [])          # 8190 warm and RAM is fine: left alone

    evict_ok = True

    def test_warm_part_unloaded_through_broker_when_ram_is_low(self):
        _, urls = self.run_tidy({8190: 22000}, free_mb=2000)
        self.assertEqual(urls, ["http://e/api/gpu/evict", "http://127.0.0.1:8190/free"])

    def test_warm_part_left_alone_when_broker_refuses(self):
        self.evict_ok = False
        lines, urls = self.run_tidy({8190: 22000}, free_mb=2000)
        self.assertEqual((lines, urls), ([], ["http://e/api/gpu/evict"]))

    def test_engine_down_is_quiet(self):
        from kino import memory
        with mock.patch.object(memory, "_http", side_effect=OSError("refused")):
            self.assertEqual(memory.tidy("http://e"), [])

    def test_keeper_waits_between_passes(self):
        from kino import memory
        k = memory.Keeper("http://e", every_s=60)
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(memory, "STAMP", str(Path(d) / "stamp")), \
                mock.patch.object(memory, "tidy", return_value=[]) as t:
            k.tick()
            k.tick()
            k2 = memory.Keeper("http://e", every_s=60)     # another window, same minute
            k2.tick()
        self.assertEqual(t.call_count, 1)

    def vs(self):
        from kino import voice
        v = voice.VoiceStudioHttp("auto", exe=r"C:\VS\VoiceStudio.exe", wait_s=0)
        return voice, v

    def test_dub_opens_voicestudio_only_when_closed_and_closes_it_after(self):
        voice, v = self.vs()
        with mock.patch.object(v, "locate", side_effect=[False, True]), \
                mock.patch.object(voice, "launch_voicestudio", return_value=4242), \
                mock.patch.object(voice.atexit, "register"):
            self.assertEqual(v.ready(), "")
        self.assertEqual(v.opened, 4242)
        with mock.patch.object(voice, "other_dubs_running", return_value=False), \
                mock.patch.object(voice, "close_voicestudio", return_value=True) as c:
            v.close()
            v.close()                                   # second call: nothing left to close
        c.assert_called_once_with(4242)

    def test_app_the_user_opened_is_never_closed(self):
        voice, v = self.vs()
        with mock.patch.object(v, "locate", return_value=True), \
                mock.patch.object(voice, "launch_voicestudio") as launch, \
                mock.patch.object(voice, "close_voicestudio") as c:
            v.ready()
            v.close()
        launch.assert_not_called()
        c.assert_not_called()

    def test_app_stays_open_while_another_dub_uses_it(self):
        voice, v = self.vs()
        v.opened = 77
        with mock.patch.object(voice, "other_dubs_running", return_value=True), \
                mock.patch.object(voice, "close_voicestudio") as c:
            v.close()
        c.assert_not_called()

    def test_studio_status_check_never_opens_the_app(self):
        from kino import ui
        s = config.load()
        with mock.patch("kino.voice.VoiceStudioHttp.locate", return_value=False), \
                mock.patch("kino.voice.launch_voicestudio") as launch:
            st = ui.voice_status(s)
        launch.assert_not_called()
        self.assertIn("opens it by itself", st["missing"])

    def test_kino_check_does_not_match_the_engine(self):
        from kino import studio
        self.assertTrue(studio.is_kino_command(r"C:\Python311\python.exe -m kino new --idea x"))
        self.assertFalse(studio.is_kino_command(r'"E:\Kinoloom\tools\python\python.exe" -m uvicorn api:app'))
        self.assertFalse(studio.is_kino_command(r"E:\Kinoloom\ComfyUI_LTX\main.py --port 8189"))

    def test_organize_skips_a_locked_file_and_tries_again(self):
        from kino import layout
        with tempfile.TemporaryDirectory() as t:
            w = Path(t)
            (w / "Film.mp4").write_bytes(b"v")
            (w / "story_prompt.txt").write_text("p")
            st = {"film": str(w / "Film.mp4")}
            (w / "state.json").write_text(json.dumps(st))
            real = Path.replace

            def locked(self, target):
                if self.name == "Film.mp4":
                    raise PermissionError("in use")
                return real(self, target)

            with mock.patch.object(Path, "replace", locked):
                moved = layout.organize(w, st)
            self.assertEqual([a.name for a, _ in moved], ["story_prompt.txt"])
            self.assertNotIn(layout.DONE_MARK, st)          # not marked done: retried next time
            self.assertEqual(st["film"], str(w / "Film.mp4"))
            layout.organize(w, st)
            self.assertEqual(st["film"], str(w / "final" / "Film.mp4"))
            self.assertEqual(st[layout.DONE_MARK], layout.VERSION)

    def test_organize_leaves_a_folder_without_state_alone(self):
        from kino import layout
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "x.mp4").write_bytes(b"v")
            self.assertEqual(layout.organize(Path(t)), [])
            self.assertFalse((Path(t) / "state.json").exists())

    def test_take_line(self):
        self.assertEqual(cli.take_line(None), "")
        t = {"shots": ["s01_003", "s01_004"], "done": 6, "total": 9, "step": "finish_F0_l2"}
        self.assertEqual(cli.take_line(t), "take s01_003-s01_004: step 7 of 9 (full-quality pass, link 2)")

    def test_take_progress_picks_this_projects_running_take(self):
        from kino.engine import Engine
        eng = Engine.__new__(Engine)
        items = {"items": [
            {"type": "chain", "status": "rendering", "origin": {"project": "other"}, "plan": []},
            {"type": "chain", "status": "completed", "origin": {"project": "p"}, "plan": []},
            {"type": "chain", "status": "rendering", "origin": {"project": "p", "shots": ["a", "b"]},
             "plan": [{"id": "draft_l1", "state": "done"}, {"id": "draft_l2", "state": "running"}]}]}
        with mock.patch.object(Engine, "_call", return_value=items):
            self.assertEqual(eng.take_progress("p"),
                             {"shots": ["a", "b"], "done": 1, "total": 2, "step": "draft_l2"})


class ExtrasTests(unittest.TestCase):
    """Banners, subtitles, caption and logo (kino.extras) and the script's own words
    as subtitles (tighten.srt_for with texts)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pic = self.tmp / "banner.png"
        self.pic.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)

    def test_subtitles_use_the_script_not_whisper(self):
        from kino import tighten
        w1 = tighten.Window(1.0, 4.0, [(1.2, 1.6, "फोज"), (1.7, 2.6, "सावधा")])
        w2 = tighten.Window(0.0, 3.0, [])                      # no speech heard: the whole window
        srt = tighten.srt_for([w1, w2], texts=["Fauj! Saavdhaan!", "Bilal aaya"])
        self.assertIn("Fauj! Saavdhaan!", srt)
        self.assertNotIn("फोज", srt)
        self.assertIn("00:00:00,200 --> 00:00:01,600", srt)    # 1.2-1.0 to 2.6-1.0
        self.assertIn("00:00:03,000 --> 00:00:06,000\nBilal aaya", srt)
        # no script for a clip: no caption for it, never Whisper's guess
        self.assertEqual(tighten.srt_for([w1], texts=[""]), "")
        # no script at all (someone's own video): Whisper's words
        self.assertIn("फोज", tighten.srt_for([w1]))

    def test_long_script_line_splits_into_cards_in_order(self):
        from kino import tighten
        w = tighten.Window(0.0, 5.0, [(0.0, 0.5, "a"), (3.5, 4.0, "b")])
        srt = tighten.srt_for([w], max_words=3, texts=["one two three four five six"])
        self.assertEqual(srt.count("-->"), 2)
        self.assertLess(srt.index("one two three"), srt.index("four five six"))

    def test_windows_round_trip(self):
        from kino import tighten
        f = self.tmp / "w.json"
        tighten.save_windows([tighten.Window(0.5, 2.0, [(0.6, 1.0, "x")])], f)
        w = tighten.load_windows(f)[0]
        self.assertEqual((w.start, w.end, w.words), (0.5, 2.0, [(0.6, 1.0, "x")]))

    def test_script_settings_are_read_and_removed(self):
        from kino import extras
        text = ('Title: Zehni Thakan\nExtras:\nSubtitles: on\nCaption: "Ayesha Khan, Psychologist"\n'
                "Caption position: bottom\nEnd picture: my banner\nRabia (soft): \"Salaam.\"")
        clean, found = extras.script_extras(text)
        self.assertEqual(found, {"subtitles": True, "caption": "Ayesha Khan, Psychologist", "caption_pos": "bottom"})
        self.assertNotIn("Subtitles", clean)
        self.assertNotIn("End picture", clean)
        self.assertIn('Rabia (soft): "Salaam."', clean)
        self.assertEqual(extras.script_extras("Captions: off")[1], {"subtitles": False})
        self.assertEqual(extras.script_extras("A plain idea")[1], {})

    def test_check_refuses_bad_values(self):
        from kino import extras
        for bad in ({"outro": str(self.tmp / "missing.png")}, {"outro": str(self.pic), "outro_s": 40},
                    {"caption_pos": "middle"}, {"logo": str(self.tmp / "x.gif")}, {"logo_pos": "centre"}):
            with self.assertRaises(extras.ExtrasError, msg=bad):
                extras.Extras.from_dict(bad)
        ok = extras.Extras.from_dict({"outro": str(self.pic), "caption": "  a\n b ", "unknown": 1})
        self.assertEqual(ok.caption, "a\nb")   # lines are kept (a contact strip), spaces tidied
        self.assertTrue(ok.any())
        self.assertFalse(extras.Extras().any())

    def test_command_puts_banner_after_the_film_and_text_on_it(self):
        from kino import extras
        ex = extras.Extras(outro=str(self.pic), outro_s=4, logo=str(self.pic))
        info = extras.Probe(1080, 1920, 24.0, 20.0, True)
        cmd = extras.build_command(Path("in.mp4"), Path("out.mp4"), ex, info, "text.ass")
        graph = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("ass=text.ass", graph)
        self.assertIn("overlay=W-w-", graph)                  # logo top right
        self.assertIn("[mv][ma0][outv][outa]concat=n=2:v=1:a=1[v][a]", graph)
        self.assertTrue(graph.endswith("[a]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[ao]"))
        self.assertIn("-loop", cmd)                            # the picture is held for its seconds
        self.assertEqual(cmd[-1], "out.mp4")

    def test_ass_sizes_follow_the_video_and_escape_braces(self):
        from kino import extras
        tall = extras.ass_file(1080, 1920, 10, [(0, 1, "a {b}")], "Credit", "bottom")
        self.assertIn("PlayResY: 1920", tall)
        self.assertIn("a (b)", tall)
        self.assertIn(",Cap,,0,0,0,,{\\fad(500,0)}Credit", tall)

    def test_package_skips_videos_without_subtitles_when_only_subtitles_chosen(self):
        from kino import extras
        film = self.tmp / "Film_master.mp4"
        tight = self.tmp / "Film_tight.mp4"
        short = self.tmp / "Film_tight_shorts.mp4"
        for f in (film, tight, short):
            f.write_bytes(b"x")
        (self.tmp / "Film_tight.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
        state = {"film": str(film), "tight": str(tight), "shorts": str(short), "extras": {"subtitles": True}}
        done = []
        with mock.patch.object(extras, "apply", side_effect=lambda v, ex: done.append(v.name) or v):
            extras.package_film(state)
        self.assertEqual(done, ["Film_tight.mp4", "Film_tight_shorts.mp4"])  # the shorts uses the tight .srt
        with mock.patch.object(extras, "apply", side_effect=AssertionError("redone")):
            extras.package_film(state)                         # nothing changed: nothing made again

    def test_flags_merge_drop_and_clear(self):
        import argparse
        p = argparse.ArgumentParser()
        p.add_argument("--clear", action="store_true")
        cli.extras_args(p)
        w = self.tmp / "film"
        wd = cli.extras_dir(w)
        cur = cli.extras_from_args(p.parse_args(["--outro", str(self.pic), "--caption", "Hi"]), wd, None)
        self.assertTrue(Path(cur["outro"]).is_file())
        self.assertEqual(Path(cur["outro"]).parent, w / "raw" / "extras")   # kept with the film
        self.assertIsNone(cli.extras_from_args(p.parse_args([]), wd, cur))   # no flag: unchanged
        kept = cli.extras_from_args(p.parse_args(["--subtitles", "--drop", "caption"]), wd, cur)
        self.assertEqual((kept["caption"], kept["subtitles"], Path(kept["outro"]).name), ("", True, "outro.png"))
        self.assertEqual(cli.extras_from_args(p.parse_args(["--clear"]), wd, cur), {})
        with self.assertRaises(SystemExit):
            cli.extras_from_args(p.parse_args(["--outro", str(self.tmp / "nope.png")]), wd, None)

    def test_studio_extras_flags(self):
        from kino import studio, ui
        up = studio.save_upload("extra", [{"name": "b.png", "data": "iVBORw0KGgowMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMA=="}], root=self.tmp)
        with mock.patch.object(studio, "UPLOADS", self.tmp):
            a = ui.extras_flags({"outro_upload": up["id"], "outro_s": 5, "subtitles": True,
                                 "caption": "Hi", "caption_pos": "bottom"})
        self.assertEqual(a[0], "--outro")
        self.assertEqual(a[2:], ["--outro-s", "5", "--subtitles", "--subtitle-style", "classic", "--caption", "Hi",
                                 "--caption-pos", "bottom"])
        with mock.patch.object(studio, "UPLOADS", self.tmp):
            b = ui.extras_flags({"side_upload": up["id"], "side_size": "large", "hook": "Wait!", "progress": True,
                                 "loudness": False, "cover": "frame", "cover_text": "Big words", "posting": True})
        self.assertEqual(b[2:], ["--side-pos", "bottom-right", "--side-size", "large", "--progress", "--posting",
                                 "--no-loudness", "--hook", "Wait!", "--cover-text", "Big words", "--hook-s", "3",
                                 "--cover", "frame"])
        self.assertIn("--cta-s", ui.extras_flags({"cta": "Part 2", "cta_s": 5.0}))
        self.assertEqual(ui.extras_flags({"cta": "Part 2", "cta_s": 5.0})[-2:], ["--cta-s", "5"])
        with self.assertRaises(ValueError):
            ui.extras_flags({"hook": "x", "hook_s": 30})
        with self.assertRaises(ValueError):
            ui.extras_flags({"cover": "picture"})              # a cover from a picture needs the picture
        for bad in ({"intro_upload": "..\\..\\x"}, {"caption": "x", "caption_pos": "left"},
                    {"outro_upload": up["id"], "outro_s": 99}):
            with self.assertRaises((ValueError, studio.StudioError)), mock.patch.object(studio, "UPLOADS", self.tmp):
                ui.extras_flags(bad)
        self.assertEqual(ui.extras_flags(None), [])

    def test_studio_card_says_off_and_drops_outright(self):
        from kino import ui
        s = mock.Mock(projects_dir=self.tmp)
        (self.tmp / "f1").mkdir()
        (self.tmp / "f1" / "state.json").write_text("{}", encoding="utf-8")
        with mock.patch.object(ui, "film_busy", return_value=False):
            a = ui.extras_job_args({"folder": "f1", "extras": {"outro_remove": True, "caption": ""}}, s)
        self.assertEqual(a, ["extras", "f1", "--no-subtitles", "--no-progress", "--no-posting", "--no-polish",
                             "--no-clean-voice", "--loudness", "--cover", "none", "--drop", "outro", "caption", "hook",
                             "cta", "cover_text", "brand", "channel_name"])
        with mock.patch.object(ui, "film_busy", return_value=True), self.assertRaises(ValueError):
            ui.extras_job_args({"folder": "f1", "extras": {}}, s)


class MoreExtrasTests(unittest.TestCase):
    """Side picture, hook, end text, progress bar, music, loudness, covers, posting text, series."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pic = self.tmp / "p.png"
        self.pic.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
        self.song = self.tmp / "s.mp3"
        self.song.write_bytes(b"ID3" + b"0" * 32)

    def test_graph_has_side_picture_bar_music_and_level(self):
        from kino import extras
        ex = extras.Extras(side=str(self.pic), side_pos="bottom-left", progress=True, music=str(self.song))
        cmd = extras.build_command(Path("in.mp4"), Path("o.mp4"), ex, extras.Probe(1080, 1920, 24.0, 20.0, True), None)
        g = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("pad=iw+", g)                                   # the white frame
        self.assertIn("overlay=38:H-h-250", g)                        # bottom-left, above a Short's buttons
        self.assertIn("overlay=x=-w+w*t/20.000", g)                   # the bar fills with time
        self.assertIn("sidechaincompress", g)                         # music ducks under speech
        self.assertIn("-stream_loop", cmd)
        self.assertIn("loudnorm", g)

    def test_text_moves_clear_of_the_side_picture(self):
        from kino import extras
        ex = extras.Extras(side=str(self.pic))
        box, _, edge = extras.side_box(ex, 1080, 1920)
        tall = extras.ass_file(1080, 1920, 10, [(0, 1, "x")], "", "top", side=(box, "bottom-right", edge))
        self.assertIn(f",{edge + box + 22},1\nStyle: Cap", tall)       # subtitles lifted above it
        wide = extras.ass_file(1280, 720, 10, [(0, 1, "x")], "", "top", side=(240, "bottom-right", 25))
        self.assertIn(",2,290,290,50,1", wide)                         # narrower, same height

    def test_hook_and_end_text_times(self):
        from kino import extras
        a = extras.ass_file(1280, 720, 20.0, [], "", "top", hook="Wait!", hook_s=3, cta="Follow", cta_s=3)
        self.assertIn("Dialogue: 3,0:00:00.00,0:00:03.00,Hook", a)
        self.assertIn("Dialogue: 3,0:00:17.00,0:00:21.00,Cta", a)

    def test_check_rules(self):
        from kino import extras
        bad = ({"logo": str(self.pic), "side": str(self.pic), "logo_pos": "top-left", "side_pos": "top-left"},
               {"side": str(self.pic), "side_size": "huge"}, {"music": str(self.pic)},
               {"music": str(self.song), "music_level": "max"}, {"cover": "picture"}, {"hook": "x", "hook_s": 30})
        for d in bad:
            with self.assertRaises(extras.ExtrasError, msg=d):
                extras.Extras.from_dict(d)
        only_cover = extras.Extras.from_dict({"cover": "frame"})
        self.assertTrue(only_cover.any())
        self.assertFalse(only_cover.video_changes())                  # no video copy for a cover alone

    def test_script_block_with_all_settings(self):
        from kino import extras
        _, found = extras.script_extras("Hook text: Aap bhi thake ho?\nEnd text: Follow karein\nProgress bar: on\n"
                                        "Cover text: Zehni Thakan\nPosting text: yes\nSide picture: the doctor")
        self.assertEqual(found, {"hook": "Aap bhi thake ho?", "cta": "Follow karein", "progress": True,
                                 "cover_text": "Zehni Thakan", "cover": "frame", "posting": True})

    def test_posting_reply_is_cleaned(self):
        from kino import extras
        p = extras.parse_posting('ok {"title": "Zehni Thakan  kya hai", "description": "D", '
                                 '"hashtags": ["mentalhealth", "#shorts", "zehni thakan"]}')
        self.assertEqual(p["title"], "Zehni Thakan kya hai")
        self.assertEqual(p["hashtags"], ["#mentalhealth", "#shorts", "#zehnithakan"])
        with self.assertRaises(extras.ExtrasError):
            extras.parse_posting("no json here")
        self.assertIn("(Latin letters, as spoken)", extras.posting_prompt({"language": "Roman Urdu", "idea": "x"}))

    def test_posting_text_made_once(self):
        w = self.tmp / "film"
        s = mock.Mock(story_writer="", writer="claude", claude_model="", codex_model="", writer_timeout_s=5)
        s.ollama_kwargs.return_value = {}
        state = {"title": "T", "idea": "x", "language": "Urdu"}
        fake = mock.Mock()
        fake.write.return_value = '{"title": "T", "description": "D", "hashtags": ["#a"]}'
        with mock.patch.object(cli.writers, "make", return_value=fake):
            notes = []
            cli.make_posting(s, state, w, notes)
            cli.make_posting(s, state, w, notes)
        self.assertEqual(fake.write.call_count, 1)
        self.assertEqual(notes, [])
        self.assertIn("TITLE\nT", Path(state["posting"]).read_text(encoding="utf-8"))

    def test_audio_upload_is_sniffed(self):
        from kino import studio
        self.assertEqual(studio.sniff_audio(b"ID3\x04"), ".mp3")
        self.assertEqual(studio.sniff_audio(b"RIFF1234WAVE"), ".wav")
        self.assertEqual(studio.sniff_audio(b"\x00\x00\x00\x20ftypM4A "), ".m4a")
        self.assertEqual(studio.sniff_audio(b"\x89PNG"), "")
        up = studio.save_upload("music", [{"name": "a.mp3", "data": "SUQzBAAAAAAAAA=="}], root=self.tmp)
        self.assertEqual(len(studio.upload_files("music", up["id"], root=self.tmp)), 1)
        with self.assertRaises(studio.StudioError):
            studio.save_upload("music", [{"name": "x.png", "data": "iVBORw0KGgowMDAwMDAwMA=="}], root=self.tmp)

    def test_series_extras_reach_new_episodes(self):
        import argparse
        p = argparse.ArgumentParser()
        cli.extras_args(p)
        show = {"extras": {"outro": str(self.pic), "subtitles": True}}
        w = self.tmp / "ep1"
        got = cli.series_film_extras(p.parse_args([]), w, show)
        self.assertTrue(got["subtitles"])
        self.assertEqual(Path(got["outro"]).parent, w / "raw" / "extras")     # copied into the episode
        mine = cli.series_film_extras(p.parse_args(["--no-subtitles", "--hook", "Ep 2!"]), self.tmp / "ep2", show)
        self.assertEqual((mine["subtitles"], mine["hook"]), (False, "Ep 2!"))
        self.assertTrue(Path(mine["outro"]).is_file())                          # the series banner stays
        self.assertEqual(cli.series_film_extras(p.parse_args([]), self.tmp / "ep3", None), {})

    def test_studio_saves_series_extras(self):
        from kino import series, ui
        root = self.tmp / "series"
        with mock.patch.object(series, "SERIES", root):
            d = series.create("Ghar", "A family.")
            new = ui.series_extras({"slug": d["slug"], "extras": {"subtitles": True, "hook": "Dekho!"}})
            self.assertEqual((new["subtitles"], new["hook"], new["cover"]), (True, "Dekho!", ""))
            self.assertEqual(series.load(d["slug"])["extras"]["hook"], "Dekho!")
            with self.assertRaises(ValueError):
                ui.series_extras({"slug": d["slug"], "extras": {"hook_s": "x", "cover": "picture"}})


class BrandTests(unittest.TestCase):
    """Watermark, channel icon end card, pop subtitles, polish, clean voice, the brand kit."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pic = self.tmp / "p.png"
        self.pic.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)

    def test_checks(self):
        from kino import extras
        for bad in ({"endcard": "middle"}, {"endcard_s": 30}, {"logo_opacity": 5}, {"subtitle_style": "neon"},
                    {"channel_icon": str(self.tmp / "none.png")},
                    {"brand": "@me", "side": str(self.pic), "side_pos": "top-right"}):
            with self.assertRaises(extras.ExtrasError, msg=str(bad)):
                extras.Extras.from_dict(bad)
        ex = extras.Extras.from_dict({"brand": "  @me   now ", "subscribe_text": "x" * 50})
        self.assertEqual((ex.brand, len(ex.subscribe_text)), ("@me now", 24))
        self.assertTrue(ex.video_changes())
        self.assertFalse(extras.Extras(subtitle_style="pop").video_changes())   # a style alone changes nothing

    def test_graph_has_watermark_end_card_polish_and_clean_voice(self):
        from kino import extras
        ex = extras.Extras(logo=str(self.pic), logo_opacity=60, channel_icon=str(self.pic), polish=True,
                           clean_voice=True)
        cmd = extras.build_command(Path("in.mp4"), Path("o.mp4"), ex, extras.Probe(1080, 1920, 24.0, 20.0, True), None)
        g = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("colorchannelmixer=aa=0.60", g)                  # see-through watermark
        self.assertIn("overlay=W-w-38:115", g)                         # under a Short's top buttons
        self.assertIn("fade=t=in:st=16.000:d=0.45:alpha=1", g)         # icon fades in 4 s before the end
        self.assertIn("enable='gte(t,16.000)'", g)
        self.assertIn("eq=contrast=1.04", g)
        self.assertIn("afftdn", g)
        self.assertIn("afade=t=out:st=19.880", g)                      # no click at the end

    def test_text_layer_brand_end_card_and_pop(self):
        from kino import extras
        ex = extras.Extras(brand="@me", channel_icon=str(self.pic), channel_name="Choti Fauj", logo_opacity=80)
        card = extras.endcard_box(ex, 1280, 720, 20.0)
        brand = extras.brand_spot(ex, 1280, 720, 0)
        self.assertEqual(brand[1:4], (1255, 25, 9))                    # top-right corner, right aligned
        a = extras.ass_file(1280, 720, 20.0, [(0, 2, "Aaj ka mission")], "", "top", cta="Follow", style="pop",
                            brand=brand, endcard=card)
        self.assertIn("{\\kf", a)                                       # word by word
        self.assertIn("\\alpha&H33&}@me", a)
        self.assertIn(",Dim,", a)
        self.assertIn("Choti Fauj", a)
        self.assertIn("}Subscribe", a)
        self.assertIn("Style: Cta,Arial,45,&H00FFFFFF,&H00FFFFFF,&H00000000,&HA0000000,-1,0,0,0,100,100,0,0,3,14,0,8,", a)
        corner = extras.endcard_box(extras.Extras(channel_icon=str(self.pic), endcard="corner", logo=str(self.pic)),
                                    1280, 720, 20.0)
        self.assertEqual(corner["corner"], "top-left")                 # the watermark has top-right

    def test_script_lines(self):
        from kino import extras
        text, found = extras.script_extras("A scene.\nWatermark: @ChotiFauj\nChannel name: Choti Fauj\n"
                                           "Subtitle style: pop\nPolish: on\nClean voice: yes\nChannel icon: mine")
        self.assertEqual(text, "A scene.")
        self.assertEqual(found, {"brand": "@ChotiFauj", "channel_name": "Choti Fauj", "subtitle_style": "pop",
                                 "subtitles": True, "polish": True, "clean_voice": True})

    def test_brand_kit_under_series_under_flags(self):
        import argparse
        from kino import brand
        p = argparse.ArgumentParser()
        cli.extras_args(p)
        kit = {"logo": str(self.pic), "brand": "@me", "polish": True}
        show = {"extras": {"outro": str(self.pic), "logo": "", "polish": False, "subtitles": True}}
        got = cli.series_film_extras(p.parse_args(["--watermark", "@ep"]), self.tmp / "ep", show, kit)
        self.assertEqual((got["brand"], got["polish"], got["subtitles"]), ("@ep", True, True))
        self.assertTrue(Path(got["logo"]).is_file() and Path(got["outro"]).is_file())
        self.assertEqual(brand.overlay({"a": 1}, {"zz": 2}), {"a": 1})   # unknown keys ignored

    def test_named_kits_default_none_and_remove(self):
        from kino import brand
        root = self.tmp / "brand"
        self.assertEqual(brand.resolve(None, root), ("", {}))           # no kits: nothing added
        brand.save("My channel", {"brand": "@me"}, root)
        brand.save("Dr Rabia clinic", {"brand": "@rabia"}, root)
        self.assertEqual(brand.resolve(None, root), ("", {}))           # kits but no default: still nothing
        brand.set_default("My channel", root)
        self.assertEqual(brand.resolve(None, root), ("my-channel", {"brand": "@me"}))
        self.assertEqual(brand.resolve("Dr Rabia clinic", root)[1], {"brand": "@rabia"})
        self.assertEqual(brand.resolve("none", root), ("", {}))
        with self.assertRaises(brand.BrandError):
            brand.resolve("nobody", root)
        self.assertEqual([k["default"] for k in brand.kits(root)], [False, True])
        brand.save("dr-rabia-clinic", {"brand": "@rabia2"}, root, title="Rabia's clinic")
        self.assertEqual(brand.get("dr-rabia-clinic", root)["name"], "Rabia's clinic")
        moved = brand.remove("My channel", root)
        self.assertTrue((moved / "kit.json").is_file())                  # moved aside, not deleted
        self.assertEqual(brand.default(root), "")
        with self.assertRaises(brand.BrandError):
            brand.slug_of("none")

    def test_old_single_kit_becomes_my_brand(self):
        from kino import brand
        root = self.tmp / "brand"
        root.mkdir()
        (root / "brand.json").write_text('{"brand": "@me"}', encoding="utf-8")
        self.assertEqual(brand.resolve(None, root), ("my-brand", {"brand": "@me"}))

    def test_film_kit_choice(self):
        import argparse
        from kino import brand
        root = self.tmp / "brand"
        with mock.patch.object(brand, "BRAND", root):
            brand.save("Mine", {"brand": "@me"})
            brand.save("Client", {"brand": "@c"})
            brand.set_default("Mine")
            ns = lambda **k: argparse.Namespace(**{"brand_kit": None, "no_brand_kit": False, **k})
            self.assertEqual(cli.film_kit(ns(), None)[0], "mine")
            self.assertEqual(cli.film_kit(ns(), {"brand_kit": "client"})[0], "client")   # the series' kit
            self.assertEqual(cli.film_kit(ns(brand_kit="mine"), {"brand_kit": "client"})[0], "mine")
            self.assertEqual(cli.film_kit(ns(no_brand_kit=True), None), ("", {}))
            self.assertEqual(cli.film_kit(ns(), {"brand_kit": "none"}), ("", {}))
            with self.assertRaises(SystemExit):
                cli.film_kit(ns(brand_kit="gone"), None)

    def test_framing_note_for_writers(self):
        from kino import extras
        self.assertEqual(extras.framing_note(extras.Extras()), "")
        n = extras.framing_note(extras.Extras(brand="@me", logo_pos="top-left", channel_icon=str(self.pic)))
        self.assertIn("top left corner", n)
        self.assertIn("Never write text", n)
        self.assertIn("last shot is calm", n)
        self.assertIn("channel end card over the last 4 seconds in the middle", n)

    def test_picture_purpose(self):
        from kino import studio
        self.assertIn("No text", studio.PURPOSES["cover"])
        self.assertEqual(studio.PURPOSES[""], "")

    def test_studio_flags(self):
        from kino import ui
        f = ui.extras_flags({"brand": "@me", "logo_opacity": 60, "channel_icon_have": True, "endcard": "corner",
                             "endcard_s": 5, "subscribe_text": "", "subtitles": True, "subtitle_style": "pop",
                             "polish": True})
        for part in (["--watermark", "@me"], ["--logo-opacity", "60"], ["--endcard", "corner"],
                     ["--subscribe-text", ""], ["--subtitle-style", "pop"]):
            self.assertIn(part, [f[i:i + 2] for i in range(len(f))])
        self.assertIn("--polish", f)
        with self.assertRaises(ValueError):
            ui.extras_flags({"brand": "x", "logo_opacity": 55})
        c = ui.card_flags({"channel_icon_remove": True})
        self.assertIn("--no-clean-voice", c)
        self.assertEqual(c[c.index("--drop") + 1], "channel_icon")
        self.assertIn('-Watermark "@me"', ui.command_text(["new", "x", "--watermark", "@me"]))
        with mock.patch.object(ui.brand, "BRAND", self.tmp / "kit"):
            ks = ui.brand_action({"action": "save", "name": "Dr Rabia", "default": True,
                                  "extras": {"brand": "@kit", "polish": True}})
            self.assertEqual((ks[0]["slug"], ks[0]["default"], ks[0]["extras"]["brand"]), ("dr-rabia", True, "@kit"))
            with self.assertRaises(ValueError):           # same name again as a new kit
                ui.brand_action({"action": "save", "name": "Dr Rabia", "extras": {}})
            ks = ui.brand_action({"action": "save", "slug": "dr-rabia", "name": "Dr Rabia", "default": False,
                                  "extras": {"brand": "@kit2"}})
            self.assertEqual((ks[0]["default"], ks[0]["extras"]["brand"]), (False, "@kit2"))
            a = ui.build_args({"preset": "", "idea": "x", "extras": {"kit": "dr-rabia"}}, mock.Mock(presets={}, projects_dir=self.tmp))
            self.assertIn(["--brand-kit", "dr-rabia"], [a[i:i + 2] for i in range(len(a))])
            with self.assertRaises(ValueError):
                ui.kit_choice({"kit": "gone"})
            self.assertEqual(ui.brand_action({"action": "remove", "name": "dr-rabia"}), [])


if __name__ == "__main__":
    unittest.main()


class PeopleTests(unittest.TestCase):
    """Two or three real people from photos in one video (3 Dec 2026)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        for n in ("ayesha.jpg", "mehwish.png", "x.jpg"):
            (self.d / n).write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 20)

    def tearDown(self):
        self.tmp.cleanup()

    def ns(self, **kw):
        import argparse
        base = dict(person_image=None, person_name="", person_desc="", cast_person=None, cast_look=None)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_collect_two_people_with_looks(self):
        a = self.ns(cast_person=[["Ayesha", str(self.d / "ayesha.jpg")], ["Mehwish", str(self.d / "mehwish.png")]],
                    cast_look=["Mehwish=woman of 25, thin glasses"])
        people = cli.collect_people(a)
        self.assertEqual([p[0] for p in people], ["Ayesha", "Mehwish"])
        self.assertEqual(people[1][1], "woman of 25, thin glasses")
        self.assertEqual(people[0][1], "")

    def test_collect_refuses_bad_input(self):
        f = str(self.d / "x.jpg")
        with self.assertRaises(SystemExit):
            cli.collect_people(self.ns(cast_person=[["Ayesha"]]))
        with self.assertRaises(SystemExit):
            cli.collect_people(self.ns(cast_person=[["Ayesha", f], ["ayesha", f]]))
        with self.assertRaises(SystemExit):
            cli.collect_people(self.ns(cast_person=[[n, f] for n in ("A", "B", "C", "D")]))
        with self.assertRaises(SystemExit):
            cli.collect_people(self.ns(cast_look=["no equals sign"]))

    def test_old_single_person_still_works(self):
        people = cli.collect_people(self.ns(person_image=[str(self.d / "x.jpg")], person_name="Abuzar"))
        self.assertEqual(people[0][0], "Abuzar")

    def test_photo_notes_names_everyone(self):
        one = cli.photo_notes("Abuzar", "")
        self.assertIn("Abuzar", one)
        two = cli.photo_notes(["Ayesha", "Mehwish"], "")
        self.assertIn("Ayesha and Mehwish", two)
        self.assertIn("real people", two)

    def test_story_rule_gives_ids(self):
        r = cli.story_rules("", True, {"ayesha": "Ayesha", "mehwish": "Mehwish"})
        self.assertIn('"ayesha"', r)
        self.assertIn('"mehwish"', r)
        self.assertNotIn("REAL PEOPLE", cli.story_rules("", True))

    def test_photo_ids_maps_writers_ids_back(self):
        reply = json.dumps({"bible": {"characters": [
            {"id": "dr_ayesha", "name": "Ayesha"}, {"id": "mehwish_khan", "name": "Mehwish Khan"},
            {"id": "ammi", "name": "Ammi"}]},
            "shots": [{"characters": ["dr_ayesha", "mehwish_khan", "ammi"]}]})
        out = json.loads(cli.photo_ids(reply, {"ayesha": "Ayesha", "mehwish": "Mehwish"}))
        self.assertEqual([c["id"] for c in out["bible"]["characters"]], ["ayesha", "mehwish", "ammi"])
        self.assertEqual(out["shots"][0]["characters"], ["ayesha", "mehwish", "ammi"])
        self.assertEqual(cli.photo_ids(reply, {}), reply)

    def test_studio_people_args(self):
        from kino import ui, studio
        with mock.patch.object(studio, "upload_files", side_effect=lambda k, u: [self.d / f"{u}.jpg"]):
            a = ui.people_args([{"upload": "u1", "name": "Ayesha", "desc": "white coat"},
                                {"upload": "", "name": "", "desc": ""},
                                {"upload": "u2", "name": "Mehwish"}])
        self.assertEqual(a[:3], ["--cast-person", "Ayesha", str(self.d / "u1.jpg")])
        self.assertIn("Ayesha=white coat", a)
        self.assertIn("Mehwish", a)
        with self.assertRaises(ValueError):
            ui.people_args([{"upload": "u1", "name": ""}])
        with self.assertRaises(ValueError):
            ui.people_args([{"upload": "u1", "name": "A"}, {"upload": "u2", "name": "a"}])
        with self.assertRaises(ValueError):
            ui.people_args([{}] * 4)

    def test_command_text_person(self):
        from kino import ui
        t = ui.command_text(["new", "idea", "--cast-person", "Ayesha", r"E:\x\uploads\person\u1\a.jpg",
                             r"E:\x\uploads\person\u1\b.jpg", "--cast-look", "Ayesha=white coat"])
        self.assertIn(r'-Person "Ayesha=E:\x\uploads\person\u1"', t)
        self.assertIn('-PersonLook "Ayesha=white coat"', t)
        self.assertNotIn("b.jpg", t)


class UploadClashTests(unittest.TestCase):
    def test_two_uploads_in_one_second(self):
        from kino import studio
        png = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ"
               "/pLvAAAAAElFTkSuQmCC")
        with tempfile.TemporaryDirectory() as t:
            ids = [studio.save_upload("person", [{"name": "a.png", "data": png}], root=Path(t))["id"] for _ in range(3)]
            self.assertEqual(len(set(ids)), 3)
            for uid in ids:
                self.assertEqual(len(studio.upload_files("person", uid, root=Path(t))), 1)


class PeopleMoreTests(unittest.TestCase):
    def test_script_look(self):
        t = 'Title: x\nCharacters:\n- Ayesha (28), psychologist, white coat\n- Mehwish (26): glasses\n\nScene 1\nAyesha: "hi"'
        self.assertEqual(cli.script_look(t, "Ayesha"), "Ayesha (28), psychologist, white coat")
        self.assertEqual(cli.script_look(t, "Mehwish"), "Mehwish (26): glasses")
        self.assertEqual(cli.script_look(t, "Ali"), "")
        self.assertEqual(cli.script_look('Ayesha: "hi"', "Ayesha"), "")      # a dialogue line is not a look

    def test_add_person_already_in_series_cast(self):
        eng = mock.Mock()
        eng.create_character.side_effect = EngineError("POST x: character ayesha already exists")
        eng.upload_character_refs.return_value = ["a"]
        self.assertEqual(cli.add_person(eng, "p1", "Ayesha", "Ayesha (28)", [Path("a.jpg")]), "ayesha")
        eng.update_character.assert_called_once()
        eng.create_character.side_effect = EngineError("engine is down")
        with self.assertRaises(EngineError):
            cli.add_person(eng, "p1", "Ayesha", "", [Path("a.jpg")])

    def test_episode_takes_people(self):
        from kino import ui, series, studio
        with tempfile.TemporaryDirectory() as t, \
                mock.patch.object(series, "load", return_value={"slug": "show", "episodes": {}}), \
                mock.patch.object(series, "next_number", return_value=2), \
                mock.patch.object(studio, "upload_files", return_value=[Path(t) / "f.jpg"]):
            a = ui.episode_args({"slug": "show", "people": [{"upload": "u", "name": "Ayesha"}]},
                                mock.Mock(projects_dir=Path(t)))
        self.assertIn("--cast-person", a)


class EngineCheckTests(unittest.TestCase):
    def test_missing_lists_undone_changes(self):
        from kino import enginecheck
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            self.assertEqual(enginecheck.missing(root), [])          # no engine here: nothing to say
            (root / "tool").mkdir()
            (root / "tool" / "settings.yaml").write_text("gpu_broker:\n  evict_keep_conditioning: true\n"
                                                              "  key_image_candidates: 3\n  key_image_min_likeness: 0.4\n")
            (root / "tool" / "chain_studio.py").write_text("LTX_CAST_LINE = False\n# set by cinematic-videos " + "setup\\11-engine-tune.ps1\n")
            (root / "tool" / "chain_graphs.py").write_text("# " + "setup\\12-ltx-start-frame.ps1\n")
            for f in ("prompt_check.py", "movie_prompts.py"):
                (root / "tool" / f).write_text("# " + "setup\\13-prompt-craft.ps1\n")
            (root / "tool" / "video_models_user.json").write_text('{"ltx25_s6_cq_720": {}}')
            gone = enginecheck.missing(root)
            self.assertEqual(len(gone), 1)
            self.assertIn("11-engine-tune", gone[0])



class ParityTests(unittest.TestCase):
    """Every option of the kino CLI is reachable from the Studio (ui.py) and run.ps1,
    except plumbing and the few listed here on purpose (docs/ARCHITECTURE.md)."""

    UI_ONLY_CLI = {"--port", "--no-browser", "--clear", "--rename", "--default", "--no-default",
                   "--premise", "--premise-file", "--episode-s", "--no-subtitles", "--no-progress",
                   "--no-posting", "--no-polish", "--no-clean-voice"}
    PS_ONLY_CLI = {"--port", "--no-browser", "--loudness", "--no-subtitles", "--no-progress", "--no-posting",
                   "--no-polish", "--no-clean-voice", "--no-default", "--premise", "--premise-file",
                   "--episode-s", "--episodes", "--script-file"}

    def options(self):
        import argparse
        out = set()

        def walk(parser):
            for act in parser._actions:
                if isinstance(act, argparse._SubParsersAction):
                    for sp in act.choices.values():
                        out.update(o for a in sp._actions for o in a.option_strings
                                   if o.startswith("--") and o != "--help")
                        walk(sp)
        walk(cli.parser())
        return out

    def test_cli_options_reach_studio_and_run_ps1(self):
        root = Path(__file__).resolve().parents[2]
        ui_src = (root / "pipeline" / "kino" / "ui.py").read_text(encoding="utf-8")
        ps_src = (root / "run.ps1").read_text(encoding="utf-8")
        # series new/plan go through kino.series straight from the Studio, not through flags
        ui_src += " --premise --episodes --script-file --episode-s"
        opts = self.options()
        self.assertGreater(len(opts), 60)
        no_ui = sorted(o for o in opts if f'"{o}"' not in ui_src and o not in ui_src and o not in self.UI_ONLY_CLI)
        no_ps = sorted(o for o in opts if f"'{o}'" not in ps_src and o not in self.PS_ONLY_CLI)
        self.assertEqual(no_ui, [], "options the Studio cannot set")
        self.assertEqual(no_ps, [], "options run.ps1 cannot pass")


class AvatarTests(unittest.TestCase):
    """Identity plates (kino.avatar) and the face retry helpers."""

    def test_clean_look_drops_text_on_clothes(self):
        from kino import avatar
        look = "white lab coat with embroidered name Ayesha Khan, navy scrubs, name tag on chest"
        out = avatar.clean_look(look)
        self.assertNotIn("embroider", out)
        self.assertNotIn("name tag", out)
        self.assertIn("navy scrubs", out)

    def test_plate_prompt_keeps_face_and_bans_text(self):
        from kino import avatar
        p = avatar.plate_prompt("Ayesha", "white coat", "close", "", photos=2)
        self.assertTrue(p.startswith("Pictures 1 to 2 show Ayesha."))
        self.assertIn("same face", p)
        self.assertIn("No text", p)
        self.assertIn(avatar.NEUTRAL["close"], p)

    def test_parse_poses(self):
        from kino import avatar
        reply = 'Sure: {"ayesha": {"close": "looking at Mehwish, calm", "medium": "seated at a desk", "full": "show the logo"}}'
        got = avatar.parse_poses(reply, ["Ayesha", "Mehwish"])
        self.assertEqual(got["Ayesha"]["close"], "looking at Mehwish, calm")
        self.assertEqual(got["Ayesha"]["full"], avatar.NEUTRAL["full"])      # a pose asking for text is refused
        self.assertEqual(got["Mehwish"], avatar.NEUTRAL)
        self.assertEqual(avatar.parse_poses("no json", ["A"])["A"], avatar.NEUTRAL)

    def test_face_tool_reads_last_json_line(self):
        from kino import avatar
        done = mock.Mock(returncode=0, stdout="model ignore: x\nset det-size\n{\"a.png\": 0.7}\n", stderr="")
        with mock.patch.object(avatar, "engine_python", return_value=Path(__file__)), \
                mock.patch.object(avatar.subprocess, "run", return_value=done):
            self.assertEqual(avatar.face_tool("score"), {"a.png": 0.7})

    def test_photo_people_get_cut_rule(self):
        rules = cli.story_rules("", True, {"ayesha": "Ayesha"})
        self.assertIn("continuity to CUT", rules)
        self.assertNotIn("continuity to CUT", cli.story_rules("", True, {}))


class SmartShortsTests(unittest.TestCase):
    def test_one_face_fills_the_screen_around_it(self):
        from kino import shorts
        kind, cw, x = shorts.layout_for([[900, 150, 1000, 300]], 1280, 720)
        self.assertEqual((kind, cw), ("fill", 404))
        self.assertTrue(x <= 900 and x + cw >= 1000)

    def test_two_far_faces_stack_and_group_falls_back(self):
        from kino import shorts
        two = [[150, 200, 250, 330], [1000, 190, 1100, 320]]
        self.assertEqual(shorts.layout_for(two, 1280, 720)[0], "stack")
        wins = shorts.stack_windows(two, 1280, 720)
        self.assertEqual(len(wins), 2)
        self.assertLess(wins[0][2], wins[1][2])                    # left person on top
        for cw, ch, x, y in wins:
            self.assertEqual(cw * 8 // 9 // 2 * 2, ch)
            self.assertTrue(0 <= x <= 1280 - cw and 0 <= y <= 720 - ch)
        three = two + [[600, 200, 700, 330]]
        self.assertEqual(shorts.layout_for(three, 1280, 720)[0], "blur")

    def test_no_faces_and_tiny_faces(self):
        from kino import shorts
        self.assertEqual(shorts.layout_for([], 1280, 720)[0], "tall")
        self.assertEqual(shorts.layout_for([[10, 10, 20, 25]], 1280, 720)[0], "tall")

    def test_same_two_people_over_three_frames_stack(self):
        from kino import shorts
        boxes = [[150 + d, 200, 250 + d, 330] for d in (0, 5, 10)] + [[1000 + d, 190, 1100 + d, 320] for d in (0, 4, 8)]
        self.assertEqual(shorts.layout_for(boxes, 1280, 720)[0], "stack")


class FixerTests(unittest.TestCase):
    """kino.fixer: per-person face check and the cause of a failed shot."""

    @staticmethod
    def face(box, **sims):
        return {"box": box, "sims": sims}

    def test_assign_matches_each_face_once(self):
        from kino import fixer
        faces = [self.face([100, 100, 200, 260], mehwish=0.6, ayesha=0.2),
                 self.face([600, 100, 700, 260], mehwish=0.5, ayesha=0.55)]
        got, dup = fixer.assign(faces, 720, ["mehwish", "ayesha"])
        self.assertEqual(got, {"mehwish": 0.6, "ayesha": 0.55})
        self.assertFalse(dup)

    def test_duplicate_two_faces_like_one_person(self):
        from kino import fixer
        faces = [self.face([100, 100, 200, 260], mehwish=0.6, ayesha=0.1),
                 self.face([600, 100, 700, 260], mehwish=0.5, ayesha=0.2)]
        self.assertTrue(fixer.assign(faces, 720, ["mehwish", "ayesha"])[1])

    def test_small_faces_are_not_judged(self):
        from kino import fixer
        got, _ = fixer.assign([self.face([10, 10, 20, 30], mehwish=0.9)], 720, ["mehwish"])
        self.assertEqual(got, {})

    def clip(self, sims_per_moment, h=720):
        return [{"t": i, "h": h, "w": 1280, "faces": [self.face([500, 100, 650, 300], **m)] if m else []}
                for i, m in enumerate(sims_per_moment)]

    def test_causes(self):
        from kino import fixer
        good = self.clip([{"mehwish": 0.6}] * 5)
        drifted = self.clip([{"mehwish": 0.15}] * 5)
        self.assertEqual(fixer.verdict(["mehwish"], self.clip([{"mehwish": 0.7}]), good, 0.35)["cause"], "ok")
        self.assertEqual(fixer.verdict(["mehwish"], self.clip([{"mehwish": 0.7}]), drifted, 0.35)["cause"], "drift")
        self.assertEqual(fixer.verdict(["mehwish"], self.clip([{"mehwish": 0.2}]), drifted, 0.35)["cause"], "frame")
        self.assertEqual(fixer.verdict(["mehwish"], [], drifted, 0.35)["cause"], "drift")
        dup = [{"t": i, "h": 720, "w": 1280, "faces": [self.face([100, 100, 200, 260], mehwish=0.6, ayesha=0.1),
                                                        self.face([600, 100, 700, 260], mehwish=0.5, ayesha=0.2)]}
               for i in range(3)]
        self.assertEqual(fixer.verdict(["mehwish", "ayesha"], [], dup, 0.35)["cause"], "duplicate")

    def test_fix_note_and_image_prompt(self):
        from kino import fixer
        brief = 'X\nSegment 1 opens on an image already made from this prompt: "A close up of Mehwish."\nY'
        self.assertEqual(fixer.image_prompt_from_brief(brief), "A close up of Mehwish.")
        v = {"cause": "drift", "who": ["mehwish"], "scores": {"mehwish": 0.2}}
        note = fixer.fix_note("s02_005", v, {"mehwish": "Mehwish"}, 2)
        self.assertIn("FIX THIS SHOT (s02_005)", note)
        self.assertIn("Mehwish 0.2", note)
        self.assertIn("second try", note)
        self.assertIn("Shot s02_005:", note)

    def test_rewrite_adds_old_image_and_imports(self):
        from kino import fixer
        eng = mock.Mock()
        eng.prompt_brief.return_value = 'B\nopens on an image already made from this prompt: "IMG"\n'
        eng.import_prompts.return_value = {"ok": True, "saved": ["s1"]}
        writer = mock.Mock()
        writer.write.return_value = "Shot s1: new prompt"
        v = {"cause": "drift", "who": ["a"], "scores": {"a": 0.1}}
        with tempfile.TemporaryDirectory() as t:
            self.assertTrue(fixer.rewrite(eng, writer, "p", "s1", v, {}, 1, Path(t)))
        sent = eng.import_prompts.call_args[0][1]
        self.assertIn("Opening image (for Shot s1): IMG", sent)

    def test_keep_flagged_approves_review_shots(self):
        eng = mock.Mock()
        eng.shots.return_value = [{"shot_id": "a", "status": "review"}, {"shot_id": "b", "status": "passed"}]
        with tempfile.TemporaryDirectory() as t:
            state = {"pid": "p"}
            cli.keep_flagged(eng, mock.Mock(), state, Path(t))
        eng.approve_shot.assert_called_once_with("p", "a")
        self.assertEqual(state["kept_flagged"], ["a"])


class PromptCraftTests(unittest.TestCase):
    def test_props_leave_the_fixed_look(self):
        from kino import avatar
        look = avatar.fixed_look("Ayesha (25), white lab coat over a navy top, long dark wavy hair, holding a clipboard.")
        self.assertNotIn("clipboard", look)
        self.assertIn("white lab coat", look)
        self.assertEqual(avatar.fixed_look("Ali, beholding uncle, 40"), "Ali, beholding uncle, 40")
        self.assertNotIn("pen", avatar.fixed_look("Mehwish, glasses, with a pen in her hand, long hair"))

    def test_story_rules_ask_for_acting(self):
        from kino import cli
        scripted = cli.story_rules("Urdu", True, {"ayesha": "Ayesha"})
        self.assertIn("ACT IT", scripted)
        self.assertIn("ONE FACE WHERE YOU CAN", scripted)
        self.assertNotIn("DIALOGUE THAT SOUNDS SPOKEN", scripted)   # the script's lines stay as written
        self.assertIn("DIALOGUE THAT SOUNDS SPOKEN", cli.story_rules("", False))


class PromptCheckTests(unittest.TestCase):
    def story(self, *entries, lines=None):
        shots = []
        for k, e in enumerate(entries):
            shots.append(list(e))
            if lines and lines.get(k):
                shots.append(["D", e[2], e[3], lines[k]])
        return {"shots": {"shots": [{"scene": "s01", "takes": [{"place": None, "shots": shots}]}]}}

    def test_weak_shots_are_named(self):
        from kino import promptcraft as pc
        d = self.story(
            ["medium", "static", "ayesha", "calm", "Ayesha and Mehwish sit at the desk, Ayesha turns to Mehwish", None, "standard",
             {"with": [["mehwish", "calm", "listens"]]}],
            ["close_up", "static", "mehwish", "worried", "Mehwish looks worried and speaks", None, "standard"],
            ["close_up", "static", "ayesha", "calm", "Ayesha lifts one open hand toward Mehwish", None, "standard"],
            lines={1: "Meri friend khana khane se darti hai."})
        issues = pc.check_story(d, True)
        self.assertIn("body movement", " ".join(issues["s01_002"]))
        self.assertTrue(any("out of frame" in x for x in issues["s01_003"]))
        self.assertTrue(any("same shot size" in x for x in issues["s01_003"]))
        self.assertNotIn("s01_001", issues)

    def test_repairs_patch_only_valid_entries(self):
        from kino import promptcraft as pc
        d = self.story(["close_up", "static", "mehwish", "worried", "Mehwish looks worried", None, "standard"],
                       ["close_up", "static", "ayesha", "calm", "Ayesha nods", None, "standard"])
        reply = json.dumps({"s01_001": ["medium_close_up", "slow_push_in", "mehwish", "worried",
                                        "Mehwish's brows pull together; she leans toward Ayesha, off-screen right", None, "standard"],
                            "s01_002": ["medium", "static", "someone_else", "calm", "x", None, "standard"]})
        self.assertEqual(pc.apply_repairs(d, reply), ["s01_001"])
        first = d["shots"]["shots"][0]["takes"][0]["shots"][0]
        self.assertEqual(first[0], "medium_close_up")

    def test_trim_keeps_rules_for_powers(self):
        from kino import promptcraft as pc
        text = ("### Weapons (per character)\nswords\n### Places (named variants of a location)\nrooms\n"
                "### Powers + levels (1-10)\nlevels\n### Reference budget (hard)\n- level: 1-10\n- place: x\n")
        cut = pc.trim_architect(text, has_powers=False)
        self.assertNotIn("swords", cut)
        self.assertNotIn("- level:", cut)
        self.assertIn("rooms", cut)
        self.assertEqual(pc.trim_architect(text, has_powers=True), text)

    def test_prompt_checks_and_head_count(self):
        from kino import promptcraft as pc
        shot = {"shot_size": "close_up", "camera": "static", "dialogue": [{"line": "x"}],
                "characters": [{"id": "ayesha"}, {"id": "mehwish"}]}
        bad = pc.check_prompt("A close-up of Ayesha with a look of surprise. Handheld documentary realism. " * 8, shot)
        self.assertTrue(any("feeling" in x for x in bad))
        self.assertTrue(any("shake" in x for x in bad))
        self.assertTrue(any("pacing" in x for x in bad))
        line = pc.head_count(shot, {"ayesha": "Ayesha", "mehwish": "Mehwish"})
        self.assertIn("Exactly 2 people in the frame: Ayesha, Mehwish", line)
        blocks = pc.split_reply("Opening image (for Shot s01_001): A frame.\nShot s01_001: The shot.")
        self.assertEqual(list(blocks), ["Opening image (for Shot s01_001)", "Shot s01_001"])
        brief = "...\nREPLY FORMAT\nReply with the prompts only:\nOpening image (for Shot s01_001): ...\nShot s01_001: ..."
        self.assertEqual(pc.wanted_labels(brief), ["Opening image (for Shot s01_001)", "Shot s01_001"])
        self.assertIn("missing", pc.reply_issues({"Shot s01_001": "x"}, {}, "ltx", pc.wanted_labels(brief))
                      ["Opening image (for Shot s01_001)"][0])


class LookalikeTests(unittest.TestCase):
    def test_lookalikes_get_a_tell_apart_rule(self):
        from kino import promptcraft as pc
        pairs = pc.lookalikes({
            "ayesha": ("Ayesha", "Ayesha (25, Pakistani woman), calm psychologist, white lab coat over a navy blue top, "
                               "long dark wavy hair, no glasses, holding a clipboard"),
            "mehwish": ("Mehwish", "Mehwish (25, Pakistani woman), warm psychologist, white lab coat over a navy blue top, "
                                 "long dark hair, thin metallic-rimmed glasses, holding a pen")})
        self.assertEqual(len(pairs), 1)
        rule = pc.lookalike_rule(pairs)
        self.assertIn("LEFT", rule)
        self.assertIn("Mehwish: glasses", rule)
        self.assertNotIn("no glasses", rule)   # a negation in a prompt draws the thing (kino.looks)
        self.assertNotIn("clipboard", rule)
        self.assertEqual(pc.lookalikes({"a": ("Ali", "40, man, beard, grey kurta"),
                                        "b": ("Zoya", "8, girl, pigtails, pink frock")}), [])


class JsonObjectsTests(unittest.TestCase):
    def test_one_object_per_line_is_merged(self):
        from kino import promptcraft as pc
        reply = 'Here you go:\n```json\n{"s01_002": [1]}\n```\n{"s01_003": [2]}\nnot json {oops'
        self.assertEqual(pc.json_objects(reply), {"s01_002": [1], "s01_003": [2]})


class FrameCheckTests(unittest.TestCase):
    def test_only_structured_findings_count(self):
        from kino import framecheck
        shot = {"shot_size": "medium", "primary_action": "Mehwish turns toward Ayesha"}
        found = {"people_count": 2, "same_person_twice": False, "faces": {"Mehwish": "yes", "Ayesha": "unsure"},
                 "hands": "visible", "text_or_logo": True, "posed_portrait": True,
                 "problems": ["the plant looks plastic"]}
        out = framecheck.verdict(found, ["Mehwish", "Ayesha"], shot)
        self.assertEqual(len(out), 2)
        self.assertTrue(any("text" in x for x in out))
        self.assertTrue(any("posed portrait" in x for x in out))
        self.assertEqual(framecheck.verdict({"people_count": 1, "faces": {"Ayesha": "yes"}, "hands": "hidden"},
                                            ["Ayesha"], {"shot_size": "close_up"}), [])
        self.assertTrue(framecheck.verdict({"people_count": 2, "same_person_twice": True}, ["Ayesha"], shot))
        # hidden hands in a medium shot: a note, never a remake
        hidden = {"people_count": 1, "faces": {"Ayesha": "yes"}, "hands": "hidden"}
        self.assertEqual(framecheck.verdict(hidden, ["Ayesha"], {"shot_size": "medium"}), [])
        self.assertEqual(framecheck.notes(hidden, {"shot_size": "medium"}), ["the hands are hidden"])


class LookWordingTests(unittest.TestCase):
    def test_only_what_is_there(self):
        from kino import looks
        self.assertEqual(looks.positive_look("long dark hair, no glasses, plain coat with no name or text on it"),
                         "long dark hair, plain coat")
        body, clothes = looks.split_look("late 20s, long dark hair, white lab coat over navy scrubs")
        self.assertEqual(body, "late 20s, long dark hair")
        self.assertEqual(clothes, "white lab coat over navy scrubs")
        self.assertEqual(looks.merge_look("early 30s, bob cut", "thin metal-rimmed glasses"),
                         "early 30s, bob cut, thin metal-rimmed glasses")
        self.assertEqual(looks.merge_look("", "glasses"), "glasses")
        self.assertEqual(looks.merge_look("bob cut, glasses", "glasses"), "bob cut, glasses")


class ScriptScenesTests(unittest.TestCase):
    def test_shots_follow_the_scripts_scenes(self):
        from kino import cli
        script = ('Scene 1 - Intro\nAyesha: "Assalam o Alaikum! Main Ayesha."\n'
                  'Scene 2 - Morning\nRabia: "Bas thori der aur..."\nScene 3\nMehwish: "Woh dheere dheere chhor deti hai."')
        rows = [{"shot_id": "s01_001", "json": {"dialogue": [{"line": "Assalam o Alaikum! Main Ayesha."}]}},
                {"shot_id": "s01_002", "json": {}},
                {"shot_id": "s01_003", "json": {"dialogue": [{"line": "Bas thori der aur..."}]}},
                {"shot_id": "s01_004", "json": {"dialogue": [{"line": "Woh dheere dheere chhor deti hai."}]}}]
        self.assertEqual(cli.script_scenes(rows, script), [1, 1, 2, 3])
        self.assertIsNone(cli.script_scenes([{"shot_id": "s01_001", "json": {}}], script))


class FixPlanTests(unittest.TestCase):
    def test_drift_is_not_rerendered(self):
        from kino import fixer
        v = lambda c: {"cause": c, "scores": {}, "who": []}
        report = {"a": v("ok"), "b": v("ok"), "c": v("drift"), "d": v("frame")}
        todo, why = fixer.plan_round(report)
        self.assertEqual(list(todo), ["d"])
        self.assertEqual(why, "")
        todo, why = fixer.plan_round({"a": v("ok"), "b": v("drift"), "c": v("drift"), "d": v("frame")})
        self.assertEqual(todo, {})
        self.assertIn("video model", why)
        self.assertEqual(fixer.plan_round({"a": v("ok")}), ({}, ""))


class SceneLabelTests(unittest.TestCase):
    def test_screen_text_per_scene_and_caption_lines(self):
        from kino import extras
        text = ("Scene 1 - Clinic\nScreen text: Understanding MDD\nAyesha: \"Salam\"\n"
                "Scene 3 - Sofa\nScreen text: Social Withdrawal | Avoiding People\nRabia looks away.\n"
                "Extras:\nCaption: @handle\nCaption: 0300 1234567\n")
        rest, found = extras.script_extras(text)
        self.assertNotIn("Screen text", rest)
        self.assertEqual(found["labels"], {"1": "Understanding MDD", "3": "Social Withdrawal\nAvoiding People"})
        self.assertEqual(extras.Extras.from_dict(found).caption, "@handle\n0300 1234567")

    def test_labels_cover_each_scene_run(self):
        from kino import tighten
        ws = [tighten.Window(0, 2), tighten.Window(1, 4), tighten.Window(0, 3), tighten.Window(0, 1)]
        srt = tighten.labels_srt(ws, ["A", "A", "", "B"])
        self.assertIn("00:00:00,000 --> 00:00:05,000\nA", srt)
        self.assertIn("00:00:08,000 --> 00:00:09,000\nB", srt)

    def test_scene_number(self):
        from kino import cli
        self.assertEqual(cli.scene_no("s03_002"), 3)
        self.assertEqual(cli.scene_no("intro"), 0)


class SubjectKindTests(unittest.TestCase):
    def test_kinds_and_product_shots(self):
        from kino import promptcraft as pc
        chars = {"product": {"name": "Glow Serum", "body": "a small amber glass bottle"},
                 "mano": {"name": "Mano", "body": "a fluffy white cat with green eyes"},
                 "ali": {"name": "Ali", "body": "a man in his 30s"},
                 "ayesha": {"name": "Ayesha", "body": "long dark hair"}}
        kinds = pc.subject_kinds(chars, {"ayesha": "Ayesha"})
        self.assertEqual(kinds, {"product": "product", "mano": "animal", "ali": "person", "ayesha": "person"})
        data = {"shots": {"shots": [{"scene": "s01", "takes": [{"shots": [
            ["close_up", "orbit", "product", "neutral", "The bottle turns slowly as light sweeps across its label",
             None, "standard", {}],
            ["close_up", "static", "product", "neutral", "The bottle on a marble shelf", None, "standard", {}]]}]}]}}
        issues = pc.check_story(data, False, kinds)
        self.assertNotIn("s01_001", issues)                       # a product moves without a body, label is fine
        self.assertTrue(any("nothing moves" in x for x in issues["s01_002"]))
        line = pc.head_count({"characters": [{"id": "ayesha"}, {"id": "product"}]}, {"ayesha": "Ayesha",
                             "product": "Glow Serum"}, kinds)
        self.assertIn("Exactly one person", line)
        self.assertIn("label exactly as in its photos", line)
        self.assertNotIn("plain and unmarked", line)
        # an opening image of a product alone is not asked for gaze or hands
        self.assertEqual(pc.check_image("The amber bottle stands on marble in soft morning light.",
                                        {"characters": [{"id": "product"}], "shot_size": "medium"}, kinds), [])

    def test_negations_are_found_and_dropped(self):
        from kino import promptcraft as pc
        text = 'Ayesha, long dark hair, no glasses, says "No, main theek hoon" and smiles, with no logo on the coat.'
        self.assertEqual(pc.negations(text), ["no glasses", "no logo"])
        self.assertEqual(pc.negations("quiet room tone; no non-diegetic score."), [])
        out = pc.drop_negations(text)
        self.assertNotIn("glasses", out)
        self.assertNotIn("logo", out)
        self.assertIn('"No, main theek hoon"', out)
        probs = pc.check_prompt(text, {}, "ltx")
        self.assertTrue(any("NOT there" in p for p in probs))


class ReviewTests(unittest.TestCase):
    class Fake:
        def __init__(self, replies):
            self.replies, self.asked = list(replies), []

        def write(self, prompt, folder):
            self.asked.append(prompt)
            return self.replies.pop(0) if self.replies else '{"findings": []}'

    def test_findings_keep_only_structured_must(self):
        from kino import review
        reply = ('Overall nice! {"findings": [{"shot": "s01_001", "check": "continuity", "must": true, '
                 '"problem": "Ayesha is on the right, was on the left", "fix": "Ayesha on the left"},'
                 '{"shot": "s01_002", "check": "logic", "must": false, "problem": "could be warmer"},'
                 '{"shot": "s09_009", "check": "logic", "must": true, "problem": "x"},'
                 '{"shot": "s01_002", "check": "vibes", "must": true, "problem": "x"}]}')
        got = review.findings(reply, {"s01_001", "s01_002"})
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["shot"], "s01_001")

    def test_story_two_passes(self):
        import tempfile
        from kino import review
        entry = ["medium_close_up", "static", "ayesha", "calm",
                 "Ayesha turns from the window toward the camera and opens one hand on the key word", None, "standard", {}]
        data = {"shots": {"shots": [{"scene": "s01", "takes": [{"shots": [entry, ["D", "ayesha", "calm", "Salam"]]}]}]}}
        reply = "here: " + json.dumps(data)
        reviewer = self.Fake(['{"findings": [{"shot": "s01_001", "check": "subject", "must": true, '
                              '"problem": "her outfit is not on the cast sheet", '
                              '"evidence": "ayesha = Ayesha (person): long dark hair", '
                              '"fix": "white lab coat"}]}',
                              '{"findings": []}'])
        fixed = list(entry)
        fixed[4] = "Ayesha in her white lab coat turns from the window toward the camera and opens one hand on the key word"
        writer = self.Fake([json.dumps({"s01_001": fixed})])
        with tempfile.TemporaryDirectory() as d:
            out = review.review_story(reply, reviewer, writer, Path(d), {"idea": 'Ayesha: "Salam"'},
                                      {"genre": "explainer"}, {"ayesha": {"name": "Ayesha", "body": "long dark hair"}},
                                      {"ayesha": "person"}, True, 2)
            rep = json.loads((Path(d) / "review_story.json").read_text(encoding="utf-8"))
        self.assertIn("white lab coat turns", out)
        self.assertEqual(len(reviewer.asked), 2)                  # review, refine, review again
        self.assertIn("ONLY these shots", reviewer.asked[1])
        self.assertEqual(rep[0]["changed"], ["s01_001"])

    def test_unprovable_findings_are_dropped(self):
        from kino import review
        corpus = 'Scene 7\nMehwish sits in the clinic chair, calm and reassuring.\ns02_003 Mehwish, on the sofa, sits up'
        made_up = ('{"findings": [{"shot": "s02_003", "check": "continuity", "must": true, '
                   '"problem": "she should stand", "evidence": "Mehwish is standing in all other clinic scenes"}]}')
        quoted_right = ('{"findings": [{"shot": "s02_003", "check": "continuity", "must": true, '
                        '"problem": "sofa vs chair", "evidence": "Mehwish sits in the clinic chair"}]}')
        self.assertEqual(review.findings(made_up, {"s02_003"}, corpus), [])
        self.assertEqual(len(review.findings(quoted_right, {"s02_003"}, corpus)), 1)
        self.assertFalse(review.grounded("", corpus))
        # quoting the judged shot itself proves nothing for a continuity claim
        self_quote = ('{"findings": [{"shot": "s02_003", "check": "continuity", "must": true, '
                      '"problem": "sofa", "evidence": "Mehwish, on the sofa, sits up"}]}')
        own = {"s02_003": "s02_003 Mehwish, on the sofa, sits up"}
        self.assertEqual(review.findings(self_quote, {"s02_003"}, corpus, own), [])
        self.assertIn("Do not undo", review._only({"s02_003"}, [{"shot": "s02_003", "problem": "p", "fix": "f"}]))

    def test_refine_drops_a_prompt_that_lost_its_line(self):
        import tempfile
        from kino import review
        old = ('Ayesha turns toward the camera and then says "Apni sehat ka khayal rakhein" while she opens a hand, '
               'a beat later she smiles.')
        files = {"blocks_s01_001.json": {"Shot s01_001": old}}
        where = {"Shot s01_001": "blocks_s01_001.json"}
        found = [{"shot": "s01_001", "check": "subject", "problem": "p", "fix": "f", "block": "prompt"}]
        with tempfile.TemporaryDirectory() as d:
            w = self.Fake(["Ayesha turns toward the camera and then speaks warmly, a beat later she smiles."])
            got = review.refine_prompts(found, w, {"s01_001": {}}, {}, {}, files, where, "h3", Path(d), 1)
        self.assertEqual(got, [])
        self.assertEqual(files["blocks_s01_001.json"]["Shot s01_001"], old)


class FrameCheckProductTests(unittest.TestCase):
    def test_product_mismatch_counts(self):
        from kino import framecheck
        out = framecheck.verdict({"people_count": 0, "product": "no"}, [], {"shot_size": "close_up"})
        self.assertTrue(any("product" in x for x in out))


class RepairWithTests(unittest.TestCase):
    def test_an_empty_with_removes_the_other_people(self):
        from kino import promptcraft as pc
        data = {"shots": {"shots": [{"scene": "s02", "takes": [{"shots": [
            ["medium", "static", "mehwish", "calm", "Mehwish nods", None, "standard",
             {"with": [["ayesha", "calm", "nods"]], "end": "x"}]]}]}]}}
        new = ["medium_close_up", "static", "mehwish", "calm", "Mehwish, seated, looks into the camera and nods",
               None, "standard", {"with": []}]
        self.assertEqual(pc.apply_repairs(data, json.dumps({"s02_001": new})), ["s02_001"])
        extra = pc.story_shots(data)[0]["entry"][7]
        self.assertEqual(extra["with"], [])
        self.assertEqual(extra["end"], "x")
        self.assertIn('"with": []', pc.repair_request(data, {"s02_001": ["p"]}))


class PromptReviewFlowTests(unittest.TestCase):
    def test_review_refine_import(self):
        import tempfile
        from kino import review

        class Eng:
            imported = []

            def shots(self, pid):
                return [{"shot_id": "s01_001", "json": {"shot_size": "medium", "camera": "static",
                                                        "characters": [{"id": "product"}],
                                                        "primary_action": "the bottle turns"}},
                        {"shot_id": "s01_002", "json": {"shot_size": "close_up", "camera": "static",
                                                        "characters": [{"id": "product"}],
                                                        "primary_action": "light sweeps across the label"}}]

            def bible(self, pid):
                return {"characters": {"product": {"name": "Glow Serum", "body": "a small amber glass bottle",
                                                   "outfit": "white label with gold letters"}}}

            def project(self, pid):
                return {"genre": "product ad", "tone": "warm"}

            def import_prompts(self, pid, text):
                self.imported.append(text)
                return {"ok": True, "saved": ["s01_001"]}

        old = ("A green plastic bottle turns slowly on a marble shelf as soft light sweeps across it, then it "
               "settles facing the camera.")
        better = ("A small amber glass bottle with a white label and gold letters turns slowly on a marble shelf "
                  "as soft light sweeps across it, then it settles facing the camera.")
        reviewer = ReviewTests.Fake([
            '{"findings": [{"shot": "s01_001", "block": "prompt", "check": "subject", "must": true, '
            '"problem": "the bottle is green plastic, the cast sheet says amber glass", '
            '"evidence": "Glow Serum (product): a small amber glass bottle, white label with gold letters", '
            '"fix": "a small amber glass bottle"}]}',
            '{"findings": []}'])
        writer = ReviewTests.Fake([better])
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            (folder / "blocks_s01_001.json").write_text(json.dumps({"Shot s01_001": old}), encoding="utf-8")
            eng = Eng()
            res = review.review_prompts(eng, reviewer, writer, {"pid": "p"}, folder, {}, 2)
            saved = json.loads((folder / "blocks_s01_001.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["Shot s01_001"], better)
        self.assertEqual(len(eng.imported), 1)
        self.assertIn("amber glass", eng.imported[0])
        self.assertEqual(res["left"], [])
        self.assertIn("exactly as in its photos", reviewer.asked[0])      # the purpose names the product
        self.assertIn("Glow Serum (product)", reviewer.asked[0])
