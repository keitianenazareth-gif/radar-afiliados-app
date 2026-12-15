"""Versao web do Radar Afiliados - roda localmente com Flask, usando os
mesmos modulos e as mesmas credenciais (credenciais_locais.py) do app
Android. Nao substitui o app; e' so mais uma forma de acessar, pelo
navegador do notebook.

Rodar: python web/app_web.py  ->  http://localhost:5000
"""

import hashlib
import hmac
import os
import re
import sys
import tempfile
import threading
import time
import uuid
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import (
    Flask,
    Response,
    flash,
    get_flashed_messages,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
import requests
from werkzeug.utils import secure_filename

import produto_manual
from shopee import buscar_produtos, numero

app = Flask(__name__)
# 100MB: a Keiti sobe pela Galeria os videos que grava no celular.
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024
# Sem isso, o navegador pode guardar app.js/estilo.css em cache por horas
# e a Keiti continuar vendo a tela antiga mesmo depois de um deploy novo
# (foi o que aconteceu com o prompt do video nao aparecendo editavel).
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0


def _url_publica(caminho_relativo):
    """Monta uma URL publica e completa (https) a partir de um caminho
    tipo /static/... - necessario pro Kairogen conseguir BAIXAR a foto
    (ele nao enxerga localhost nem caminho relativo). Sem ProxyFix
    configurado, request.host_url viria como 'http://' mesmo no Render
    (que fica atras de um proxy https), entao usamos o dominio fixo
    conhecido - da pra trocar via variavel de ambiente se precisar
    (ex.: testando local com ngrok)."""
    base = os.environ.get("BASE_URL_PUBLICA", "https://radar-afiliados-web.onrender.com")
    return base.rstrip("/") + caminho_relativo

# ---------------------------------------------------------------------------
# Login: tela propria (/login) + sessao por cookie de 30 dias.
# Usuario/senha vem de credenciais_locais.py ou de variaveis de ambiente.
# Se a senha ficar vazia, o login fica DESLIGADO (uso local).
# Os programas do notebook (fila_ml, espelho_ml, referencias_ig) continuam
# entrando com usuario/senha no cabecalho (HTTP Basic), sem a caixinha do navegador.
# ---------------------------------------------------------------------------

try:
    from credenciais_locais import WEB_USUARIO as _WEB_USUARIO
except ImportError:
    _WEB_USUARIO = ""
try:
    from credenciais_locais import WEB_SENHA as _WEB_SENHA
except ImportError:
    _WEB_SENHA = ""

WEB_USUARIO = os.environ.get("WEB_USUARIO") or _WEB_USUARIO or "revisor"
WEB_SENHA = os.environ.get("WEB_SENHA") or _WEB_SENHA or ""

# Chave que assina o cookie. Nunca um texto fixo do codigo (o repositorio e'
# publico: daria para fabricar um cookie de "logado"). Sem FLASK_SECRET_KEY,
# sai da propria senha: trocar a senha desconecta todo mundo.
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or hashlib.sha256(
    f"radar-afiliados-sessao:{WEB_USUARIO}:{WEB_SENHA}".encode()).hexdigest()
DURACAO_LOGIN = timedelta(days=30)
app.config.update(
    SESSION_COOKIE_NAME="radar_sessao",
    SESSION_COOKIE_HTTPONLY=True,     # JavaScript nao le o cookie
    SESSION_COOKIE_SECURE=True,       # so viaja por https (localhost tambem vale no navegador)
    SESSION_COOKIE_SAMESITE="Lax",    # outro site nao consegue mandar formulario "logado"
    PERMANENT_SESSION_LIFETIME=DURACAO_LOGIN,
    SESSION_REFRESH_EACH_REQUEST=False,
)

ROTAS_ABERTAS = {"/healthz", "/instagram/webhook", "/login", "/static/estilo.css"}
MAX_ERROS_LOGIN = 5               # erros seguidos por IP...
JANELA_ERROS_S = 15 * 60          # ...dentro de 15 min: bloqueia esse IP por 15 min
_erros_login: dict[str, list[float]] = {}
_trava_erros = threading.Lock()


def _impressao_login() -> str:
    """Marca guardada no cookie: deixa de valer se usuario ou senha mudarem."""
    return hmac.new(app.secret_key.encode(), f"{WEB_USUARIO}:{WEB_SENHA}".encode(), "sha256").hexdigest()[:32]


def _credenciais_certas(usuario: str, senha: str) -> bool:
    ok_usuario = hmac.compare_digest((usuario or "").encode(), WEB_USUARIO.encode())
    ok_senha = hmac.compare_digest((senha or "").encode(), WEB_SENHA.encode())
    return ok_usuario and ok_senha


def _ip_cliente() -> str:
    # O Render fica atras da Cloudflare, que grava o IP real em CF-Connecting-IP
    # (o visitante nao consegue falsificar). Sem ela, o ultimo IP da lista do proxy.
    ip = request.headers.get("CF-Connecting-IP", "").strip()
    if not ip:
        ip = request.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
    return ip or request.remote_addr or "?"


def _segundos_bloqueado(ip: str) -> int:
    agora = time.time()
    with _trava_erros:
        erros = [t for t in _erros_login.get(ip, []) if agora - t < JANELA_ERROS_S]
        if erros:
            _erros_login[ip] = erros
        else:
            _erros_login.pop(ip, None)
        if len(erros) >= MAX_ERROS_LOGIN:
            return int(JANELA_ERROS_S - (agora - erros[-1])) + 1
    return 0


def _registrar_erro_login(ip: str) -> int:
    """Anota um erro. Devolve quantas tentativas ainda restam."""
    with _trava_erros:
        erros = _erros_login.setdefault(ip, [])
        erros.append(time.time())
        if len(_erros_login) > 5000:  # nao deixa a memoria crescer sem fim
            _erros_login.clear()
            _erros_login[ip] = erros
        return max(0, MAX_ERROS_LOGIN - len(erros))


def _limpar_erros_login(ip: str) -> None:
    with _trava_erros:
        _erros_login.pop(ip, None)


def _sessao_valida() -> bool:
    marca = session.get("login")
    if not marca or not hmac.compare_digest(str(marca), _impressao_login()):
        return False
    if time.time() - float(session.get("desde") or 0) > DURACAO_LOGIN.total_seconds():
        session.clear()
        return False
    return True


def _destino_seguro(destino: str) -> str:
    """So aceita voltar para uma pagina deste site (nada de //outro-site.com)."""
    destino = (destino or "").strip()
    if not destino.startswith("/") or destino.startswith("//") or destino.startswith("/\\"):
        return "/"
    return destino


@app.context_processor
def _login_no_template():
    return {"login_ligado": bool(WEB_SENHA)}


@app.before_request
def _exigir_login():
    # /healthz: o Render confere se o servico esta no ar (com login, veria 401).
    # /instagram/webhook: a Meta nao tem a senha; a rota confere a assinatura dela.
    if request.path in ROTAS_ABERTAS or request.path.startswith("/static/fonts/"):
        return None
    if not WEB_SENHA:
        return None  # login desligado
    if _sessao_valida():
        return None
    cred = request.authorization
    if cred and cred.type == "basic":  # programas do notebook
        ip = _ip_cliente()
        if _segundos_bloqueado(ip):
            return Response("Muitas tentativas erradas. Tente de novo em 15 minutos.", 429)
        if _credenciais_certas(cred.username, cred.password):
            _limpar_erros_login(ip)
            return None
        _registrar_erro_login(ip)
        return Response("Acesso restrito.", 401)  # sem WWW-Authenticate: o navegador nao abre a caixinha
    quer_json = (request.path.startswith("/api/") or request.method != "GET"
                 or "application/json" in request.headers.get("Accept", ""))
    if quer_json:
        return jsonify({"ok": False, "erro": "Sua sessão expirou. Recarregue a página e entre de novo."}), 401
    destino = request.full_path if request.query_string else request.path
    return redirect(url_for("login", proximo=destino))


@app.route("/login", methods=["GET", "POST"])
def login():
    proximo = _destino_seguro(request.values.get("proximo", "/"))
    if not WEB_SENHA or _sessao_valida():
        return redirect(proximo)
    erro, status = "", 200
    if request.method == "POST":
        ip = _ip_cliente()
        espera = _segundos_bloqueado(ip)
        if espera:
            erro, status = f"Muitas tentativas erradas. Tente de novo em {max(1, espera // 60)} min.", 429
        elif _credenciais_certas(request.form.get("usuario", ""), request.form.get("senha", "")):
            _limpar_erros_login(ip)
            session.clear()
            session.permanent = True
            session["login"] = _impressao_login()
            session["desde"] = time.time()
            return redirect(proximo)
        else:
            restam = _registrar_erro_login(ip)
            time.sleep(1)  # deixa o chute automatico mais lento
            erro, status = ("Usuário ou senha errados." + (f" Restam {restam} tentativa(s)." if restam else
                            " Muitas tentativas: aguarde 15 min."), 401 if restam else 429)
    return render_template("login.html", erro=erro, proximo=proximo,
                           usuario=request.form.get("usuario", "")), status


@app.route("/sair", methods=["POST"])
def sair():
    session.clear()
    return redirect(url_for("login"))


AVISO_ML = (
    "Busca automatica indisponivel: a API do Mercado Livre nao libera "
    "preco/nome de anuncio para apps de terceiros no momento. Cole o "
    "link do produto abaixo."
)

PLATAFORMAS_MANUAIS = {
    # slug: (nome, aviso, link do site - pra abrir e escolher o produto)
    "mercado-livre": ("Mercado Livre", AVISO_ML, "https://www.mercadolivre.com.br"),
    "amazon": ("Amazon", "", "https://www.amazon.com.br"),
    "shein": ("Shein", "", "https://www.shein.com.br"),
    "temu": ("Temu", "", "https://www.temu.com"),
}


def _texto_preco(dados):
    preco = dados.get("preco")
    if isinstance(preco, (int, float)):
        return f"{preco:.2f}"
    return str(dados.get("preco_texto") or preco or "")


def _resumo_robos():
    """Numeros de hoje para o Inicio e a tela de Robos. Se o banco falhar, mostra zerado com aviso."""
    import robo_instagram as ri
    import whatsapp_dados as wd

    resumo = {"whatsapp_ligado": False, "proxima": "", "enviadas": 0, "meta": 0, "por_rodada": 0,
              "fila": 0, "cupons": 0, "ig_ligado": False, "direct_ligado": False, "ig_esperando": 0,
              "ig_quando": "", "ig_erro": ""}
    try:
        agora = wd.agora_brasil()
        config = wd.ler_config()
        hoje = agora.strftime("%d/%m")
        resumo.update(
            whatsapp_ligado=bool(config.get("ativo")),
            proxima=wd.proxima_rodada(config, agora),
            por_rodada=int(config.get("ofertas_por_rodada") or 0),
            meta=len(config.get("rodadas") or []) * int(config.get("ofertas_por_rodada") or 0),
            enviadas=sum(1 for e in wd.ler_log() if e.get("ok") and e.get("tipo") in ("shopee", "fila")
                         and str(e.get("quando", "")).startswith(hoje)),
            fila=len(wd.listar_fila()),
            cupons=sum(1 for c in wd.listar_cupons() if wd.cupom_valido(c)),
        )
        ig_config, execucao = ri.ler_config(), ri.ler_execucao()
        resumo.update(
            ig_ligado=bool(ig_config.get("ativo")),
            direct_ligado=bool(ig_config.get("direct_ativo")),
            ig_esperando=int(execucao.get("esperando") or 0),
            ig_quando=str(execucao.get("quando") or "")[-5:],
            ig_erro=execucao.get("erro") or "",
        )
    except RuntimeError as erro:
        return resumo, str(erro)
    return resumo, ""


# ---------------------------------------------------------------------------
# Paginas
# ---------------------------------------------------------------------------

@app.route("/healthz")
def healthz():
    return "ok", 200


@app.route("/")
def principal():
    plataformas_manuais = [
        (slug, nome) for slug, (nome, _aviso, _link) in PLATAFORMAS_MANUAIS.items()
    ]
    resumo, erro_dados = _resumo_robos()
    return render_template("principal.html", plataformas_manuais=plataformas_manuais,
                           resumo=resumo, erro_dados=erro_dados)


@app.route("/robos")
def robos():
    resumo, erro_dados = _resumo_robos()
    return render_template("robos.html", resumo=resumo, erro_dados=erro_dados)


# ---------------------------------------------------------------------------
# Escritorio: a equipe de robos vista como uma sala, com o Diario de decisoes
# ---------------------------------------------------------------------------

def _status_escritorio():
    """Situacao de cada funcionario para a sala do Escritorio. Nunca levanta erro."""
    import escritorio_dados as ed
    import whatsapp_dados as wd

    resumo, erro_dados = _resumo_robos()
    try:
        vigia = ed.ler_vigia()
    except RuntimeError:
        vigia = {}
    try:
        diario = ed.ler_diario(40)
    except RuntimeError:
        diario = []
    por_agente = vigia.get("por_agente") or {}
    hoje = wd.agora_brasil().strftime("%d/%m")

    def decisoes_hoje(agente):
        return sum(1 for d in diario if d.get("agente") == agente and str(d.get("quando", "")).startswith(hoje))

    agentes = []

    # Gerente / vigia
    problemas = vigia.get("problemas") or []
    if not vigia:
        g_estado, g_fala = "alerta", "Ainda não fiz a primeira conferência"
    elif problemas:
        g_estado, g_fala = "alerta", f"Achei {len(problemas)} problema(s)"
    else:
        g_estado, g_fala = "trabalhando", "Tudo certo por aqui!"
    agentes.append({
        "id": "gerente", "nome": "Gerente", "cargo": "Vigia dos robôs",
        "estado": g_estado, "fala": g_fala,
        "linhas": ([f"Última conferência: {vigia.get('quando')}"] if vigia else [])
                  + [f"⚠️ {p}" for p in problemas] + list(vigia.get("linhas") or [])[:6],
        "link": "", "decisoes": decisoes_hoje("gerente"),
    })

    # Garimpeiro (WhatsApp)
    try:
        import robo_whatsapp
        parado = bool(robo_whatsapp.ROBO_PARADO)
    except Exception:
        parado = False
    w_problemas = list(por_agente.get("garimpeiro") or [])
    if erro_dados:
        w_problemas.append(f"Não consegui ler os dados: {erro_dados}")
    if w_problemas:
        w_estado, w_fala = "problema", "Preciso de ajuda!"
    elif parado or not resumo["whatsapp_ligado"]:
        w_estado, w_fala = "dormindo", "Robô pausado"
    else:
        w_estado = "trabalhando"
        w_fala = f"{resumo['enviadas']} ofertas hoje" + (f" · próxima {resumo['proxima']}" if resumo["proxima"] else "")
    agentes.append({
        "id": "garimpeiro", "nome": "Garimpeiro", "cargo": "Ofertas no grupo do WhatsApp",
        "estado": w_estado, "fala": w_fala,
        "linhas": [f"⚠️ {p}" for p in w_problemas] + [
            f"{resumo['enviadas']} de {resumo['meta']} ofertas enviadas hoje",
            f"Próxima rodada: {resumo['proxima'] or '—'}",
            f"{resumo['fila']} ofertas na fila · {resumo['cupons']} cupons válidos",
        ],
        "link": url_for("whatsapp"), "decisoes": decisoes_hoje("garimpeiro"),
    })

    # Atendente (Instagram QUERO + Direct)
    a_problemas = list(por_agente.get("atendente") or [])
    ig_erro = resumo.get("ig_erro") or ""
    if ig_erro and not a_problemas:
        a_problemas.append(ig_erro[:200])
    if a_problemas:
        vencida = any("venc" in p.lower() or "190" in p or "expired" in p.lower() for p in a_problemas)
        a_estado, a_fala = "problema", ("Minha chave da Meta venceu!" if vencida else "Preciso de ajuda!")
    elif not resumo["ig_ligado"]:
        a_estado, a_fala = "dormindo", "Robô desligado"
    else:
        a_estado, a_fala = "trabalhando", f"{resumo['ig_esperando']} comentários esperando"
    agentes.append({
        "id": "atendente", "nome": "Atendente", "cargo": "Responde QUERO no Instagram",
        "estado": a_estado, "fala": a_fala,
        "linhas": [f"⚠️ {p}" for p in a_problemas] + [
            f"QUERO nos comentários: {'ligado' if resumo['ig_ligado'] else 'desligado'}",
            f"Direct: {'ligado' if resumo['direct_ligado'] else 'desligado'}",
            f"Última conferida: {resumo['ig_quando'] or '—'}",
        ],
        "link": url_for("instagram_robo"), "decisoes": decisoes_hoje("atendente"),
    })

    # Curadora: buscas em alta do dia + nota das ofertas
    import curadoria

    try:
        escolha = wd._ler_json(curadoria.CHAVE_DIA, {})
    except RuntimeError:
        escolha = {}
    termos = escolha.get("termos") or []
    if escolha.get("data") != wd.agora_brasil().strftime("%Y-%m-%d"):
        c_estado, c_fala = "dormindo", "Escolho as buscas na 1ª rodada do dia"
    elif escolha.get("desligada"):
        c_estado, c_fala = "dormindo", "Desfeito hoje: usando a lista fixa"
    elif termos:
        c_estado, c_fala = "trabalhando", "Em alta: " + ", ".join(termos[:2])
    else:
        c_estado, c_fala = "alerta", "Não achei nada em alta hoje"
    fontes = escolha.get("fontes") or {}
    import espelho

    try:
        esp = espelho.ler_resumo()
        converter = espelho.para_converter()
    except RuntimeError:
        esp, converter = {}, []
    linhas_espelho = []
    if esp.get("data") == wd.agora_brasil().strftime("%Y-%m-%d"):
        linhas_espelho.append(
            f"Espelho hoje: {esp.get('mensagens', 0)} mensagens lidas em {esp.get('grupos', 0)} grupos · "
            f"{esp.get('shopee_boas', 0)} boas da Shopee (vão com o seu link) · "
            f"{esp.get('amazon_fila', 0)} da Amazon na reserva (com a sua tag) · "
            f"{esp.get('shopee_fracas', 0)} fracas descartadas · última leitura {esp.get('ultima', '—')}")
        linhas_espelho += [f"⚠️ Espelho: {e}" for e in esp.get("erros") or []]
    else:
        linhas_espelho.append("Espelho: ainda não leu os outros grupos hoje.")
    if converter:
        linhas_espelho.append(f"🔗 {len(converter)} oferta(s) de outras lojas para você converter (lista abaixo):")
        linhas_espelho += [f"{c.get('loja')} · {c.get('texto') or 'oferta'} → {c.get('link')}"
                           for c in converter[:10]]
    agentes.append({
        "id": "curadora", "nome": "Curadora", "cargo": "Escolhe as ofertas e garimpa outros grupos",
        "estado": c_estado, "fala": c_fala,
        "linhas": linhas_espelho + [f"Em alta: {t} ({fontes.get(t, '')})" for t in termos[:10]] + [
            f"Só vai pro grupo oferta com nota {curadoria.NOTA_MINIMA} ou mais (de 0 a 100).",
        ],
        "link": "", "decisoes": decisoes_hoje("curadora"),
    })

    # Especialista do Instagram (mesa "criador"): stories automaticos
    import especialista_ig as esp_ig

    try:
        e_config, e_estado = esp_ig.ler_config(), esp_ig.ler_estado()
    except RuntimeError:
        e_config, e_estado = {}, {"feitos": {}}
    feitos = e_estado.get("feitos") or {}
    publicados = [f for f in feitos.values() if f.get("media_id")]
    grade = esp_ig.grade_stories(e_config) if e_config else []
    horarios = (f"{len(grade)} por dia, das {esp_ig.rotulo(grade[0])} às {esp_ig.rotulo(grade[-1])}"
                if grade else "")
    if not e_config.get("ativo"):
        e_estado_s, e_fala = "dormindo", "Desligada (ligue em Robô do Instagram)"
    elif any(f.get("pulado") for f in feitos.values()):
        e_estado_s, e_fala = "alerta", "Pulei um story por segurança"
    elif e_estado.get("ultimo_erro") and not publicados:
        e_estado_s, e_fala = "problema", "Não consegui publicar"
    else:
        e_estado_s, e_fala = "trabalhando", f"{len(publicados)} story(s) hoje"
    e_linhas = [f"Stories automáticos: {horarios or '—'} ({'ligada' if e_config.get('ativo') else 'desligada'})"]
    # chaves: "08:45" (stories), "carrossel" e, de dias antigos, "10"/"15": ordena como texto
    for hora, f in sorted(feitos.items(), key=lambda kv: str(kv[0]).zfill(5)):
        rotulo = "Carrossel" if hora == "carrossel" else hora
        e_linhas.append(f"{rotulo}: " + (f"publicado às {f.get('quando')} · {f.get('nome')}" if f.get("media_id")
                                        else f"pulado: {f.get('pulado')}"))
    if e_estado.get("ultimo_erro"):
        e_linhas.append(f"⚠️ Último erro: {e_estado['ultimo_erro']}")
    try:
        pendentes = [a for a in esp_ig.ler_agendados() if a.get("status") == "pendente"]
    except RuntimeError:
        pendentes = []
    e_linhas += [f"Carrossel agendado: {a['data'][8:]}/{a['data'][5:7]} às {a['hora']} ({len(a.get('urls') or [])} imagens)"
                 for a in pendentes]
    e_linhas.append("Carrossel das 19h (Canva) e relatório de domingo: em montagem.")
    agentes.append({
        "id": "criador", "nome": "Especialista", "cargo": "Stories e posts do Instagram",
        "estado": e_estado_s, "fala": e_fala, "linhas": e_linhas,
        "link": url_for("instagram_robo"), "decisoes": decisoes_hoje("criador"),
    })

    try:
        videos = wd._ler_json("videomaker:videos", []) or []
    except Exception:  # noqa: BLE001
        videos = []
    hoje = f"{wd.agora_brasil():%d/%m}"
    de_hoje = [v for v in videos if v.get("dia") == hoje]
    novos = [v for v in videos if v.get("status") == "novo"]
    agentes.append({
        "id": "videomaker", "nome": "Videomaker", "cargo": "Vídeos para o Shopee Vídeo",
        "estado": "trabalhando" if de_hoje else ("alerta" if novos else "dormindo"),
        "fala": f"{len(de_hoje)} vídeo(s) hoje" if de_hoje else (f"{len(novos)} vídeo(s) esperando você" if novos
                                                                 else "Esperando a primeira leva"),
        "linhas": [f"Vídeos para você postar no app da Shopee: {len(novos)}",
                   "5 por dia: fotos + texto, com narração e com a Maya."],
        "link": url_for("videomaker"), "decisoes": decisoes_hoje("videomaker"),
    })

    vagas = []
    for ident, nome, cargo, texto in vagas:
        agentes.append({
            "id": ident, "nome": nome, "cargo": cargo, "estado": "vaga", "fala": "Vaga aberta",
            "linhas": [texto, "Em contratação: próximas etapas da equipe."], "link": "", "decisoes": 0,
        })

    try:
        agendados = [{k: a.get(k) for k in ("id", "data", "hora", "status", "link", "erro", "criado", "publicado")}
                     | {"capa": (a.get("urls") or [""])[0], "imagens": len(a.get("urls") or []),
                        "legenda": (a.get("legenda") or "")[:120]}
                     for a in esp_ig.ler_agendados()]
    except RuntimeError:
        agendados = []
    return {"agentes": agentes, "diario": diario, "vigia_quando": vigia.get("quando", ""),
            "agendados": agendados}


@app.route("/escritorio")
def escritorio():
    return render_template("escritorio.html", dados=_status_escritorio())


@app.route("/escritorio/videomaker", methods=["GET", "POST"])
def videomaker():
    """Videos do Videomaker da Shopee: baixar, copiar o nome do produto e a legenda."""
    import whatsapp_dados as wd

    videos = wd._ler_json("videomaker:videos", []) or []
    if request.method == "POST":
        ident, acao = request.form.get("id", ""), request.form.get("acao", "")
        novo = {"postei": "postado", "descartar": "descartado", "voltar": "novo"}.get(acao)
        for v in videos:
            if v.get("id") == ident and novo:
                v["status"] = novo
        wd._gravar_json("videomaker:videos", videos)
        return redirect(url_for("videomaker"))
    return render_template("videomaker.html", videos=list(reversed(videos)))


@app.route("/api/escritorio")
def api_escritorio():
    return jsonify(_status_escritorio())


@app.route("/escritorio/conferir", methods=["POST"])
def escritorio_conferir():
    """O Gerente faz uma conferencia na hora (mesma do vigia agendado)."""
    import vigia

    try:
        vigia.main()
    except Exception as erro:
        return jsonify({"ok": False, "erro": str(erro)}), 500
    return jsonify(_status_escritorio())


@app.route("/escritorio/desfazer/<item_id>", methods=["POST"])
def escritorio_desfazer(item_id):
    import escritorio_dados as ed

    try:
        item = ed.desfazer(item_id)
    except (ValueError, RuntimeError) as erro:
        return jsonify({"ok": False, "erro": str(erro)}), 400
    return jsonify({"ok": True, "item": item})


EXTENSOES_AGENDADO = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}


@app.route("/escritorio/agendar", methods=["POST"])
def escritorio_agendar():
    """Carrossel pronto da Keiti: sobe as imagens no Cloudinary (na ordem) e agenda."""
    import tempfile

    import especialista_ig as esp_ig
    from web import galeria

    arquivos = [a for a in request.files.getlist("imagens") if a and a.filename]
    data, hora = request.form.get("data", "").strip(), request.form.get("hora", "").strip()
    legenda = request.form.get("legenda", "")
    try:  # confere tudo antes de gastar upload
        esp_ig.validar_agendamento(len(arquivos), legenda, data, hora)
    except ValueError as erro:
        return jsonify({"ok": False, "erro": str(erro)}), 400
    for arquivo in arquivos:
        if os.path.splitext(arquivo.filename)[1].lower() not in EXTENSOES_AGENDADO:
            return jsonify({"ok": False, "erro": f"\"{arquivo.filename}\" não é imagem (use JPG ou PNG)."}), 400

    urls = []
    for n, arquivo in enumerate(arquivos):
        extensao = os.path.splitext(arquivo.filename)[1].lower()
        caminho = os.path.join(tempfile.gettempdir(), f"agendado-{int(time.time())}-{n}{extensao}")
        arquivo.save(caminho)
        try:
            urls.append(galeria._upload_cloudinary(caminho, "imagem").get("secure_url", ""))
        except galeria.GaleriaError as erro:
            return jsonify({"ok": False, "erro": f"Imagem {n + 1}: {erro}"}), 502
        finally:
            os.remove(caminho)
    if not all(urls):
        return jsonify({"ok": False, "erro": "O Cloudinary não devolveu o link de alguma imagem."}), 502
    try:
        item = esp_ig.agendar_carrossel(urls, legenda, data, hora)
    except (ValueError, RuntimeError) as erro:
        return jsonify({"ok": False, "erro": str(erro)}), 400
    return jsonify({"ok": True, "item": item})


# Artes prontas que o Claude deixa no repositorio (web/static/perfil/agendar): agenda sem
# precisar baixar no celular e subir de novo. So aceita arquivos dessa pasta.
PASTA_ARTES_PRONTAS = os.path.join(os.path.dirname(__file__), "static", "perfil", "agendar")


@app.route("/escritorio/agendar-pronto", methods=["GET", "POST"])
def escritorio_agendar_pronto():
    import especialista_ig as esp_ig
    from web import galeria

    disponiveis = sorted(f for f in os.listdir(PASTA_ARTES_PRONTAS)
                         if os.path.splitext(f)[1].lower() in EXTENSOES_AGENDADO) \
        if os.path.isdir(PASTA_ARTES_PRONTAS) else []
    resultado = ""
    if request.method == "POST":
        nomes = [n.strip() for n in re.split(r"[,\s]+", request.form.get("arquivos", "")) if n.strip()]
        legenda = request.form.get("legenda", "")
        data, hora = request.form.get("data", "").strip(), request.form.get("hora", "").strip()
        try:
            if any(n not in disponiveis for n in nomes):
                raise ValueError("Algum arquivo não está na pasta de artes prontas.")
            esp_ig.validar_agendamento(len(nomes), legenda, data, hora)
            urls = [galeria._upload_cloudinary(os.path.join(PASTA_ARTES_PRONTAS, n), "imagem").get("secure_url", "")
                    for n in nomes]
            if not all(urls):
                raise RuntimeError("O Cloudinary não devolveu o link de alguma imagem.")
            esp_ig.agendar_carrossel(urls, legenda, data, hora)
            resultado = f"✅ Agendado para {data[8:10]}/{data[5:7]} às {hora} ({len(urls)} imagens)."
        except Exception as erro:  # noqa: BLE001
            resultado = f"⚠️ Não agendei: {erro}"
    return render_template("agendar_pronto.html", disponiveis=disponiveis, resultado=resultado,
                           agendados=esp_ig.ler_agendados())


@app.route("/escritorio/agendados/<item_id>/cancelar", methods=["POST"])
def escritorio_cancelar_agendado(item_id):
    import especialista_ig as esp_ig

    try:
        item = esp_ig.cancelar_agendado(item_id)
    except (ValueError, RuntimeError) as erro:
        return jsonify({"ok": False, "erro": str(erro)}), 400
    return jsonify({"ok": True, "item": item})


@app.route("/shopee")
def shopee():
    return render_template("shopee.html")


@app.route("/geral")
def geral():
    return render_template("geral.html")


@app.route("/plataforma/<slug>")
def plataforma(slug):
    dados = PLATAFORMAS_MANUAIS.get(slug)
    if dados is None:
        return "Plataforma desconhecida.", 404
    nome_plataforma, aviso, link_site = dados
    return render_template(
        "manual.html", nome_plataforma=nome_plataforma, aviso=aviso, link_site=link_site
    )


@app.route("/galeria")
def galeria_pagina():
    from web import galeria

    try:
        itens = galeria.listar_itens()
        destinos = galeria.listar_destinos()
        erro_galeria = None
    except galeria.GaleriaError as erro:
        itens, destinos, erro_galeria = [], [], str(erro)

    return render_template(
        "galeria.html", itens=itens, destinos=destinos, erro_galeria=erro_galeria
    )


@app.route("/edicao", methods=["GET", "POST"])
def edicao():
    """Aba "Edicao": caixa de texto + seletor com os 6 fluxos de IA
    (edicao_ia.rodar_fluxo), mais um jeito de ANEXAR um video (da Galeria
    ou do celular) so pra Keiti ver do lado enquanto escreve o texto - o
    video em si nao e' mandado pra IA, so fica de referencia visual na
    tela (ver o <script> no fim de edicao.html)."""
    from web import galeria
    from web.edicao_ia import FLUXOS_ROTULOS, rodar_fluxo

    try:
        videos_galeria = [i for i in galeria.listar_itens() if i.get("tipo") == "video"]
    except galeria.GaleriaError:
        videos_galeria = []

    resultado = None
    erro = None
    fluxo_escolhido = ""
    texto_enviado = ""

    if request.method == "POST":
        fluxo_escolhido = request.form.get("fluxo", "")
        texto_enviado = request.form.get("texto", "").strip()
        if not texto_enviado:
            erro = "Escreva o texto (roteiro, descricao do material, etc.) antes de enviar."
        else:
            try:
                resultado = rodar_fluxo(fluxo_escolhido, texto_enviado)
            except ValueError as e:
                erro = str(e)
            except RuntimeError as e:
                erro = str(e)
            except Exception as e:  # noqa: BLE001
                erro = f"Erro ao rodar o fluxo: {e}"

    return render_template(
        "edicao.html",
        fluxos=FLUXOS_ROTULOS,
        fluxo_escolhido=fluxo_escolhido,
        texto_enviado=texto_enviado,
        resultado=resultado,
        erro=erro,
        videos_galeria=videos_galeria,
    )


# ---------------------------------------------------------------------------
# API (buscas e campanha) - respostas em JSON, consumidas via fetch() no JS
# ---------------------------------------------------------------------------

@app.route("/api/shopee/buscar", methods=["POST"])
def api_shopee_buscar():
    dados = request.get_json(force=True)
    opcao = str(dados.get("opcao", ""))
    termo = dados.get("termo", "")

    try:
        produtos = buscar_produtos(opcao, termo, limite=10)
    except Exception as erro:
        return jsonify({"erro": str(erro)})

    return jsonify({"itens": produtos})


@app.route("/api/geral/buscar", methods=["POST"])
def api_geral_buscar():
    try:
        produtos = buscar_produtos("5", "", limite=20)
    except Exception as erro:
        return jsonify({"erro": str(erro)})

    itens = [
        {
            "plataforma": "Shopee",
            "nome": str(produto.get("productName") or "Produto"),
            "preco": numero(produto.get("priceMin")),
            "comissao_texto": f"R$ {numero(produto.get('commission')):.2f}",
            "vendas": int(numero(produto.get("sales"))),
            "nota": produto.get("nota") or 0,
            "link": str(produto.get("offerLink") or ""),
            "imagem": str(produto.get("imageUrl") or ""),
        }
        for produto in produtos
    ]
    itens.sort(key=lambda item: item["nota"], reverse=True)
    return jsonify({"itens": itens[:20]})


@app.route("/api/manual/buscar-dados", methods=["POST"])
def api_manual_buscar_dados():
    dados = request.get_json(force=True)
    resultado = produto_manual.buscar_metadados_link(dados.get("link", ""))
    return jsonify(resultado)


@app.route("/api/campanha", methods=["POST"])
def api_campanha():
    dados = request.get_json(force=True)

    try:
        from campanhas_ia import gerar_campanha

        texto = gerar_campanha(
            plataforma=dados.get("plataforma", ""),
            produto=dados.get("nome", ""),
            preco=_texto_preco(dados),
            comissao=dados.get("comissao_texto", ""),
            vendas=str(dados.get("vendas", "") or ""),
            link=dados.get("link", ""),
            observacoes=(
                "Crie conteudo natural para afiliada. Nao invente informacoes."
            ),
        )
    except ImportError:
        return jsonify({"sucesso": False, "erro": "O arquivo campanhas_ia.py nao foi encontrado."})
    except RuntimeError as erro:
        return jsonify({"sucesso": False, "erro": str(erro)})
    except Exception as erro:
        return jsonify({"sucesso": False, "erro": f"Erro ao gerar campanha: {erro}"})

    return jsonify({"sucesso": True, "texto": texto})


def _produto_com_foto_manual(dados):
    """Se a Keiti enviou uma foto propria (upload do celular), essa URL
    substitui a foto raspada da plataforma - vale pros 3 modos."""
    produto = dict(dados)
    foto_manual = (dados.get("foto_manual_url") or "").strip()
    if foto_manual:
        produto["imagem"] = foto_manual
    return produto


@app.route("/api/campanha/video/prompt", methods=["POST"])
def api_campanha_video_prompt():
    """So gera o roteiro (Gemini) + o prompt do modo "Vídeo por IA" -
    NAO chama o Kairogen, entao nao gasta credito nenhum. Serve pra
    Keiti revisar/editar o prompt antes de confirmar a geracao paga
    (ver /api/campanha/video, campo "prompt_video")."""
    dados = request.get_json(force=True)

    if not dados.get("nome"):
        return jsonify({"sucesso": False, "erro": "Produto sem nome."})

    try:
        from campanhas_ia import gerar_roteiro_video

        from web.video_campanha import montar_prompt_video_ia

        roteiro = gerar_roteiro_video(
            plataforma=dados.get("plataforma", ""),
            produto=dados.get("nome", ""),
            preco=_texto_preco(dados),
            comissao=dados.get("comissao_texto", ""),
            vendas=str(dados.get("vendas", "") or ""),
            link=dados.get("link", ""),
        )
        prompt = montar_prompt_video_ia(roteiro)
    except RuntimeError as erro:
        return jsonify({"sucesso": False, "erro": str(erro)})
    except Exception as erro:  # noqa: BLE001
        return jsonify({"sucesso": False, "erro": f"Erro ao gerar o prompt: {erro}"})

    return jsonify({"sucesso": True, "roteiro": roteiro, "prompt": prompt})


@app.route("/api/campanha/foto", methods=["POST"])
def api_campanha_foto():
    """Recebe uma foto enviada manualmente (ex.: tirada/escolhida no
    celular) pra usar no lugar da foto raspada da plataforma. Devolve
    uma URL PUBLICA (obrigatorio: o Kairogen precisa baixar a imagem
    pela internet, nao enxerga arquivo local nem localhost)."""
    arquivo = request.files.get("foto")
    if not arquivo or not arquivo.filename:
        return jsonify({"sucesso": False, "erro": "Nenhuma foto enviada."})

    extensao = os.path.splitext(arquivo.filename)[1].lower()
    if extensao not in (".jpg", ".jpeg", ".png", ".webp"):
        return jsonify(
            {"sucesso": False, "erro": "Formato nao aceito. Use JPG, PNG ou WEBP."}
        )

    pasta = os.path.join(os.path.dirname(__file__), "static", "uploads")
    os.makedirs(pasta, exist_ok=True)
    nome_arquivo = f"{uuid.uuid4().hex[:16]}{extensao}"
    arquivo.save(os.path.join(pasta, nome_arquivo))

    url = _url_publica(url_for("static", filename=f"uploads/{nome_arquivo}"))
    return jsonify({"sucesso": True, "url": url})


@app.route("/api/campanha/video", methods=["POST"])
def api_campanha_video():
    """Gera um video curto (mp4) de divulgacao: foto do produto +
    texto na tela + narracao. Sincrono - pode levar ~30-60s (ou alguns
    minutos no modo "video" com IA).

    dados["modo_video"] escolhe o modo:
        (ausente/"padrao") -> fundo borrado, como sempre foi
        "fundo"            -> fundo gerado por IA (Kairogen, barato)
        "video"            -> video de IA animando a foto real do
                               produto (Kairogen, ate ~50 creditos)

    dados["foto_manual_url"]: se veio de /api/campanha/foto, usa essa
    foto no lugar da foto raspada da plataforma (vale pros 3 modos).

    dados["roteiro"] + dados["prompt_video"] (opcionais, so modo
    "video"): quando a tela ja mostrou o prompt pra Keiti revisar
    (via /api/campanha/video/prompt) e ela confirmou, manda os dois de
    volta aqui - evita gerar um roteiro/narracao diferente do que ela
    viu na hora de confirmar."""
    dados = request.get_json(force=True)

    if not dados.get("nome"):
        return jsonify({"sucesso": False, "erro": "Produto sem nome."})

    modo_ia = dados.get("modo_video") or None
    if modo_ia not in (None, "fundo", "video", "personagem"):
        modo_ia = None

    personagem_url = None
    if modo_ia == "personagem":
        from web.kairogen_media import PERSONAGENS

        personagem_url = PERSONAGENS.get((dados.get("personagem") or "maya").lower())
        if not personagem_url:
            return jsonify({"sucesso": False, "erro": "Personagem inválida."})

    produto = _produto_com_foto_manual(dados)
    roteiro_pronto = dados.get("roteiro")
    prompt_video = (dados.get("prompt_video") or "").strip() or None

    try:
        from web.video_campanha import montar_video

        if roteiro_pronto and roteiro_pronto.get("cenas") and roteiro_pronto.get("narracao"):
            roteiro = roteiro_pronto
        else:
            from campanhas_ia import gerar_roteiro_video

            roteiro = gerar_roteiro_video(
                plataforma=dados.get("plataforma", ""),
                produto=dados.get("nome", ""),
                preco=_texto_preco(dados),
                comissao=dados.get("comissao_texto", ""),
                vendas=str(dados.get("vendas", "") or ""),
                link=dados.get("link", ""),
            )
        caminho_mp4, motor_tts = montar_video(
            produto, roteiro, modo_ia=modo_ia, prompt_video=prompt_video,
            personagem_url=personagem_url,
            animar_personagem=bool(dados.get("animar_personagem")),
        )
    except RuntimeError as erro:
        return jsonify({"sucesso": False, "erro": str(erro)})
    except Exception as erro:  # noqa: BLE001
        return jsonify({"sucesso": False, "erro": f"Erro ao gerar video: {erro}"})

    nome_arquivo = os.path.basename(caminho_mp4)

    # Salva na Galeria automaticamente (Cloudinary+Upstash - sobrevive a
    # reinicio do Render). Best-effort: se falhar, o video gerado ainda
    # e' devolvido normalmente (da pra baixar), so avisamos na tela.
    # A URL do Cloudinary (galeria_url) e' a que o Instagram consegue
    # baixar de verdade - a video_url local (/static/videos/...) nao
    # funciona pro Instagram, so pro preview/download aqui no site.
    aviso_galeria = None
    galeria_url = None
    try:
        from web import galeria

        item_galeria = galeria.adicionar_item(
            caminho_mp4, "video", nome_original=dados.get("nome")
        )
        galeria_url = item_galeria.get("url")
    except Exception as erro:  # noqa: BLE001
        aviso_galeria = f"Vídeo pronto, mas não consegui salvar na Galeria: {erro}"

    return jsonify(
        {
            "sucesso": True,
            "video_url": url_for("static", filename=f"videos/{nome_arquivo}"),
            "galeria_url": galeria_url,
            "narracao": motor_tts,
            "roteiro": roteiro,
            "aviso_galeria": aviso_galeria,
        }
    )


# ---------------------------------------------------------------------------
# Galeria (fotos/videos gerados ou importados - guardados no Cloudinary,
# indice no Upstash. Ver web/galeria.py pro motivo de nao usar disco local)
# ---------------------------------------------------------------------------

@app.route("/galeria/importar", methods=["POST"])
def galeria_importar():
    from web import galeria

    tipo = request.form.get("tipo", "imagem")
    arquivo = request.files.get("arquivo")

    if arquivo and arquivo.filename:
        nome_seguro = secure_filename(arquivo.filename)
        caminho_temp = os.path.join(tempfile.gettempdir(), nome_seguro)
        arquivo.save(caminho_temp)
        try:
            galeria.adicionar_item(caminho_temp, tipo, nome_original=nome_seguro)
        finally:
            os.remove(caminho_temp)

    return redirect(url_for("galeria_pagina"))


@app.route("/galeria/excluir/<item_id>", methods=["POST"])
def galeria_excluir(item_id):
    from web import galeria

    galeria.remover_item(item_id)
    return redirect(url_for("galeria_pagina"))


@app.route("/galeria/destino/alternar", methods=["POST"])
def galeria_alternar_destino():
    from web import galeria

    galeria.alternar_destino(request.form["item_id"], request.form["destino"])
    return redirect(url_for("galeria_pagina"))


@app.route("/galeria/destino/adicionar", methods=["POST"])
def galeria_adicionar_destino():
    from web import galeria

    galeria.adicionar_destino(request.form.get("nome", ""))
    return redirect(url_for("galeria_pagina"))


@app.route("/galeria/destino/remover", methods=["POST"])
def galeria_remover_destino():
    from web import galeria

    galeria.remover_destino(request.form.get("nome", ""))
    return redirect(url_for("galeria_pagina"))


@app.route("/api/instagram/status")
def instagram_status():
    """So leitura: mostra qual conta o token publica. Nao posta nada."""
    from web.instagram_publish import InstagramPublishError, status_conta

    try:
        return jsonify({"ok": True, **status_conta()})
    except InstagramPublishError as erro:
        return jsonify({"ok": False, "erro": str(erro)})


def _midias_escolhidas(ids):
    """Itens da Galeria na ordem escolhida."""
    from web import galeria

    por_id = {item["id"]: item for item in galeria.listar_itens()}
    return [por_id[i] for i in ids if i in por_id]


def _form_publicar(fonte=None):
    """Valores da tela: do formulario, ou vazios ao abrir."""
    fonte = fonte or {}
    return {
        "modo": fonte.get("modo") or "produtos",
        "nome": fonte.get("nome", ""),
        "legenda": fonte.get("legenda", ""),
        "palavra": fonte.get("palavra", ""),
        "produtos": fonte.get("produtos") or [],
        "ids": fonte.get("ids") or [],
    }


def _pagina_publicar(form, problemas=None):
    from web import galeria

    import robo_instagram as ri

    itens, erro_galeria, publicados, robo_ligado = [], "", [], False
    try:
        itens = galeria.listar_itens()
    except galeria.GaleriaError as erro:
        erro_galeria = str(erro)
    try:
        publicados = ri.ler_publicados()[:5]
        robo_ligado = bool(ri.ler_config().get("ativo"))
    except RuntimeError as erro:
        erro_galeria = erro_galeria or str(erro)
    return render_template(
        "instagram_publicar.html", form=form, itens=itens, erro_galeria=erro_galeria,
        publicados=publicados, problemas=problemas or [], robo_ligado=robo_ligado,
        max_produtos=ri.MAX_PRODUTOS,
    )


def _salvar_arquivos_enviados():
    """Sobe para a Galeria os arquivos enviados na hora. Devolve os ids."""
    from web import galeria

    ids = []
    for arquivo in request.files.getlist("arquivos"):
        if not arquivo or not arquivo.filename:
            continue
        nome = secure_filename(arquivo.filename) or "arquivo"
        tipo = "video" if (arquivo.mimetype or "").startswith("video/") else "imagem"
        caminho = os.path.join(tempfile.gettempdir(), f"{uuid.uuid4().hex}-{nome}")
        arquivo.save(caminho)
        try:
            ids.append(galeria.adicionar_item(caminho, tipo, nome_original=nome)["id"])
        finally:
            os.remove(caminho)
    return ids


def _completar_produtos(titulos, fotos, links):
    """Se faltou nome ou foto, tenta pegar do link. Nunca falha."""
    for n, link in enumerate(links):
        if link.strip() and not (titulos[n].strip() and fotos[n].strip()):
            info = produto_manual.buscar_metadados_link(link.strip())
            titulos[n] = titulos[n].strip() or info.get("nome", "")[:80]
            fotos[n] = fotos[n].strip() or info.get("imagem", "")


@app.route("/instagram-publicar", methods=["GET", "POST"])
def instagram_publicar():
    import json

    if request.method == "GET":
        escolhido = request.args.get("item", "")
        return _pagina_publicar(_form_publicar({"ids": [escolhido] if escolhido else []}))

    if request.form.get("editar"):  # voltou da conferencia
        try:
            produtos = json.loads(request.form.get("produtos_json") or "[]")
        except ValueError:
            produtos = []
        return _pagina_publicar(_form_publicar({
            **request.form.to_dict(), "produtos": produtos,
            "ids": request.form.get("ids", "").split(",") if request.form.get("ids") else [],
        }))

    import robo_instagram as ri
    from web import galeria
    from web.instagram_publish import MAX_ITENS_CARROSSEL, url_para_foto

    modo = "diferente" if request.form.get("modo") == "diferente" else "produtos"
    ids = [i for i in request.form.get("ordem", "").split(",") if i] or request.form.getlist("midia")
    problemas = []
    try:
        ids += _salvar_arquivos_enviados()
        midias = _midias_escolhidas(ids)
    except galeria.GaleriaError as erro:
        midias, problemas = [], [str(erro)]
    if not problemas and not 1 <= len(midias) <= MAX_ITENS_CARROSSEL:
        problemas.append(f"Escolha de 1 a {MAX_ITENS_CARROSSEL} fotos ou vídeos.")

    titulos = request.form.getlist("produto_titulo")
    fotos = request.form.getlist("produto_foto")
    links = request.form.getlist("produto_link")
    _completar_produtos(titulos, fotos, links)
    foto_padrao = ""
    if midias:
        foto_padrao = (url_para_foto(midias[0]["url"]) if midias[0].get("tipo") != "video"
                       else midias[0].get("thumbnail_url") or "")
    produtos, erros = ri.produtos_do_formulario(titulos, fotos, links, foto_padrao)
    problemas += erros
    if modo == "produtos" and not produtos and not erros:
        problemas.append("Coloque pelo menos 1 produto, ou escolha Criar diferente.")

    legenda = request.form.get("legenda", "").strip()
    if len(legenda) > 2200:
        problemas.append("A legenda passa de 2.200 letras.")

    form = {"modo": modo, "nome": request.form.get("nome", "").strip(), "legenda": legenda,
            "palavra": request.form.get("palavra", "").strip(), "ids": [m["id"] for m in midias]}
    if problemas:
        rascunho = [{"titulo": t, "foto": f, "link": l} for t, f, l in zip(titulos, fotos, links)
                    if t.strip() or f.strip() or l.strip()]
        return _pagina_publicar(_form_publicar({**form, "produtos": rascunho}), problemas)

    return render_template(
        "instagram_conferir.html", form=form, midias=midias, produtos=produtos,
        produtos_json=json.dumps(produtos, ensure_ascii=False), token=uuid.uuid4().hex,
        sem_quero=bool(produtos) and "quero" not in legenda.lower(),
    )


@app.route("/api/instagram/diagnostico-direct", methods=["GET", "POST"])
def instagram_diagnostico_direct():
    """TEMPORARIA. Sem nomes nem textos na resposta."""
    import robo_instagram as ri
    from web import instagram_publish as ig

    fim = lambda v: str(v or "")[-4:]
    try:
        conta = ri._minha_conta()
        corpo = ri._ler_meta(f"{ig.INSTAGRAM_USER_ID}/conversations",
                             {"platform": "instagram", "fields": "id,updated_time,participants", "limit": 5})
        conversas = []
        alvo = None
        for c in corpo.get("data", []):
            if ri._idade_em_horas(c.get("updated_time")) >= 24:
                continue
            msgs = ri._mensagens_da_conversa(c["id"])
            participantes = [{"fim_id": fim(x.get("id")), "eh_conta": str(x.get("id")) in conta["ids"]}
                             for x in (c.get("participants") or {}).get("data", [])]
            itens = [{"quando": m.get("created_time"), "eh_conta": str((m.get("from") or {}).get("id")) in conta["ids"],
                      "fim_from": fim((m.get("from") or {}).get("id")),
                      "fim_to": [fim(x.get("id")) for x in (m.get("to") or {}).get("data", [])],
                      "story": bool(m.get("story")), "tem_texto": bool(str(m.get("message") or "").strip())}
                     for m in msgs]
            conversas.append({"fim_conversa": fim(c["id"]), "atualizada": c.get("updated_time"),
                              "participantes": participantes, "mensagens": itens})
            if alvo is None and msgs and msgs[0].get("story") and itens[0]["eh_conta"] is False:
                alvo = (msgs[0].get("from") or {}).get("id")
        resultado = {"ok": True, "fim_ids_da_conta": sorted(fim(i) for i in conta["ids"]), "conversas": conversas}
        if request.method == "POST" and alvo:
            texto = ("Oi! Aqui estão os 4 queridinhos do cabelo 💖\n"
                     "1. Óleo Extraordinário Elseve: https://s.shopee.com.br/8KqvfRY3u1\n"
                     "2. Truss Uso Obrigatório: https://s.shopee.com.br/50aThKOLgi\n"
                     "3. Amend Acidificante: https://s.shopee.com.br/4B1MeREkUm\n"
                     "4. Tônico Rapunzel Lola: https://s.shopee.com.br/1Bnk83moh\n"
                     "Preços podem mudar. Links de afiliada.")
            situacao, detalhe = ri._enviar({"id": alvo}, {"text": texto})
            resultado["envio_texto"] = {"situacao": situacao, "detalhe": detalhe if situacao != "ok" else "enviada"}
        return jsonify(resultado)
    except (ig.InstagramPublishError, RuntimeError) as erro:
        return jsonify({"ok": False, "erro": str(erro)})


@app.route("/instagram-publicar/stories-do-dia")
def instagram_publicar_stories():
    from web import stories_dia

    erro = ""
    try:
        kit = stories_dia.ler_kit()
    except RuntimeError as e:
        kit, erro = {}, str(e)
    return render_template("stories_dia.html", kit=kit, erro=erro,
                           de_hoje=bool(kit) and stories_dia.kit_e_de_hoje(kit))


@app.route("/instagram-publicar/stories-do-dia/gerar", methods=["POST"])
def instagram_publicar_stories_gerar():
    from web import galeria, stories_dia

    try:
        from campanhas_ia import encurtar_nomes
    except ImportError:
        encurtar_nomes = None
    try:
        kit = stories_dia.gerar_kit(encurtar_nomes)
        flash(f"✅ Kit pronto: {len(kit['itens'])} stories.")
    except (stories_dia.StoriesError, galeria.GaleriaError, RuntimeError) as erro:
        flash(f"⚠️ Não consegui montar o kit: {erro}")
    return redirect(url_for("instagram_publicar_stories"))


@app.route("/instagram-publicar/story", methods=["POST"])
def instagram_publicar_story():
    """Publica uma foto como story. Sem figurinha: a API da Meta nao permite."""
    from web import galeria
    from web.instagram_publish import InstagramPublishError, publicar_story

    arquivo = request.files.get("story")
    if not arquivo or not arquivo.filename or not (arquivo.mimetype or "").startswith("image/"):
        flash("⚠️ Escolha uma foto para o story.")
        return redirect(url_for("instagram_publicar") + "#story")
    nome = secure_filename(arquivo.filename) or "story.jpg"
    caminho = os.path.join(tempfile.gettempdir(), f"{uuid.uuid4().hex}-{nome}")
    arquivo.save(caminho)
    try:
        item = galeria.adicionar_item(caminho, "imagem", nome_original=nome)
        media_id = publicar_story(item["url"])
    except (galeria.GaleriaError, InstagramPublishError) as erro:
        flash(f"⚠️ O story não foi publicado: {erro}")
        return redirect(url_for("instagram_publicar") + "#story")
    finally:
        os.remove(caminho)
    import robo_instagram as ri

    titulos = request.form.getlist("produto_titulo")
    fotos = request.form.getlist("produto_foto")
    links = request.form.getlist("produto_link")
    _completar_produtos(titulos, fotos, links)
    produtos, _ = ri.produtos_do_formulario(titulos, fotos, links, item["url"])
    if produtos:
        try:
            ri.ligar_story(media_id, request.form.get("nome", ""), produtos)
            flash(f"✅ Story publicado e ligado ao robô do QUERO ({len(produtos)} produtos). "
                  "Ele fica no ar por 24 horas.")
        except RuntimeError as erro:
            flash(f"⚠️ Story publicado (código {media_id}), mas não liguei ao robô: {erro}")
    else:
        flash(f"✅ Story publicado (código {media_id}). Ele fica no ar por 24 horas.")
    return redirect(url_for("instagram_publicar") + "#story")


@app.route("/instagram-publicar/story/ligar", methods=["POST"])
def instagram_ligar_story():
    """Liga ao robo um story ja publicado: codigo do story e uma linha por produto
    (titulo | link da foto | link do produto)."""
    import robo_instagram as ri

    codigo = re.sub(r"\D", "", request.form.get("codigo", ""))
    produtos, problemas = ri.ler_produtos(request.form.get("produtos", ""))
    if not codigo or problemas:
        flash("⚠️ " + (" ".join(problemas) or "Informe o código do story."))
    else:
        ri.ligar_story(codigo, request.form.get("nome", ""), produtos)
        flash(f"✅ Story {codigo} ligado ao robô do QUERO ({len(produtos)} produtos).")
    return redirect(url_for("instagram_publicar") + "#story")


@app.route("/instagram-publicar/confirmar", methods=["POST"])
def instagram_publicar_confirmar():
    import json

    import robo_instagram as ri
    from web import galeria
    from web.instagram_publish import InstagramPublishError, dados_da_midia, publicar_midias

    token = request.form.get("token", "")
    try:
        produtos = json.loads(request.form.get("produtos_json") or "[]")
        midias = _midias_escolhidas(request.form.get("ids", "").split(","))
        if not token or not midias:
            flash("⚠️ Não encontrei o que publicar. Monte o post de novo.")
            return redirect(url_for("instagram_publicar"))
        if not ri.reservar_publicacao(token):
            flash("⚠️ Este post já foi enviado. Confira a lista abaixo antes de montar outro.")
            return redirect(url_for("instagram_publicar"))
    except (ValueError, RuntimeError, galeria.GaleriaError) as erro:
        flash(f"⚠️ Não consegui publicar: {erro}")
        return redirect(url_for("instagram_publicar"))

    legenda = request.form.get("legenda", "")
    nome = request.form.get("nome", "") or legenda[:40] or "Post"
    try:
        media_id = publicar_midias(midias, legenda)
    except InstagramPublishError as erro:
        ri.liberar_publicacao(token)
        flash(f"⚠️ O post não foi publicado: {erro}")
        return redirect(url_for("instagram_publicar"))
    except Exception as erro:  # noqa: BLE001
        # Pode ter saido mesmo assim: nao libera, para nao publicar em dobro.
        flash(f"⚠️ Falha sem resposta clara ({type(erro).__name__}). Confira no Instagram "
              "se o post saiu antes de tentar de novo.")
        return redirect(url_for("instagram_publicar"))

    registro = {"nome": nome[:80], "permalink": "", "produtos": len(produtos), "ligado": False}
    try:
        info = dados_da_midia(media_id)
        registro["permalink"] = info["permalink"]
        if produtos and info["shortcode"]:
            ri.ligar_post(info["shortcode"], nome, produtos, request.form.get("palavra", ""))
            registro["ligado"] = True
    except (InstagramPublishError, RuntimeError, requests.RequestException, ValueError) as erro:
        registro["erro"] = str(erro)[:200]
    try:
        ri.registrar_publicado(registro)
    except RuntimeError:
        pass

    if registro["ligado"]:
        flash(f"✅ Publicado, e o robô do QUERO já cuida deste post ({len(produtos)} produtos).")
    elif produtos:
        flash("⚠️ Publicado, mas não consegui ligar ao robô do QUERO. Cadastre o post em Robôs > Instagram.")
    else:
        flash("✅ Publicado.")
    return redirect(url_for("instagram_publicar"))


# ---------------------------------------------------------------------------
# WhatsApp - controle do robo de ofertas no grupo (robo_whatsapp.py).
# Ajustes, fila, cupons e historico ficam no Upstash (whatsapp_dados.py):
# o robo agendado no GitHub Actions le daqui antes de cada envio.
# ---------------------------------------------------------------------------

_DOMINIOS_LOJA = [
    ("mercadolivre", "Mercado Livre"), ("mercadolibre", "Mercado Livre"),
    ("meli.la", "Mercado Livre"), ("amazon.", "Amazon"), ("amzn.", "Amazon"),
    ("shopee", "Shopee"), ("shein", "Shein"), ("temu", "Temu"),
    ("magazineluiza", "Magalu"), ("magalu", "Magalu"),
]


def _loja_do_link(link):
    link = (link or "").lower()
    return next((loja for trecho, loja in _DOMINIOS_LOJA if trecho in link), "Outra")


def _pagina_whatsapp(lote=None, erro_lote=None, grupos=None, conexao=None):
    import robo_whatsapp
    import whatsapp_dados as wd

    chip = None
    if not robo_whatsapp.conexao_configurada():
        try:
            chip = robo_whatsapp.situacao_chip(timeout=10)
        except Exception as erro:  # noqa: BLE001
            chip = {"estado": f"erro: {str(erro)[:150]}", "numero": ""}
    try:
        import alerta_celular

        link_alerta = alerta_celular.link_assinar()
    except Exception:  # noqa: BLE001
        link_alerta = ""

    contexto = {
        "faltando": robo_whatsapp.whatsapp_configurado(),
        "faltando_conexao": robo_whatsapp.conexao_configurada(),
        "grupos": grupos,
        "chip": chip,
        "conexao": conexao,
        "link_alerta": link_alerta,
        "lojas": wd.LOJAS,
        "lote": lote,
        "erro_lote": erro_lote,
        "hoje": wd.agora_brasil().strftime("%Y-%m-%d"),
        "horas": list(range(6, 24)),
        "erro_dados": None,
    }
    try:
        contexto.update(
            config=wd.ler_config(),
            fila=wd.listar_fila(),
            cupons=wd.listar_cupons(),
            log=wd.ler_log()[:30],
        )
    except RuntimeError as erro:
        contexto.update(config=dict(wd.CONFIG_PADRAO), fila=[], cupons=[], log=[],
                        erro_dados=str(erro))
    return render_template("whatsapp.html", **contexto)


@app.route("/whatsapp")
def whatsapp():
    return _pagina_whatsapp()


@app.route("/whatsapp/previa", methods=["POST"])
def whatsapp_previa():
    import robo_whatsapp
    import whatsapp_dados as wd

    try:
        lote = robo_whatsapp.montar_lote(wd.ler_config(), gerar_links=False)
        return _pagina_whatsapp(lote=lote)
    except Exception as erro:  # noqa: BLE001
        return _pagina_whatsapp(lote=[], erro_lote=str(erro))


@app.route("/whatsapp/pular/<item_id>", methods=["POST"])
def whatsapp_pular(item_id):
    import whatsapp_dados as wd

    wd.pular_produto_shopee(item_id)
    flash("Produto pulado: ele não será enviado nos próximos 10 dias.")
    return redirect(url_for("whatsapp") + "#previa")


@app.route("/whatsapp/ligar", methods=["POST"])
def whatsapp_ligar():
    import whatsapp_dados as wd

    ativo = request.form.get("ativo") == "1"
    wd.salvar_config({"ativo": ativo})
    flash("✅ Robô ligado." if ativo else "⏸️ Robô pausado: nada será enviado até você ligar de novo.")
    return redirect(url_for("whatsapp"))


@app.route("/whatsapp/chip/reconectar", methods=["POST"])
def whatsapp_chip_reconectar():
    """Gera o codigo de 8 digitos (e o QR code) para parear o chip de novo."""
    import robo_whatsapp

    numero = "" if request.form.get("so_qr") else re.sub(r"\D", "", request.form.get("numero", ""))
    if numero and not numero.startswith("55"):
        numero = "55" + numero
    try:
        conexao = robo_whatsapp.pedir_codigo_conexao(numero)
    except Exception as erro:  # noqa: BLE001
        flash(f"Não consegui pedir o código: {erro}")
        return redirect(url_for("whatsapp") + "#chip")
    if conexao.get("estado") == "open":
        flash("✅ O chip já está conectado.")
        return redirect(url_for("whatsapp") + "#chip")
    if not conexao.get("codigo") and not conexao.get("qr"):
        flash("A Evolution não mandou código nem QR code. Tente de novo em 1 minuto.")
        return redirect(url_for("whatsapp") + "#chip")
    return _pagina_whatsapp(conexao=conexao)


@app.route("/whatsapp/alerta/teste", methods=["POST"])
def whatsapp_alerta_teste():
    import alerta_celular

    if alerta_celular.avisar("Teste do aviso do robô",
                             "Se você recebeu isto, os avisos do chip vão chegar no seu celular.",
                             urgente=False):
        flash("✅ Aviso de teste enviado. Confira no app ntfy do celular.")
    else:
        flash("Não consegui mandar o aviso de teste.")
    return redirect(url_for("whatsapp") + "#chip")


@app.route("/whatsapp/grupos", methods=["POST"])
def whatsapp_grupos():
    """Busca os grupos do chip na Evolution API pra Keiti escolher."""
    import robo_whatsapp

    faltando = robo_whatsapp.conexao_configurada()
    if faltando:
        flash("Falta configurar no Render: " + ", ".join(faltando) + ".")
        return redirect(url_for("whatsapp") + "#grupo")
    try:
        grupos = robo_whatsapp.listar_grupos()
    except Exception as erro:  # noqa: BLE001
        flash(f"Não consegui buscar os grupos: {erro}")
        return redirect(url_for("whatsapp") + "#grupo")
    if not grupos:
        flash("Nenhum grupo encontrado no chip. Confira se o chip está no grupo "
              "e se a instância está conectada.")
    return _pagina_whatsapp(grupos=grupos)


@app.route("/whatsapp/grupo/escolher", methods=["POST"])
def whatsapp_grupo_escolher():
    import whatsapp_dados as wd

    grupo_id = request.form.get("grupo_id", "").strip()
    nome = request.form.get("grupo_nome", "").strip()
    if not grupo_id.endswith("@g.us"):
        flash("Grupo inválido.")
        return redirect(url_for("whatsapp") + "#grupo")
    try:
        wd.salvar_config({"grupo_id": grupo_id, "grupo_nome": nome})
        flash(f"✅ Grupo escolhido: {nome or grupo_id}. Agora toque em ENVIAR TESTE.")
    except RuntimeError as erro:
        flash(f"Não consegui salvar o grupo: {erro}")
    return redirect(url_for("whatsapp") + "#grupo")


@app.route("/whatsapp/grupo/teste", methods=["POST"])
def whatsapp_grupo_teste():
    import robo_whatsapp

    faltando = robo_whatsapp.whatsapp_configurado()
    if faltando:
        flash("Ainda falta: " + ", ".join(faltando) + ".")
        return redirect(url_for("whatsapp") + "#grupo")
    try:
        robo_whatsapp.enviar_teste()
        flash("✅ Mensagem de teste enviada! Confira no grupo.")
    except Exception as erro:  # noqa: BLE001
        flash(f"O teste falhou: {erro}")
    return redirect(url_for("whatsapp") + "#grupo")


@app.route("/whatsapp/enviar-agora", methods=["POST"])
def whatsapp_enviar_agora():
    import threading

    import robo_whatsapp

    faltando = robo_whatsapp.whatsapp_configurado()
    if faltando:
        flash("O WhatsApp ainda não está conectado (falta: " + ", ".join(faltando) + ").")
        return redirect(url_for("whatsapp"))

    def _rodar():
        try:
            robo_whatsapp.enviar_lote("enviar agora (site)")
        except Exception as erro:  # noqa: BLE001
            import whatsapp_dados as wd

            wd.registrar("erro", "Falha ao enviar o lote", ok=False, erro=str(erro),
                         origem="enviar agora (site)")

    threading.Thread(target=_rodar, daemon=True).start()
    flash("🚀 Enviando o lote agora. Tem uma pausa entre as mensagens, então leva "
          "alguns minutos. Atualize a página para ver no histórico.")
    return redirect(url_for("whatsapp"))


@app.route("/especialista/referencias", methods=["POST"])
def especialista_referencias():
    """Recebe da tarefa diaria (Chrome da Keiti) os produtos que bombaram em perfis grandes
    de achadinhos. Viram as primeiras buscas da Especialista. Protegida pelo login do site."""
    import especialista_ig
    import whatsapp_dados as dados

    corpo = request.get_json(silent=True) or {}
    termos = []
    for t in (corpo.get("termos") or [])[:20]:
        if isinstance(t, str):
            t = {"termo": t}
        termo = " ".join(str((t or {}).get("termo") or "").split())[:60]
        if termo:
            termos.append({"termo": termo, "perfil": str(t.get("perfil") or "")[:40],
                           "motivo": str(t.get("motivo") or "")[:120]})
    if not termos:
        return jsonify({"ok": False, "erro": "nenhum termo recebido"}), 400
    perfis = [str(p)[:40] for p in (corpo.get("perfis") or [])[:15]]
    dados._gravar_json(especialista_ig.CHAVE_REFERENCIAS,
                       {"quando": time.time(), "termos": termos, "perfis": perfis})
    return jsonify({"ok": True, "termos": len(termos)})


@app.route("/espelho/ml.json")
def espelho_ml_json():
    """Ofertas do Mercado Livre vistas em outros grupos (ate 4h), para a tarefa
    do notebook gerar o meli.la da Keiti. Protegida pelo login do site."""
    import espelho

    try:
        itens = espelho.ml_para_tarefa()
    except Exception as erro:  # noqa: BLE001
        return jsonify({"ok": False, "erro": str(erro), "ofertas": []})
    return jsonify({"ok": True, "ofertas": [
        {"link": i.get("link"), "texto": i.get("texto"), "quando": i.get("quando")} for i in itens]})


@app.route("/whatsapp/fila/adicionar", methods=["POST"])
def whatsapp_fila_adicionar():
    import whatsapp_dados as wd

    # O fila_ml.py (tarefa agendada do Mercado Livre) manda formato=json e
    # recebe a resposta em JSON em vez de voltar para a pagina.
    em_json = request.form.get("formato") == "json"

    def _responder(ok: bool, mensagem: str, situacao: str):
        if em_json:
            return jsonify({"ok": ok, "situacao": situacao, "mensagem": mensagem})
        flash(mensagem)
        return redirect(url_for("ofertas") + "#fila")

    link = request.form.get("link", "").strip()
    if not link.startswith("http"):
        return _responder(False, "Cole o link completo do produto (começando com https://).",
                          "erro")

    loja = request.form.get("loja") or "auto"
    if loja == "auto":
        loja = _loja_do_link(link)
    nome = request.form.get("nome", "").strip()
    preco = request.form.get("preco", "").strip()
    preco_antigo = request.form.get("preco_antigo", "").strip()
    imagem = request.form.get("imagem", "").strip()

    if loja == "Amazon" and em_json:
        # Regra do programa de associados: preco/foto copiados do site nao
        # podem ir na mensagem (o WhatsApp mostra a previa do link sozinho).
        preco = preco_antigo = imagem = ""
    elif not nome or not imagem or not preco:
        info = produto_manual.buscar_metadados_link(link)
        nome = nome or info.get("nome", "")
        imagem = imagem or info.get("imagem", "")
        preco = preco or info.get("preco_texto", "")

    if not nome:
        return _responder(False, "Não consegui pegar o nome do produto sozinho (a loja "
                          "bloqueou). Cole o link de novo e preencha o nome (e o preço, "
                          "se quiser).", "erro")

    if em_json:
        proibida = wd.tem_palavra_bloqueada(
            nome, wd.ler_config().get("palavras_bloqueadas") or [])
        if proibida:
            return _responder(False, f"Palavra bloqueada ({proibida}): {nome[:60]}",
                              "bloqueado")

    repetido = wd.produto_repetido(nome)
    if repetido == "fila":
        return _responder(False, f"Esse produto já está na fila: {nome[:60]}", "repetido")
    if repetido == "enviado" and em_json:
        return _responder(False, f"Esse produto saiu há pouco no grupo: {nome[:60]}",
                          "repetido")
    if em_json:
        tipo = wd.tipo_repetido(nome)
        if tipo:
            return _responder(False, f"Já tem produto desse tipo hoje ({tipo}): {nome[:60]}",
                              "repetido")

    if loja == "Amazon":
        link = wd.aplicar_tag_amazon(link, wd.ler_config().get("amazon_tag", ""))

    # Prazo vem so da tarefa agendada (fila_ml.py); colado na pagina nao vence.
    try:
        vale_ate = float(request.form.get("vale_ate") or 0)
    except ValueError:
        vale_ate = 0
    wd.adicionar_na_fila(loja, link, nome, preco, imagem,
                         request.form.get("observacao", ""), preco_antigo,
                         vale_ate=vale_ate,
                         vale_ate_texto=request.form.get("vale_ate_texto", "").strip(),
                         prioridade=request.form.get("prioridade") == "1",
                         cupom=request.form.get("cupom", ""),
                         reserva=request.form.get("reserva") == "1")
    return _responder(True, f"✅ Adicionado na fila: {nome[:60]}", "adicionado")


@app.route("/whatsapp/fila/remover/<item_id>", methods=["POST"])
def whatsapp_fila_remover(item_id):
    import whatsapp_dados as wd

    wd.remover_da_fila(item_id)
    return redirect(url_for("ofertas") + "#fila")


@app.route("/whatsapp/fila/mover/<item_id>/<direcao>", methods=["POST"])
def whatsapp_fila_mover(item_id, direcao):
    import whatsapp_dados as wd

    wd.mover_na_fila(item_id, -1 if direcao == "cima" else 1)
    return redirect(url_for("ofertas") + "#fila")


@app.route("/whatsapp/cupons/adicionar", methods=["POST"])
def whatsapp_cupons_adicionar():
    import whatsapp_dados as wd

    # O fila_ml.py (tarefa agendada) manda formato=json: recebe JSON, o
    # cupom e' checado contra repetidos e sai uma vez so.
    em_json = request.form.get("formato") == "json"

    def _responder(ok: bool, mensagem: str, situacao: str):
        if em_json:
            return jsonify({"ok": ok, "situacao": situacao, "mensagem": mensagem})
        flash(mensagem)
        return redirect(url_for("cupons"))

    codigo = request.form.get("codigo", "").strip()
    descricao = request.form.get("descricao", "").strip()
    link = request.form.get("link", "").strip()
    if not (codigo or link):
        return _responder(False, "Preencha pelo menos o código do cupom ou o link.", "erro")
    loja = request.form.get("loja") or "Outra"
    if em_json and wd.produto_repetido(descricao or codigo, cupom=True):
        return _responder(False, f"Cupom já cadastrado ou enviado há pouco: {descricao or codigo}",
                          "repetido")
    if loja == "Amazon" and link:
        link = wd.aplicar_tag_amazon(link, wd.ler_config().get("amazon_tag", ""))
    wd.adicionar_cupom(loja, codigo, descricao, link, request.form.get("validade", ""),
                       request.form.get("detalhes", ""), request.form.get("como_ativar", ""),
                       uma_vez=em_json, desconto=request.form.get("desconto", ""),
                       desconto_tipo=request.form.get("desconto_tipo", "%"),
                       minimo=request.form.get("minimo", ""), limite=request.form.get("limite", ""))
    if em_json:
        return _responder(True, f"✅ Cupom cadastrado: {descricao or codigo}", "adicionado")
    return _responder(True, "✅ Cupom cadastrado. Ele sai na primeira rodada do dia (1x por dia, "
                      "até vencer). Para soltar antes, use \"Usar na rodada\".", "adicionado")


@app.route("/whatsapp/cupons/remover/<cupom_id>", methods=["POST"])
def whatsapp_cupons_remover(cupom_id):
    import whatsapp_dados as wd

    wd.remover_cupom(cupom_id)
    return redirect(url_for("cupons"))


def _inteiro(valor, padrao, minimo, maximo):
    try:
        return max(minimo, min(maximo, int(valor)))
    except (TypeError, ValueError):
        return padrao


@app.route("/whatsapp/ajustes", methods=["POST"])
def whatsapp_ajustes():
    import whatsapp_dados as wd

    rodadas = _horarios(request.form.get("rodadas"))

    por_lote = _inteiro(request.form.get("por_lote"), 3, 1, 10)

    def _linhas(campo):
        return [l.strip() for l in request.form.get(campo, "").splitlines() if l.strip()]

    categorias = _linhas("categorias")
    if request.form.get("incluir_geral"):
        categorias = [""] + [c for c in categorias if c]

    wd.salvar_config({
        "rodadas": rodadas,
        "ofertas_por_rodada": _inteiro(request.form.get("ofertas_por_rodada"), 20, 1, 30),
        "por_lote": por_lote,
        "fila_por_lote": _inteiro(request.form.get("fila_por_lote"), 1, 0, por_lote),
        "cupons_por_lote": _inteiro(request.form.get("cupons_por_lote"), 1, 0, 3),
        "amazon_tag": request.form.get("amazon_tag", "").strip(),
        "palavras_bloqueadas": _linhas("palavras_bloqueadas"),
        "categorias": categorias or wd.CATEGORIAS_PADRAO,
        "tema_hora": (_horarios(request.form.get("tema_hora")) or [""])[0],
        "tema_categorias": _linhas("tema_categorias") or wd.CATEGORIAS_BELEZA_PADRAO,
        "ganchos": _linhas("ganchos") or wd.GANCHOS_PADRAO,
        "chamadas": _linhas("chamadas") or wd.CHAMADAS_PADRAO,
        "nome_curto_ia": bool(request.form.get("nome_curto_ia")),
    })
    if not rodadas:
        flash("⚠️ Ajustes salvos, mas sem horário de rodada válido: o robô não vai enviar sozinho.")
    else:
        flash("✅ Ajustes salvos.")
    return redirect(url_for("whatsapp") + "#ajustes")


def _horarios(texto):
    """Horarios separados por virgula ou espaco; o que nao for hora valida fica de fora."""
    return sorted({h for h in re.split(r"[,;\s]+", texto or "")
                   if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", h)})


# ------------------------------------------------------------ cupons

@app.route("/cupons")
def cupons():
    import whatsapp_dados as wd

    hoje, lista, erro_dados = wd.agora_brasil().strftime("%Y-%m-%d"), [], ""
    try:
        lista = wd.listar_cupons()
    except RuntimeError as erro:
        erro_dados = str(erro)
    # Validos primeiro, os que vencem antes em cima; vencidos no fim.
    lista = sorted(lista, key=lambda c: (bool(c.get("validade") and c["validade"] < hoje),
                                         not c.get("validade"), c.get("validade") or ""))
    return render_template(
        "cupons.html", cupons=lista, lojas=wd.LOJAS, hoje=hoje, erro_dados=erro_dados,
        validos=sum(1 for c in lista if wd.cupom_valido(c, hoje)),
        conferidos=sum(1 for c in lista if c.get("conferido") and wd.cupom_valido(c, hoje)),
    )


@app.route("/cupons/<cupom_id>/conferir", methods=["POST"])
def cupom_conferir(cupom_id):
    import whatsapp_dados as wd

    wd.atualizar_cupom(cupom_id, conferido=request.form.get("conferido") == "1")
    return redirect(url_for("cupons"))


@app.route("/cupons/<cupom_id>/usar", methods=["POST"])
def cupom_usar(cupom_id):
    import whatsapp_dados as wd

    wd.atualizar_cupom(cupom_id, prioridade=True)
    flash("✅ Este cupom sai na próxima rodada.")
    return redirect(url_for("cupons"))


# ------------------------------------------------------------ ofertas

@app.route("/ofertas")
def ofertas():
    import robo_whatsapp
    import whatsapp_dados as wd

    erro_dados, fila = "", []
    config = dict(wd.CONFIG_PADRAO)
    try:
        config, fila = wd.ler_config(), wd.listar_fila()
    except RuntimeError as erro:
        erro_dados = str(erro)
    categorias = [c for c in (config.get("categorias") or []) if c][:12]
    return render_template(
        "ofertas.html", config=config, fila=fila, erro_dados=erro_dados, lojas=wd.LOJAS,
        categorias=categorias, faltando=robo_whatsapp.whatsapp_configurado(),
        proxima=wd.proxima_rodada(config, wd.agora_brasil()),
    )


@app.route("/ofertas/ritmo", methods=["POST"])
def ofertas_ritmo():
    import whatsapp_dados as wd

    rodadas = _horarios(request.form.get("rodadas"))
    if not rodadas:
        flash("⚠️ Nada foi salvo: coloque pelo menos um horário, como 07:00.")
        return redirect(url_for("ofertas"))
    wd.salvar_config({"rodadas": rodadas,
                      "ofertas_por_rodada": _inteiro(request.form.get("ofertas_por_rodada"), 20, 1, 30)})
    flash("✅ Ritmo salvo.")
    return redirect(url_for("ofertas"))


@app.route("/api/ofertas/adicionar-shopee", methods=["POST"])
def api_ofertas_adicionar_shopee():
    """O + do garimpo: poe o produto na fila, com link de afiliado."""
    import robo_whatsapp
    import whatsapp_dados as wd

    produto = request.get_json(force=True) or {}
    nome = str(produto.get("productName") or "").strip()
    if not nome:
        return jsonify({"ok": False, "mensagem": "Produto sem nome: não adicionei."})
    try:
        if wd.produto_repetido(nome) == "fila":
            return jsonify({"ok": False, "mensagem": f"Já está na fila: {nome[:60]}"})
        link = robo_whatsapp.link_afiliado_shopee(produto)
        if not link:
            return jsonify({"ok": False, "mensagem": "A Shopee não devolveu o link deste produto."})
        preco = numero(produto.get("priceMin"))
        wd.adicionar_na_fila("Shopee", link, nome, f"{preco:.2f}".replace(".", ",") if preco else "",
                             str(produto.get("imageUrl") or ""))
    except RuntimeError as erro:
        return jsonify({"ok": False, "mensagem": f"Não consegui salvar: {erro}"})
    return jsonify({"ok": True, "mensagem": f"Na fila: {nome[:60]}"})


@app.route("/api/ofertas/converter", methods=["POST"])
def api_ofertas_converter():
    from shopee import gerar_link_curto

    dados = request.get_json(force=True) or {}
    itens = []
    for link in [l.strip() for l in str(dados.get("links") or "").splitlines() if l.strip()][:20]:
        if not link.startswith("https://"):
            itens.append({"link": link, "situacao": "⚠️ Não é um link https: ignorado"})
        elif "shopee" not in link.lower():
            itens.append({"link": link, "situacao": "Outra loja: ficou como estava"})
        else:
            try:
                itens.append({"link": gerar_link_curto(link, ["radar"]), "situacao": "✅ Shopee: seu link"})
            except (RuntimeError, requests.RequestException) as erro:
                itens.append({"link": link, "situacao": f"⚠️ Não converti: {str(erro)[:80]}"})
    return jsonify({"itens": itens})


# ------------------------------------------------------------ robo do Instagram

@app.route("/instagram-robo")
def instagram_robo():
    import robo_instagram as ri

    erro_dados = ""
    config, log, execucao = {}, [], {}
    try:
        config, log, execucao = ri.ler_config(), ri.ler_log(), ri.ler_execucao()
    except RuntimeError as erro:
        erro_dados = str(erro)
    try:
        from web import instagram_token

        conexao = instagram_token.resumo()
    except Exception:  # noqa: BLE001 - a pagina abre mesmo sem o cofrinho
        conexao = {}
    try:
        conexao["webhook_url"] = url_for("instagram_webhook", _external=True, _scheme="https")
        conexao["webhook_senha"] = instagram_token.senha_do_webhook()
    except Exception:  # noqa: BLE001 - sem a chave secreta do app
        pass
    try:
        conexao["grupo_link"] = ri.link_do_grupo()
    except Exception:  # noqa: BLE001
        pass
    try:
        import especialista_ig

        e_cfg = especialista_ig.ler_config()
        grade = especialista_ig.grade_stories(e_cfg)
        especialista = {**e_cfg, "estado": especialista_ig.ler_estado(), "total_stories": len(grade),
                        "referencias": especialista_ig.ler_referencias(),
                        "primeiro": especialista_ig.rotulo(grade[0]), "ultimo": especialista_ig.rotulo(grade[-1])}
    except Exception:  # noqa: BLE001
        especialista = {}
    return render_template("instagram_robo.html", config=config, log=log, execucao=execucao,
                           erro_dados=erro_dados, conexao=conexao, especialista=especialista)


@app.route("/instagram/conectar")
def instagram_conectar():
    """Leva para o Instagram autorizar o app (o botao "Conectar Instagram")."""
    from flask import session

    from web import instagram_token

    estado = uuid.uuid4().hex
    session["ig_estado"] = estado
    return redirect(instagram_token.url_de_autorizacao(estado))


@app.route("/instagram/conectado")
def instagram_conectado():
    """O Instagram volta para ca com o code; troca pela chave de 60 dias e guarda."""
    from flask import session

    from web import instagram_token

    if request.args.get("error"):
        flash("O Instagram não autorizou: " + (request.args.get("error_description") or request.args["error"]))
        return redirect(url_for("instagram_robo"))
    estado = session.pop("ig_estado", None)
    if not estado or not hmac.compare_digest(estado, request.args.get("state") or ""):
        flash("A conexão expirou. Clique de novo em \"Conectar Instagram\".")
        return redirect(url_for("instagram_robo"))
    try:
        salvo = instagram_token.conectar_com_codigo(request.args.get("code") or "")
    except Exception as erro:  # noqa: BLE001
        flash(f"Não consegui conectar o Instagram: {erro}")
        return redirect(url_for("instagram_robo"))
    conta = "@" + salvo["username"] if salvo.get("username") else "a conta"
    flash(f"✅ Instagram conectado ({conta}). A chave vale 60 dias e o robô renova sozinho.")
    return redirect(url_for("instagram_robo"))


@app.route("/instagram-robo/especialista", methods=["POST"])
def instagram_especialista_ligar():
    import especialista_ig

    ativo = request.form.get("ativo") == "1"
    especialista_ig.salvar_config({"ativo": ativo})
    flash("✅ Especialista ligada: publica stories sozinha às 10h e 15h." if ativo
          else "⏸ Especialista desligada: não publica mais stories sozinha.")
    return redirect(url_for("instagram_robo"))


@app.route("/instagram/webhook", methods=["GET", "POST"])
def instagram_webhook():
    """A Meta chama aqui quando chega mensagem no Direct ou comentario.
    GET = verificacao (uma vez, no painel). POST = aviso: roda o robo na hora."""
    from web import instagram_token

    try:
        senha = instagram_token.senha_do_webhook()
    except Exception:  # noqa: BLE001 - sem a chave secreta do app
        return Response("indisponivel", 503)
    if request.method == "GET":
        if (request.args.get("hub.mode") == "subscribe"
                and hmac.compare_digest(request.args.get("hub.verify_token", ""), senha)):
            return Response(request.args.get("hub.challenge", ""), 200, mimetype="text/plain")
        return Response("senha errada", 403)

    if not instagram_token.assinatura_ok(request.get_data(), request.headers.get("X-Hub-Signature-256", "")):
        return Response("assinatura invalida", 403)

    # Varios avisos juntos: so 1 robo rodando por vez no site; quem chegar no meio
    # marca "roda de novo" e a mesma linha de trabalho roda mais uma vez no fim.
    _WEBHOOK["de_novo"] = True
    if _WEBHOOK["trava"].acquire(blocking=False):
        threading.Thread(target=_webhook_trabalhar, daemon=True).start()
    # Responde 200 na hora (a Meta exige resposta rapida); o robo roda em segundo plano.
    return Response("ok", 200)


_WEBHOOK = {"trava": threading.Lock(), "de_novo": False}

# VIGIA RAPIDO (14/12): a Meta so manda webhook para app "publicado", e o nosso ainda esta em
# desenvolvimento. Enquanto isso, o site olha a cada VIGIA_RAPIDO_S se chegou comentario ou
# Direct novo (2 chamadas leves) e, se chegou, roda o robo na hora. O Railway continua
# conferindo a cada 10 min e visitando o /healthz para o Render gratuito nao dormir.
VIGIA_RAPIDO_S = 60
_VIGIA_RAPIDO = {"iniciado": False, "retrato": None, "ultima": "", "erro": ""}


def _vigia_rapido_loop():
    from web import instagram_token

    time.sleep(20)
    while True:
        try:
            import robo_instagram as ri

            instagram_token.usar_token_atual()
            retrato = ri.sinal_de_novidade()
            if _VIGIA_RAPIDO["retrato"] is not None and retrato != _VIGIA_RAPIDO["retrato"]:
                print(f"Vigia rapido: novidade no Instagram -> {ri.rodar_agora(tentativas=2, espera_s=15)}")
            _VIGIA_RAPIDO.update(retrato=retrato, erro="",
                                 ultima=time.strftime("%d/%m %H:%M", time.localtime(time.time() - 3 * 3600)))
        except Exception as erro:  # noqa: BLE001 - o vigia nunca derruba o site
            _VIGIA_RAPIDO["erro"] = f"{type(erro).__name__}: {str(erro)[:150]}"
            print(f"Vigia rapido: {_VIGIA_RAPIDO['erro']}")
        time.sleep(VIGIA_RAPIDO_S)


def _iniciar_vigia_rapido():
    if _VIGIA_RAPIDO["iniciado"] or os.environ.get("VIGIA_RAPIDO") == "0" or not os.environ.get("RENDER"):
        return
    _VIGIA_RAPIDO["iniciado"] = True
    # Importa tudo aqui, na linha principal, ANTES de abrir a thread: importar o mesmo modulo
    # em duas threads ao mesmo tempo travava o site ("partially initialized module whatsapp_dados").
    import robo_instagram  # noqa: F401
    import whatsapp_dados  # noqa: F401
    from web import instagram_token  # noqa: F401

    threading.Thread(target=_vigia_rapido_loop, daemon=True).start()


_iniciar_vigia_rapido()


def _webhook_trabalhar():
    from web import instagram_token

    try:
        while _WEBHOOK["de_novo"]:
            _WEBHOOK["de_novo"] = False
            try:
                import robo_instagram as ri

                instagram_token.usar_token_atual()
                print(f"Webhook Instagram: {ri.rodar_agora()}")
            except Exception as erro:  # noqa: BLE001 - o Railway confere de novo em 10 min
                print(f"Webhook Instagram: falhou ({type(erro).__name__}: {erro})")
    finally:
        _WEBHOOK["trava"].release()


@app.route("/instagram-robo/especialista/carrossel", methods=["POST"])
def instagram_especialista_carrossel():
    """Liga/desliga o carrossel das 19h, ou pede 1 carrossel de teste agora."""
    import especialista_ig
    import whatsapp_dados as dados

    if request.form.get("teste") == "1":
        agora = dados.agora_brasil()
        especialista_ig.salvar_config({"teste_carrossel": {"data": f"{agora:%Y-%m-%d}", "hora": agora.hour}})
        flash("🧪 Carrossel de teste pedido: a Especialista publica no feed na próxima rodada do robô "
              "(em até 10 minutos; montar e conferir as fotos leva alguns minutos). Conta como o post do dia.")
    elif request.form.get("estilo_stories") in ("classico", "revista", "divertido"):
        estilo = request.form["estilo_stories"]
        especialista_ig.salvar_config({"stories_estilo": estilo})
        flash({"revista": "✅ Stories no estilo REVISTA a partir do próximo horário.",
               "divertido": "🎉 Stories no estilo DIVERTIDO (alternando com a listinha de 4) a partir do próximo horário.",
               }.get(estilo, "✅ Stories de volta ao estilo clássico."))
    elif request.form.get("estilo") in ("classico", "revista"):
        estilo = request.form["estilo"]
        especialista_ig.salvar_config({"carrossel_estilo": estilo})
        flash("✅ Carrossel das 19h no estilo REVISTA." if estilo == "revista"
              else "✅ Carrossel das 19h de volta ao estilo clássico.")
    else:
        ativo = request.form.get("ativo") == "1"
        especialista_ig.salvar_config({"carrossel_ativo": ativo})
        flash("✅ Carrossel das 19h ligado." if ativo else "⏸ Carrossel das 19h desligado.")
    return redirect(url_for("instagram_robo"))


# Previa do carrossel: monta de verdade (Shopee + Gemini), mas NAO publica.
# Roda numa linha separada porque leva alguns minutos; as laminas ficam em
# web/static/videos/previa-carrossel-*.jpg (pasta fora do Git).
_PREVIA_CARROSSEL = {"rodando": False, "erro": "", "laminas": [], "legenda": "", "estilo": "", "quando": ""}


def _montar_previa_carrossel(estilo: str) -> None:
    import glob

    import whatsapp_dados as dados
    from web import carrossel_dia as cd

    pasta = os.path.join(os.path.dirname(__file__), "static", "videos")
    os.makedirs(pasta, exist_ok=True)
    try:
        feito = cd.montar(evitar=set(), estilo=estilo)
        for antigo in glob.glob(os.path.join(pasta, "previa-carrossel-*.jpg")):
            os.remove(antigo)
        marca = int(time.time())
        nomes = []
        for n, lamina in enumerate(feito["laminas"]):
            nome = f"previa-carrossel-{marca}-{n}.jpg"
            lamina.save(os.path.join(pasta, nome), quality=88)
            nomes.append(nome)
        _PREVIA_CARROSSEL.update(erro="", laminas=nomes, legenda=feito["legenda"], estilo=estilo,
                                 quando=f"{dados.agora_brasil():%d/%m %H:%M}")
    except Exception as erro:  # noqa: BLE001
        _PREVIA_CARROSSEL.update(erro=str(erro)[:300], laminas=[])
    finally:
        _PREVIA_CARROSSEL["rodando"] = False


_REEL = {"rodando": False, "erro": "", "video": "", "quando": ""}


def _montar_reel(urls: list, manchete: str, pilula: str, pergunta: str = "") -> None:
    import shutil

    import whatsapp_dados as dados
    from web import reel_lista

    try:
        caminho = reel_lista.montar(urls, manchete, pilula, pergunta)
        pasta = os.path.join(os.path.dirname(__file__), "static", "videos")
        os.makedirs(pasta, exist_ok=True)
        nome = f"reel-{int(time.time())}.mp4"
        shutil.move(caminho, os.path.join(pasta, nome))
        _REEL.update(erro="", video=nome, quando=f"{dados.agora_brasil():%d/%m %H:%M}")
    except Exception as erro:  # noqa: BLE001
        _REEL.update(erro=str(erro)[:300], video="")
    finally:
        _REEL["rodando"] = False


@app.route("/instagram-robo/reel", methods=["GET", "POST"])
def instagram_reel():
    """Monta um Reel de lista com as artes dos stories (nao publica)."""
    if request.method == "POST" and not _REEL["rodando"]:
        urls = [u.strip() for u in request.form.get("artes", "").split() if u.strip().startswith("https://")]
        _REEL.update(rodando=True, erro="", video="")
        threading.Thread(target=_montar_reel, daemon=True,
                         args=(urls, request.form.get("manchete", ""), request.form.get("pilula", ""),
                               request.form.get("pergunta", ""))).start()
        return redirect(url_for("instagram_reel"))
    try:
        import whatsapp_dados as wd

        ultimo = wd._ler_json("reel:ultimo", {})
    except Exception:  # noqa: BLE001
        ultimo = {}
    return render_template("reel.html", reel=_REEL, ultimo=ultimo)


_PREVIA_STORIES = {"rodando": False, "erro": "", "artes": [], "quando": ""}


def _montar_previa_stories(estilo: str = "revista") -> None:
    import glob

    import whatsapp_dados as dados
    from shopee import numero
    from web import stories_dia as sd
    from web import stories_revista as sr

    pasta = os.path.join(os.path.dirname(__file__), "static", "videos")
    os.makedirs(pasta, exist_ok=True)
    try:
        escolhidos = sd.escolher_ofertas(quantidade=3, evitar=set())
        if not escolhidos:
            raise RuntimeError("não achei oferta boa com foto de ambiente agora")
        for antigo in glob.glob(os.path.join(pasta, "previa-story-*.jpg")):
            os.remove(antigo)
        agora, marca, nomes = dados.agora_brasil(), int(time.time()), []
        from web import stories_divertido as sv

        desenhar = sv.montar_arte if estilo == "divertido" else sr.montar_arte
        for n, (p, foto) in enumerate(escolhidos):
            arte = desenhar(foto, sd.nome_da_arte(p.get("productName") or ""), numero(p.get("priceMin")),
                            numero(p.get("priceDiscountRate")), numero(p.get("ratingStar")),
                            numero(p.get("sales")), f"{agora:%d/%m}")
            nome = f"previa-story-{marca}-{n}.jpg"
            arte.save(os.path.join(pasta, nome), quality=88)
            nomes.append(nome)
        if estilo == "divertido":
            mais = sd.escolher_ofertas(quantidade=4, evitar={str(p.get("itemId")) for p, _ in escolhidos})
            if len(mais) == 4:
                arte = sv.montar_listinha([f for _, f in mais], "4 achadinhos de hoje", f"{agora:%d/%m}",
                                          [numero(p.get("priceMin")) for p, _ in mais])
                nome = f"previa-story-{marca}-listinha.jpg"
                arte.save(os.path.join(pasta, nome), quality=88)
                nomes.append(nome)
            for i in range(3):
                nome = f"previa-story-{marca}-capa{i}.jpg"
                sv.montar_capa_fixada(i).save(os.path.join(pasta, nome), quality=90)
                nomes.append(nome)
        _PREVIA_STORIES.update(erro="", artes=nomes, quando=f"{agora:%d/%m %H:%M}")
    except Exception as erro:  # noqa: BLE001
        _PREVIA_STORIES.update(erro=str(erro)[:300], artes=[])
    finally:
        _PREVIA_STORIES["rodando"] = False


@app.route("/instagram-robo/stories/previa", methods=["GET", "POST"])
def instagram_stories_previa():
    if request.method == "POST" and not _PREVIA_STORIES["rodando"]:
        estilo = "divertido" if request.form.get("estilo") == "divertido" else "revista"
        _PREVIA_STORIES.update(rodando=True, erro="", artes=[], estilo=estilo)
        threading.Thread(target=_montar_previa_stories, args=(estilo,), daemon=True).start()
        return redirect(url_for("instagram_stories_previa"))
    return render_template("stories_previa.html", previa=_PREVIA_STORIES)


@app.route("/instagram-robo/carrossel/previa", methods=["GET", "POST"])
def instagram_carrossel_previa():
    if request.method == "POST" and not _PREVIA_CARROSSEL["rodando"]:
        estilo = "revista" if request.form.get("estilo") != "classico" else "classico"
        _PREVIA_CARROSSEL.update(rodando=True, erro="", laminas=[], legenda="")
        threading.Thread(target=_montar_previa_carrossel, args=(estilo,), daemon=True).start()
        return redirect(url_for("instagram_carrossel_previa"))
    return render_template("carrossel_previa.html", previa=_PREVIA_CARROSSEL)


@app.route("/instagram-robo/especialista/teste", methods=["POST"])
def instagram_especialista_teste():
    """Pede 1 story de teste: o Railway publica na proxima rodada (ate 10 min)."""
    import especialista_ig
    import whatsapp_dados as dados

    agora = dados.agora_brasil()
    minuto = agora.hour * 60 + agora.minute
    especialista_ig.salvar_config({"ativo": True, "teste": {"data": f"{agora:%Y-%m-%d}", "minuto": minuto}})
    flash(f"🧪 Story de teste pedido para as {especialista_ig.rotulo(minuto)}: a Especialista publica na próxima rodada "
          "do robô (em até 10 minutos). Recarregue esta página depois para ver o resultado.")
    return redirect(url_for("instagram_robo"))


@app.route("/instagram-robo/ligar", methods=["POST"])
def instagram_robo_ligar():
    import robo_instagram as ri

    ativo = request.form.get("ativo") == "1"
    ri.salvar_config({"ativo": ativo})
    flash("✅ Robô ligado: ele responde na próxima conferida, em até 10 minutos." if ativo
          else "⏸️ Robô desligado: nenhuma mensagem será enviada.")
    return redirect(url_for("instagram_robo"))


@app.route("/instagram-robo/direct", methods=["POST"])
def instagram_robo_direct():
    import robo_instagram as ri

    ativo = request.form.get("ativo") == "1"
    ri.salvar_config({"direct_ativo": ativo})
    flash("✅ Resposta do Direct ligada: começa na próxima conferida, em até 10 minutos." if ativo
          else "⏸️ Resposta do Direct desligada.")
    return redirect(url_for("instagram_robo"))


@app.route("/instagram-robo/botao-pronto", methods=["POST"])
def instagram_robo_botao_pronto():
    import robo_instagram as ri
    from web.instagram_publish import InstagramPublishError

    ligar = request.form.get("ligar") == "1"
    try:
        ri.trocar_botao_pronto(ligar)
        flash("✅ Botão pronto ativado no Direct." if ligar else "✅ Botão pronto removido do Direct.")
    except InstagramPublishError as erro:
        flash(f"⚠️ Não consegui mudar o botão: {erro}")
    return redirect(url_for("instagram_robo"))


@app.route("/instagram-robo/post", methods=["POST"])
def instagram_robo_post():
    import robo_instagram as ri

    codigo = ri.codigo_do_post(request.form.get("post", ""))
    produtos, problemas = ri.ler_produtos(request.form.get("produtos", ""))
    if not codigo:
        problemas.insert(0, "Não reconheci o link do post.")
    if problemas:
        flash("⚠️ Nada foi salvo. " + " ".join(problemas))
        return redirect(url_for("instagram_robo"))
    ri.ligar_post(codigo, request.form.get("nome", ""), produtos, request.form.get("palavra", ""))
    flash("✅ Post salvo.")
    return redirect(url_for("instagram_robo"))


@app.route("/instagram-robo/post/<codigo>/remover", methods=["POST"])
def instagram_robo_remover(codigo):
    import robo_instagram as ri

    posts = dict(ri.ler_config().get("posts") or {})
    posts.pop(codigo, None)
    ri.salvar_config({"posts": posts})
    flash("✅ O robô não responde mais nesse post.")
    return redirect(url_for("instagram_robo"))


if __name__ == "__main__":
    # threaded=True: a geracao de video (dezenas de segundos) nao trava
    # o resto do site enquanto roda.
    #
    # debug fica LIGADO por padrao (uso local). Ao expor o site para fora
    # (ngrok etc.), rode com  FLASK_DEBUG=0  -> desliga o debugger do
    # Werkzeug, que permite execucao de codigo remoto se ficar acessivel.
    debug = os.environ.get("FLASK_DEBUG", "1") != "0"
    app.run(debug=debug, port=5000, threaded=True)
