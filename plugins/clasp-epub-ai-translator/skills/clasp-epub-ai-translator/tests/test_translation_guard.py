from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import epub_translate  # noqa: E402
from translation_guard import verify_translation_content  # noqa: E402

CONTAMINATED = (
    "译文开头。}]} Wait source last has opening Japanese quote and no close? "
    "It ends `"
)


def write_epub(
    path: Path,
    chapter_body: str,
    *,
    non_spine_body: str = "附录",
    include_image: bool = True,
) -> Path:
    package = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Test</dc:title></metadata>
  <manifest>
    <item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/>
    <item id="appendix" href="appendix.xhtml" media-type="application/xhtml+xml"/>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="image" href="image.png" media-type="image/png"/>
  </manifest>
  <spine><itemref idref="chapter"/></spine>
</package>""".encode()
    chapter = f"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Chapter</title></head>
<body>{chapter_body}</body></html>""".encode()
    appendix = f"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><body><p>{non_spine_body}</p></body></html>""".encode()
    nav = b"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><body><nav><a href="chapter.xhtml#anchor">Chapter</a></nav></body></html>"""
    container = b"""<?xml version="1.0"?>
<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">
<rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED
        )
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("EPUB/package.opf", package)
        zf.writestr("EPUB/chapter.xhtml", chapter)
        zf.writestr("EPUB/appendix.xhtml", appendix)
        zf.writestr("EPUB/nav.xhtml", nav)
        if include_image:
            zf.writestr("EPUB/image.png", b"\x89PNG\r\n\x1a\nfixture")
    return path


class TranslationGuardTests(unittest.TestCase):
    def test_prompt_change_does_not_reuse_older_translation_work(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            source = write_epub(
                Path(temp_name) / "source.epub", '<p id="anchor">自作文本</p>'
            )
            args = epub_translate.parser().parse_args(
                ["plan", str(source), "--provider", "custom", "--engine", "openai",
                 "--model", "fixture-model", "--output-dir", temp_name]
            )
            with mock.patch.object(
                epub_translate, "load_settings", return_value=epub_translate.DEFAULT_SETTINGS
            ):
                epub_translate.apply_translation_defaults(args)
            info = epub_translate.inspect_epub(source)
            current_work = epub_translate.planned_paths(args, info)[1]
            with mock.patch.object(
                epub_translate, "PROMPT_POLICY_VERSION", "2026-10-03.1"
            ):
                previous_work = epub_translate.planned_paths(args, info)[1]
            self.assertNotEqual(current_work, previous_work)

    def test_translation_prompt_keeps_book_markers_and_placeholders_in_both_modes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            source = '<p id="a"><ruby>同字<rt>よみ</rt></ruby>{not_an_instruction}</p>'
            for mode in ["chinese", "bilingual"]:
                args = epub_translate.parser().parse_args(
                    ["plan", "fixture.epub", "--mode", mode,
                     "--provider", "custom", "--engine", "openai"]
                )
                with mock.patch.object(
                    epub_translate, "load_settings",
                    return_value=epub_translate.DEFAULT_SETTINGS,
                ):
                    epub_translate.apply_translation_defaults(args)
                output = Path(temp_name) / (mode + ".json")
                epub_translate.build_prompt(output, args)
                prompt = json.loads(output.read_text(encoding="utf-8"))
                self.assertTrue(
                    prompt["user"].format(language="Chinese", text=source).endswith(source)
                )
                self.assertEqual(set(prompt), {"system", "style", "user"})

    def test_known_residue_fails_with_member_and_anchor(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            path = write_epub(
                Path(temp_name) / "book.epub",
                f'<p><span id="kobo.1188.1">{CONTAMINATED}</span></p>',
            )

            report = verify_translation_content(path)

            self.assertFalse(report["ok"])
            finding = report["findings"][0]
            self.assertEqual(finding["member"], "EPUB/chapter.xhtml")
            self.assertEqual(finding["anchor"], "kobo.1188.1")
            self.assertIn(
                "model-source-self-check", {item["rule"] for item in report["findings"]}
            )

    def test_legal_english_json_and_cross_paragraph_quotes_pass(self) -> None:
        body = """
<p id="a">“这是跨段引语的第一段。</p><p id="b">这是第二段。”</p>
<p>Wait, source the parts from London before dawn.</p>
<pre>```json {"schema": 1, "translation": "legal example"} ```</pre>"""
        with tempfile.TemporaryDirectory() as temp_name:
            report = verify_translation_content(
                write_epub(Path(temp_name) / "book.epub", body)
            )
        self.assertTrue(report["ok"])
        self.assertEqual(report["findings"], [])

    def test_medium_signal_warns_but_does_not_fail(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            report = verify_translation_content(
                write_epub(
                    Path(temp_name) / "book.epub", '<p id="a">Analysis: A Novel</p>'
                )
            )
        self.assertTrue(report["ok"])
        self.assertEqual(report["warnings"][0]["rule"], "process-label")

    def test_code_fence_with_process_language_is_rejected(self) -> None:
        body = """<pre id="code">```json {"id": 7, "translation": "译文"} ```
Analysis: I need to check the translation field.</pre>"""
        with tempfile.TemporaryDirectory() as temp_name:
            report = verify_translation_content(
                write_epub(Path(temp_name) / "book.epub", body)
            )
        self.assertFalse(report["ok"])
        self.assertIn(
            "code-fence-with-analysis-schema",
            {item["rule"] for item in report["findings"]},
        )

    def test_non_spine_and_script_style_text_are_ignored(self) -> None:
        body = f"""<script>{CONTAMINATED}</script><style>.x{{content:"{CONTAMINATED}"}}</style><p>正常译文</p>"""
        with tempfile.TemporaryDirectory() as temp_name:
            report = verify_translation_content(
                write_epub(
                    Path(temp_name) / "book.epub",
                    body,
                    non_spine_body=CONTAMINATED,
                )
            )
        self.assertTrue(report["ok"])
        self.assertEqual(report["findings"], [])

    def test_failed_final_gate_does_not_publish_final_epub(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            source = write_epub(
                root / "source.epub",
                f'<p id="kobo.1188.1">{CONTAMINATED}</p>',
            )
            final = root / "translated.epub"
            work = root / ".work"
            work.mkdir()

            with self.assertRaisesRegex(ValueError, "EPUB/chapter.xhtml#kobo.1188.1"):
                epub_translate.finalize_epub_delivery(source, final, work, "preserve")

            self.assertFalse(final.exists())
            report = json.loads((work / "content-validation-report.json").read_text())
            self.assertEqual(report["content_validation"]["status"], "failed")
            self.assertTrue(list(work.glob(".delivery-*.epub")))

    def test_content_gate_still_runs_when_structure_validation_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            source = write_epub(
                root / "source.epub",
                f'<p id="kobo.1188.1">{CONTAMINATED}</p>',
                include_image=False,
            )
            final = root / "translated.epub"
            work = root / ".work"
            work.mkdir()

            with self.assertRaisesRegex(ValueError, "missing manifest resources"):
                epub_translate.finalize_epub_delivery(source, final, work, "preserve")

            report = json.loads((work / "content-validation-report.json").read_text())
            self.assertFalse(report["structure_validation"]["ok"])
            self.assertEqual(report["content_validation"]["status"], "failed")
            self.assertEqual(
                report["content_validation"]["findings"][0]["anchor"],
                "kobo.1188.1",
            )

    def test_successful_atomic_delivery_preserves_resources_and_markup(self) -> None:
        body = """<p id="anchor"><ruby><rb>汉字</rb><rt>かんじ</rt></ruby>
<a href="chapter.xhtml#anchor">内部链接</a></p>"""
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            source = write_epub(root / "source.epub", body)
            final = root / "translated.epub"
            work = root / ".work"
            work.mkdir()

            _, structure, content, _ = epub_translate.finalize_epub_delivery(
                source, final, work, "preserve"
            )

            self.assertTrue(structure["ok"])
            self.assertTrue(content["ok"])
            self.assertTrue(final.is_file())
            with zipfile.ZipFile(final) as zf:
                first = zf.infolist()[0]
                self.assertEqual(first.filename, "mimetype")
                self.assertEqual(first.compress_type, zipfile.ZIP_STORED)
                self.assertEqual(zf.read("EPUB/image.png"), b"\x89PNG\r\n\x1a\nfixture")
                chapter = zf.read("EPUB/chapter.xhtml")
                self.assertIn(b"<ruby>", chapter)
                self.assertIn(b'href="chapter.xhtml#anchor"', chapter)
                self.assertIn("EPUB/nav.xhtml", zf.namelist())

    def test_antigravity_model_and_wrapper_command(self) -> None:
        with mock.patch.object(epub_translate, "find_program", return_value="agy"), mock.patch.object(
            epub_translate.subprocess, "run", return_value=mock.Mock(stdout="gemini-test\tGemini Test\n")
        ) as call:
            self.assertEqual(epub_translate.provider_models("antigravity", "")["models"], ["gemini-test"])
            self.assertEqual(call.call_args.args[0], ["agy", "models"])
        args = epub_translate.parser().parse_args([
            "plan", "source.epub", "--provider", "custom", "--engine", "antigravity",
            "--model", "gemini-test", "--scope", "full", "--context", "session", "--resume",
        ])
        with mock.patch.object(epub_translate, "load_settings", return_value=epub_translate.DEFAULT_SETTINGS):
            epub_translate.apply_translation_defaults(args)
        with mock.patch.object(epub_translate, "find_program", return_value="bbook_maker"):
            command = epub_translate.command_for(args, mock.Mock(), Path("source.epub"), Path("prompt.json"))
        self.assertEqual(command[command.index("--api_format")+1], "antigravity")
        self.assertEqual(command[command.index("--model")+1], "gemini-test")
        self.assertNotIn("--api_base", command)
        self.assertIn("--resume", command)
        self.assertIn("--no_disclosure", command)
        args.model = ""
        with self.assertRaises(ValueError):
            epub_translate.selected_model(args)

    def test_command_passes_generated_prompt_and_no_disclosure_flag(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            source = write_epub(root / "source.epub", '<p id="anchor">測試文本</p>')
            args = epub_translate.parser().parse_args(
                ["plan", str(source), "--provider", "custom", "--engine", "openai",
                 "--model", "test-model", "--output-dir", str(root), "--scope", "full"]
            )
            with mock.patch.object(
                epub_translate, "load_settings", return_value=epub_translate.DEFAULT_SETTINGS
            ):
                epub_translate.apply_translation_defaults(args)
            info = epub_translate.inspect_epub(source)
            work_source = root / "work" / "source.epub"
            work_source.parent.mkdir()
            prompt = root / "prompt.json"
            epub_translate.build_prompt(prompt, args)

            with mock.patch.object(epub_translate, "find_program", return_value="/usr/bin/bbook_maker"):
                command = epub_translate.command_for(args, info, work_source, prompt)

            self.assertIn("--no_disclosure", command)
            passed_prompt = Path(command[command.index("--prompt") + 1])
            self.assertEqual(passed_prompt, prompt)
            payload = json.loads(passed_prompt.read_text(encoding="utf-8"))
            self.assertTrue(payload["system"])
            self.assertTrue(
                payload["user"].format(language="Chinese", text="原文").endswith("原文")
            )

    def test_source_language_detection_and_prompt(self) -> None:
        detect = epub_translate.detect_language_text
        self.assertEqual(detect("「そうだね」と彼は言った。" * 5), "ja")
        self.assertEqual(detect("The detective opened the door and looked at the body of the man. " * 5), "en")
        self.assertEqual(detect("Le détective ouvre la porte et regarde les traces dans la neige. " * 5), "fr")
        self.assertEqual(detect("Der Detektiv öffnet die Tür und sieht die Spuren, die nicht da sind. " * 5), "de")
        self.assertEqual(detect("탐정은 문을 열고 방 안을 살펴보았다. " * 5), "ko")
        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            source = write_epub(root / "source.epub", "<p>The detective opened the door and the body of the man was there, and he said it was cold. </p>" * 20)
            args = epub_translate.parser().parse_args(
                ["plan", str(source), "--provider", "custom", "--engine", "openai", "--model", "m", "--output-dir", str(root), "--scope", "full"]
            )
            with mock.patch.object(epub_translate, "load_settings", return_value=epub_translate.DEFAULT_SETTINGS):
                epub_translate.apply_translation_defaults(args)
            info = epub_translate.inspect_epub(source)
            self.assertEqual(args.source_language, "auto")
            args.source_language = epub_translate.detect_source_language(info)
            self.assertEqual(args.source_language, "en")
            prompt_path = root / "prompt.json"
            epub_translate.build_prompt(prompt_path, args)
            prompt = json.loads(prompt_path.read_text(encoding="utf-8"))
            self.assertIn("English-to-Chinese", prompt["system"])
            self.assertIn("following English text", prompt["user"])
            with mock.patch.object(epub_translate, "find_program", return_value="/usr/bin/bbook_maker"):
                command = epub_translate.command_for(args, info, root / "w.epub", prompt_path)
            self.assertEqual(command[command.index("--source_lang") + 1], "en")
            args.source_language = "ja"
            epub_translate.build_prompt(prompt_path, args)
            self.assertIn("Japanese-to-Chinese", json.loads(prompt_path.read_text(encoding="utf-8"))["system"])


if __name__ == "__main__":
    unittest.main()
