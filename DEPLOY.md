# Pôr o Universal AI Shopping na internet

Este guia leva-te de um servidor vazio a um site com HTTPS. **Lê primeiro a secção "Riscos legais"**: é a parte que mais pode correr mal.

## 1. Arquitetura

```
Internet ──443──> Caddy (HTTPS automático, cabeçalhos de segurança)
                    ├── /        site estático (landing, termos, privacidade, cookies)
                    └── /app/*   Streamlit (a aplicação)  ── SQLite (volume) + Chromium
 alerts  : atualiza preços dos favoritos e envia emails (só a quem ativou)
 backup  : cópia diária da base de dados (guarda 14)
```

Só o Caddy publica portas (80/443). A API REST **não** está no Compose (não é para utilizadores finais).

## 2. O que precisas

| Item | Notas |
|---|---|
| Servidor Linux (VPS) | mínimo 2 vCPU / 4 GB RAM (o Chromium consome memória). ~6–12 €/mês |
| Domínio | registo A (e AAAA) a apontar para o IP do servidor |
| Docker + Docker Compose | `curl -fsSL https://get.docker.com \| sh` |
| Credenciais Google OIDC | para o início de sessão (secção 4) |
| SMTP (opcional) | só para emails de alerta de preço |

## 3. Passo a passo

```bash
git clone <o-teu-repositorio> app && cd app
cp .env.production.example .env.production      # preenche TODOS os campos marcados
cp .streamlit/secrets.toml.example secrets.toml # credenciais do login (secção 4)
docker compose --env-file .env.production up -d --build
docker compose logs -f app
```

Se a configuração de produção estiver incompleta, a app **recusa arrancar** e mostra o que falta (autenticação, identificação do operador, contacto, API key, etc.). É intencional.

Firewall: abre só 22 (SSH), 80 e 443.

## 4. Início de sessão (Google)

1. Google Cloud Console → APIs e serviços → Credenciais → *ID de cliente OAuth* (aplicação Web).
2. URI de redirecionamento autorizado: `https://<o-teu-dominio>/app/oauth2callback`
3. Põe `client_id` e `client_secret` em `secrets.toml`; gera `cookie_secret` com `python -c "import secrets;print(secrets.token_urlsafe(48))"`.
4. Só são aceites emails **verificados** pelo Google. Para beta fechado: `ALLOWED_EMAILS=a@x.pt,b@y.pt`.

## 5. Variáveis importantes (`.env.production`)

- `DOMAIN`, `SITE_BASE_URL` — o teu domínio.
- `OPERATOR_NAME`, `CONTACT_EMAIL`, `HOSTING_PROVIDER` — identificação legal que aparece nas páginas.
- `RESPECT_ROBOTS=true` e `SCRAPER_USER_AGENT` — **obrigatórios em produção** (a app recusa arrancar sem eles): cumprir o robots.txt e identificar o site às lojas, com contacto (secção 8).
- `DISABLED_STORES=loja1,loja2` — retira lojas de todas as pesquisas (pedido de remoção); reinicia a app para aplicar.
- `ALLOWED_EMAILS` — vazio = qualquer conta Google; preenchido = beta fechado.
- `RATE_SEARCH_PER_MIN`, `MAX_CONCURRENT_SEARCHES`, `PAID_API_DAILY_LIMIT` — limites de abuso e de custo.
- `SEARCH_LOG_RETENTION_DAYS` — apagamento automático do histórico de pesquisas.
- `LEGAL_REVIEWED=false` — enquanto for `false`, as páginas legais mostram a faixa "Rascunho". **Só passa a `true` depois de um advogado as rever.**

## 6. Cópias de segurança e restauro

- Diárias em `appdata:/app/data/backups` (14 mantidas, com verificação de integridade).
- **Uma cópia no mesmo disco não é backup.** Descarrega-as para outra máquina (ex.: `rsync`/`rclone` num cron).
- Restauro: `docker compose stop app alerts` → `docker compose run --rm app python -m scripts.backup --restore <ficheiro>` → `docker compose up -d`.

## 7. Operação

- Atualizar: `git pull && docker compose --env-file .env.production up -d --build`.
- Logs: `docker compose logs --tail 200 app` (rotação 10 MB × 5).
- Monitorização: um serviço externo (UptimeRobot, Better Stack) a verificar `https://<dominio>/`.
- Custos de APIs pagas: limitados por `PAID_API_DAILY_LIMIT`; sem chaves, essas fontes ficam simplesmente desligadas.

## 8. Riscos legais (a sério)

1. **Scraping e Termos de Serviço.** Muitas lojas proíbem recolha automática nos seus termos. Um uso pessoal local é um caso; um serviço público comercial é outro, com risco de cartas de advogados, bloqueios e, em casos extremos, ações por concorrência desleal ou direitos sobre bases de dados (UE). Mitigação incluída: `RESPECT_ROBOTS=true` (cumpre o robots.txt, RFC 9309), limites de ritmo, sem contornar proteções anti-bot. Mitigação recomendada: começar em beta fechado, preferir APIs oficiais/feeds de afiliados, e retirar prontamente uma loja se o pedirem.
2. **RGPD.** Tratas dados pessoais (email, pesquisas, favoritos). Incluído: exportar/apagar dados, retenção limitada, alertas por email só com opt-in, sem fontes/rastreadores de terceiros, cookies estritamente necessários. Falta: **política de privacidade revista**, registo de tratamentos e, se aplicável, contratos com subcontratantes (hosting, SMTP).
3. **Direito do consumidor / publicidade.** Se usares links de afiliado tens de o divulgar claramente (`AFFILIATE_NOTE`). Os preços são indicativos e podem estar desatualizados; a app não vende nada.
4. **Marcas.** Nomes e logótipos de lojas são das respetivas marcas; não sugiras parceria.

Os textos legais incluídos são **modelos**, não aconselhamento jurídico.

## 9. O que tens de fazer tu

- [ ] Servidor, domínio e DNS.
- [ ] Preencher `.env.production` e `secrets.toml`.
- [ ] Criar credenciais Google OIDC.
- [ ] Rever as páginas legais com um profissional e só depois `LEGAL_REVIEWED=true`.
- [ ] Configurar cópia dos backups para fora do servidor.
- [ ] Decidir: beta fechado (recomendado) ou aberto.

## 10. O que foi e não foi verificado

Verificado nesta máquina: PostgreSQL real (servidor embutido), envio SMTP real (servidor local), Caddy real com HTTPS (CA local do Caddy): cabeçalhos, proxy e websocket para a app, redirecionamento 80→443, bloqueio de ficheiros sensíveis; login OIDC completo contra um fornecedor falso; testes de ataque (secção 12).

Não verificado:

- Construção da imagem Docker e arranque no contentor (sem Docker/WSL nesta máquina; o CI do GitHub verifica-o: `.github/workflows/ci.yml`).
- Emissão de certificados Let's Encrypt reais (exige domínio público).
- Login com o Google a sério (exige as tuas credenciais) e SMTP de um fornecedor real (STARTTLS com certificado válido).
- Chaves de APIs pagas reais.

## 11. Limitações conhecidas

- Limitadores em memória: por processo (ok para um único contentor; para escalar horizontalmente precisam de Redis).
- As pesquisas devolvem resultados no fim, não em streaming.
- SQLite serve dezenas de utilizadores em simultâneo; para mais, migra para PostgreSQL.
- Lojas com proteção anti-bot forte ficam como ligação externa, não como resultado.

## 12. Auditoria de segurança (teste de ataque feito localmente)

Ver o relatório final na conversa; correções aplicadas: validação do certificado no STARTTLS, rejeição de injeção de cabeçalhos de email, `/app/_stcore/metrics` bloqueado no Caddy, defesa contra DNS rebinding na API, ReDoS no parser de pedidos, páginas/APIs de lojas com JSON hostil.
Pendente por natureza: o uvicorn confia em `X-Forwarded-For` de 127.0.0.1 por defeito (arranca a API com `--no-proxy-headers` se a expuseres); a imagem Docker deve ser analisada (`docker scout`/`trivy`) quando a construíres.

### Correções da 2.ª auditoria (revisão independente do código)

- **SSRF pelo browser (alta):** o Chromium recusa agora qualquer pedido (e redirecionamento) para endereços internos/privados, valida a página final, bloqueia service workers; e um bloqueio de SSRF no HTTP simples já não "cai" no browser. Testado com Chromium real.
- **`cookie_secret` (alta):** em produção com login a app recusa arrancar se o `secrets.toml` não existir, tiver o `cookie_secret` de exemplo/curto (<32 caracteres), credenciais por preencher ou `redirect_uri` sem https.
- **Redirecionamentos (média):** cada salto valida-se (https, endereço público) ANTES de ser pedido; IPv6 com IPv4 embutido (NAT64, 6to4, Teredo) é tratado como o IPv4.
- **`PATCH /profile` (média):** só aceita campos do perfil; `owner` e outros são recusados (422).
- **Ainda recomendado, não feito:** bloquear à saída (firewall do anfitrião) as redes privadas e o endereço de metadados da cloud para os contentores; pôr o scraping num serviço separado sem base de dados nem `secrets.toml`; limites de pedidos nas ações caras da interface (atualizar preços, confirmar stock, verificar), orçamento de APIs pagas por conta, purga periódica do histórico no contentor de alertas, `secrets.toml` montado só no contentor `app`.

### Bloquear a saída para redes privadas (recomendado no servidor)

A app já recusa endereços internos, mas a defesa em profundidade é do anfitrião: os contentores não têm de poder chegar à rede
interna nem ao endereço de metadados da cloud. No servidor Linux (substitui `br-xxxx` pela rede do projeto, `docker network ls`):

```bash
# regras na cadeia DOCKER-USER (corre antes das regras do Docker); guarda-as com iptables-persistent
for NET in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10; do
  sudo iptables -I DOCKER-USER -i br-xxxx -d $NET -j REJECT
done
sudo iptables -I DOCKER-USER -i br-xxxx -d 172.18.0.0/16 -j ACCEPT   # volta a permitir a própria rede do projeto (ajusta o intervalo)
```

Em fornecedores com firewall próprio (Hetzner, DigitalOcean...) faz o mesmo na consola, em «regras de saída».

**Porque é obrigatório e não só recomendado:** o Chromium valida o nome do host de cada pedido, mas não o IP a que o nome resolve
no momento da ligação. Um atacante com um domínio seu pode responder com um IP público na validação e com um privado na ligação
(DNS rebinding). Isto não se corrige só no código da app; esta regra de saída é o que o impede.

### Conta ligada ao fornecedor de login

Na 1.ª entrada a conta guarda o `iss|sub` do fornecedor; um email que passe a ser de outra pessoa (domínio expirado, conta recriada)
deixa de herdar os dados antigos e vê «Este email está associado a outra identidade». Para o administrador mudar de fornecedor ou
recuperar uma conta, apaga `auth_sub` das preferências desse perfil na base de dados.
