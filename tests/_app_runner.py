"""Corre a app Streamlit num processo à parte (base de dados e modo definidos por variáveis de ambiente) e imprime um JSON
com o que se viu. Usado por tests/test_app_modes.py: assim os testes nunca tocam na base de dados real."""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "frontend"))

import streamlit as st  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402


class FakeUser:
    def __init__(self, email, verified=True):
        self.is_logged_in = email is not None
        self._d = {"email": email, "email_verified": verified}

    def get(self, key, default=None):
        return self._d.get(key, default)


def main() -> None:
    email = os.environ.get("TEST_USER_EMAIL") or None
    verified = os.environ.get("TEST_USER_VERIFIED", "1") == "1"
    st.user = FakeUser(email, verified)                      # o script da app vê este utilizador
    at = AppTest.from_file(str(ROOT / "frontend" / "app.py"), default_timeout=90)
    at.run()
    out = {
        "exceptions": [e.value for e in at.exception],
        "errors": [e.value for e in at.error],
        "buttons": [b.label for b in at.button],
        "text_areas": len(at.text_area),
        "tabs": [t.label for t in at.tabs],
        "sidebar_markdown": " ".join(m.value for m in at.sidebar.markdown),
        "sidebar_captions": [c.value for c in at.sidebar.caption],
        "markdown": " ".join(m.value for m in at.markdown),
    }
    print("RESULT:" + json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
