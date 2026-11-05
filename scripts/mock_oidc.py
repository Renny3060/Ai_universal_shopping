"""Fornecedor OIDC FALSO, só para testar o início de sessão em local (sem Google). NUNCA usar em produção.

    python -m scripts.mock_oidc            # escuta em http://127.0.0.1:9000

Mostra uma página com contas de teste; ao escolher uma, emite um id_token assinado (RS256) com esse email verificado.
Serve para ver o fluxo completo do `st.login` (entrar, ver só os dados da conta, terminar sessão)."""
import secrets
import time
from html import escape
from urllib.parse import urlencode

import uvicorn
from authlib.jose import JsonWebKey, jwt
from fastapi import FastAPI, Form
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

ISSUER = "http://127.0.0.1:9000"
CLIENT_ID, CLIENT_SECRET = "teste-local", "segredo-de-teste-local"
ACCOUNTS = ["ana@exemplo.pt", "bruno@exemplo.pt", "naoverificado@exemplo.pt"]

KEY = JsonWebKey.generate_key("RSA", 2048, is_private=True, options={"kid": "mock-1", "use": "sig", "alg": "RS256"})
CODES: dict[str, dict] = {}
app = FastAPI(title="mock-oidc", docs_url=None, redoc_url=None)


@app.get("/.well-known/openid-configuration")
def discovery():
    return {"issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/authorize", "token_endpoint": f"{ISSUER}/token",
            "jwks_uri": f"{ISSUER}/jwks", "response_types_supported": ["code"], "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"], "scopes_supported": ["openid", "email", "profile"],
            "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic"],
            "code_challenge_methods_supported": ["S256"]}


@app.get("/jwks")
def jwks():
    return {"keys": [KEY.as_dict(is_private=False)]}


@app.get("/authorize", response_class=HTMLResponse)
def authorize(redirect_uri: str, state: str = "", nonce: str = "", client_id: str = ""):
    if client_id != CLIENT_ID:
        return HTMLResponse("client_id desconhecido", status_code=400)
    links = "".join(
        f'<li><a href="/approve?{escape(urlencode({"email": e, "redirect_uri": redirect_uri, "state": state, "nonce": nonce}))}">{escape(e)}</a>'
        f'{" (email NÃO verificado)" if e.startswith("nao") else ""}</li>' for e in ACCOUNTS)
    return HTMLResponse(f"<!doctype html><meta charset=utf-8><title>Login de teste</title>"
                        f"<body style='font:16px system-ui;max-width:30rem;margin:4rem auto'><h2>Início de sessão de TESTE</h2>"
                        f"<p>Fornecedor falso, só para desenvolvimento. Escolhe uma conta:</p><ul>{links}</ul></body>")


@app.get("/approve")
def approve(email: str, redirect_uri: str, state: str = "", nonce: str = ""):
    code = secrets.token_urlsafe(24)
    CODES[code] = {"email": email, "nonce": nonce}
    return RedirectResponse(f"{redirect_uri}?{urlencode({'code': code, 'state': state})}")


@app.post("/token")
def token(code: str = Form(...), grant_type: str = Form("authorization_code")):
    data = CODES.pop(code, None)
    if not data:
        return JSONResponse({"error": "invalid_grant"}, status_code=400)
    now = int(time.time())
    claims = {"iss": ISSUER, "sub": data["email"], "aud": CLIENT_ID, "iat": now, "exp": now + 3600, "email": data["email"],
              "email_verified": not data["email"].startswith("nao"), "name": data["email"].split("@")[0].title()}
    if data["nonce"]:
        claims["nonce"] = data["nonce"]
    id_token = jwt.encode({"alg": "RS256", "kid": "mock-1"}, claims, KEY).decode()
    return {"access_token": secrets.token_urlsafe(16), "token_type": "Bearer", "expires_in": 3600, "id_token": id_token}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=9000, log_level="warning")
