"""Create a small, allow-listed Colab input archive, excluding credentials and caches."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]


def build():
    with ZipFile(ROOT / "commerce.zip", "w", compression=ZIP_DEFLATED) as out:
        for pattern in (
            "src/*.py",
            "scripts/*.py",
            "configs/config.yaml",
            "requirements-train.txt",
            "data/catalog_200.json",
            "data/policies/*.json",
            "data/dataset/*.jsonl",
        ):
            for file in sorted(ROOT.glob(pattern)):
                out.write(file, file.relative_to(ROOT).as_posix())


if __name__ == "__main__":
    build()
