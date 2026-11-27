"""Escrita de ficheiros JSON sem os deixar a meio: escreve num temporário e troca (os.replace é atómico).

Sem isto, uma falha ou duas escritas em simultâneo deixam um JSON truncado; os leitores tratam-no como vazio
e perdem-se o estado (saúde das lojas, taxas de câmbio...)."""
import os
import tempfile
from pathlib import Path


def write_text_atomic(path: Path, text: str) -> None:
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
