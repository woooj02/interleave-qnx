from pathlib import Path
import subprocess
import sys


CHECK = Path(__file__).resolve().parents[1] / "tools/check_publication.py"


def test_publication_blocks_force_added_submission_media_and_raw_artifacts(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    names = ["submission.md", "docs/codelab.md", "docs/demo-validation.json", "tools/record_demo.py",
             "movie.mp4", "captions.vtt", "runs/raw.json", ".cache/private.json"]
    (tmp_path / ".gitignore").write_text("*\n")
    for name in names:
        file = tmp_path / name; file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("local artifact\n")
    subprocess.run(["git", "add", "-f", "--", *names], cwd=tmp_path, check=True)
    result = subprocess.run([sys.executable, str(CHECK), "--staged"], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 1
    assert result.stdout.count("local-only submission, media, or run artifact") == len(names)
    assert "local artifact" not in result.stdout


def test_publication_allows_ordinary_source_and_engineering_documentation(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "source.py").write_text("print('hello')\n")
    (tmp_path / "README.md").write_text("Build and run instructions.\n")
    subprocess.run(["git", "add", "--", "source.py", "README.md"], cwd=tmp_path, check=True)
    result = subprocess.run([sys.executable, str(CHECK), "--staged"], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0
