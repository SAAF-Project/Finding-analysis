"""Safe, distinct local labels for ingested source files."""
from pathlib import Path

from werkzeug.utils import secure_filename


def unique_source_path(directory: Path, source_name: str) -> Path:
    original = Path(source_name)
    name = secure_filename(original.stem) or 'bron'
    ext = original.suffix.lower()
    path = directory / f'{name}{ext}'
    index = 2
    while path.exists():
        path = directory / f'{name}_{index}{ext}'
        index += 1
    return path
