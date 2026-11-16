"""Phase 2 CLI acceptance: persistence, resume, tasks, config, image copy."""

import json
import sqlite3

from tech_article_translator.main import main


def run_translate(tmp_path, extra=None, input_path=None, db_path=None):
    out_dir = tmp_path / "out"
    argv = [
        "translate",
        str(input_path),
        "-o",
        str(out_dir),
        "--mock",
    ]
    if db_path is not None:
        argv += ["--db", str(db_path)]
    argv += extra or []
    return main(argv), out_dir


class TestPersistedTranslate:
    def test_creates_db_task_and_export(self, sample_article_path, tmp_path):
        db_path = tmp_path / "test.sqlite3"
        code, out_dir = run_translate(
            tmp_path, input_path=sample_article_path, db_path=db_path
        )
        assert code == 0
        assert db_path.exists()
        assert list(out_dir.glob("*.md")) != []

        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        tasks = conn.execute("SELECT * FROM translation_tasks").fetchall()
        assert len(tasks) == 1
        assert tasks[0]["status"] == "completed"
        assert tasks[0]["progress"] == 1.0
        chunks = conn.execute("SELECT status, COUNT(*) c FROM translation_chunks GROUP BY status").fetchall()
        assert all(row["status"] == "completed" for row in chunks)
        conn.close()

    def test_no_db_flag_matches_phase1_behavior(self, sample_article_path, tmp_path):
        db_path = tmp_path / "unused.sqlite3"
        code, out_dir = run_translate(
            tmp_path, extra=["--no-db"], input_path=sample_article_path, db_path=db_path
        )
        assert code == 0
        assert list(out_dir.glob("*.md")) != []
        assert not db_path.exists()

    def test_missing_local_image_reported_not_fatal(self, tmp_path):
        article = tmp_path / "img.md"
        article.write_text("# T\n\n![pic](images/pic.png)\n\nBody text.\n", encoding="utf-8")
        db_path = tmp_path / "img.sqlite3"
        code, out_dir = run_translate(tmp_path, input_path=article, db_path=db_path)
        assert code == 0
        # reference kept, no image file (source missing) — not silent though:
        assert "![【MOCK】pic](images/pic.png)" in next(out_dir.glob("*.md")).read_text(encoding="utf-8")

    def test_local_image_copied_to_output(self, tmp_path):
        source_dir = tmp_path / "article-home"
        (source_dir / "images").mkdir(parents=True)
        (source_dir / "images" / "pic.png").write_bytes(b"pngdata")
        article = source_dir / "doc.md"
        article.write_text("# T\n\n![pic](images/pic.png)\n\nBody.\n", encoding="utf-8")
        db_path = tmp_path / "img2.sqlite3"
        code, out_dir = run_translate(tmp_path, input_path=article, db_path=db_path)
        assert code == 0
        images = list((out_dir / "images").glob("pic-*.png"))
        assert images and images[0].read_bytes() == b"pngdata"


class TestResume:
    def test_resume_reruns_only_failed_chunks(self, sample_article_path, tmp_path):
        db_path = tmp_path / "resume.sqlite3"
        code, _ = run_translate(
            tmp_path, input_path=sample_article_path, db_path=db_path
        )
        assert code == 0

        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, updated_at FROM translation_chunks ORDER BY sequence"
        ).fetchall()
        first_updated = {row["id"]: row["updated_at"] for row in rows}
        # force the last chunk to look failed
        conn.execute(
            "UPDATE translation_chunks SET status='failed', translated_result_json=NULL "
            "WHERE id = ?",
            (rows[-1]["id"],),
        )
        conn.commit()
        conn.close()

        code2, out_dir2 = run_translate(
            tmp_path,
            extra=["--resume"],
            input_path=sample_article_path,
            db_path=db_path,
        )
        assert code2 == 0
        assert list(out_dir2.glob("*.md")) != []

        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        statuses = {
            row["id"]: (row["status"], row["updated_at"])
            for row in conn.execute("SELECT id, status, updated_at FROM translation_chunks")
        }
        conn.close()
        assert all(status == "completed" for status, _ in statuses.values())
        # completed chunks were NOT rewritten (updated_at unchanged)
        untouched = [
            chunk_id
            for chunk_id, updated_at in first_updated.items()
            if chunk_id != rows[-1]["id"]
        ]
        for chunk_id in untouched:
            assert statuses[chunk_id][1] == first_updated[chunk_id]


class TestTasksCommand:
    def test_tasks_list_prints_progress(self, sample_article_path, tmp_path, capsys):
        db_path = tmp_path / "list.sqlite3"
        code, _ = run_translate(tmp_path, input_path=sample_article_path, db_path=db_path)
        assert code == 0
        code = main(["tasks", "list", "--db", str(db_path)])
        assert code == 0
        out = capsys.readouterr().out
        assert "completed" in out
        assert "100%" in out

    def test_tasks_show_details(self, sample_article_path, tmp_path, capsys):
        db_path = tmp_path / "show.sqlite3"
        code, _ = run_translate(tmp_path, input_path=sample_article_path, db_path=db_path)
        conn = sqlite3.connect(db_path)
        task_id = conn.execute("SELECT id FROM translation_tasks").fetchone()[0]
        conn.close()
        code = main(["tasks", "show", task_id, "--db", str(db_path)])
        assert code == 0
        out = capsys.readouterr().out
        assert "c001" in out


class TestConfigCommand:
    def test_set_key_uses_keychain(self, monkeypatch, capsys):
        from tech_article_translator.core import secrets as secrets_module

        store = {}

        def fake_set(service, provider, key):
            store[(service, provider)] = key

        monkeypatch.setattr(secrets_module.keyring, "set_password", fake_set)
        monkeypatch.setattr("getpass.getpass", lambda *a, **k: "sk-test-123")
        code = main(["config", "set-key", "deepseek"])
        assert code == 0
        assert store[("tech_article_translator", "deepseek")] == "sk-test-123"

    def test_missing_key_error_message(self, monkeypatch, capsys):
        monkeypatch.delenv("TAT_OPENAI_API_KEY", raising=False)
        from tech_article_translator.core import secrets as secrets_module

        monkeypatch.setattr(secrets_module, "get_api_key", lambda provider: None)
        code = main(["translate", "/nonexistent.md", "--provider", "openai"])
        assert code != 0


class TestCheckCommand:
    def test_check_after_translate(self, sample_article_path, tmp_path, capsys):
        db_path = tmp_path / "check.sqlite3"
        code, _ = run_translate(tmp_path, input_path=sample_article_path, db_path=db_path)
        assert code == 0
        code = main(["check", str(sample_article_path), "--db", str(db_path)])
        assert code == 0
        out = capsys.readouterr().out
        assert "质量结论" in out

    def test_check_untranslated_fails(self, tmp_path):
        article = tmp_path / "fresh.md"
        article.write_text("# New\n\nUntranslated.\n", encoding="utf-8")
        code = main(["check", str(article), "--db", str(tmp_path / "none.sqlite3")])
        assert code == 1
