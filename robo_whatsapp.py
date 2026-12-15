"""
robo_whatsapp.py
----------------
Manda LOTES de ofertas no grupo de promocoes do WhatsApp, sozinho.

Cada lote tem:
    - ate 1 cupom cadastrado na pagina /whatsapp (cada cupom sai no
      maximo 1x por dia, ate vencer);
    - ofertas da FILA (links de Mercado Livre, Amazon, Shein... colados
      pela Keiti na pagina /whatsapp), na ordem em que foram colados;
    - o resto completado com ofertas da Shopee escolhidas sozinhas:
      mais vendidos, maior comissao e maiores descontos, em categorias e
      paginas que mudam a cada horario, sem repetir produto por 10 dias
      (nem o mesmo produto vendido por outra loja: compara codigo, foto e
      nome) e pulando produtos com palavras proibidas.

Os links da Shopee saem como link curto de afiliada com a marcacao
(subId) "whatsapp". As fotos saem com a marca d'agua @clube.doquero
(marca_dagua.py; MARCA_DAGUA=0 desliga). Envio pela Evolution API, com pausa entre mensagens.
Os ajustes (ligado/pausado, horarios, quantidades, palavras proibidas,
tag da Amazon) ficam no Upstash e sao editados pela pagina /whatsapp.

O WhatsApp e' conectado por um NUMERO EXCLUSIVO (chip separado), nunca o
numero pessoal: conexao nao oficial pode levar a banimento do numero.

Uso (no notebook, pra testar):
    python robo_whatsapp.py --teste          -> mostra o lote, NAO envia
    python robo_whatsapp.py --listar-grupos  -> mostra os grupos e seus IDs
    python robo_whatsapp.py --agora          -> envia um lote ja (ignora horario)
    python robo_whatsapp.py                  -> envia se for hora de uma rodada

No Railway roda a cada 10 minutos e, nos horarios de rodada da pagina /whatsapp,
manda a rodada inteira de uma vez: a fila misturada com a Shopee. Se faltar
oferta boa, a rodada sai menor e fica um aviso no registro de envios.

Variaveis de ambiente / Secrets do GitHub / Environment do Render:
    SHOPEE_APP_ID, SHOPEE_SECRET, UPSTASH_REDIS_REST_URL, UPSTASH_REDIS_REST_TOKEN
    WHATSAPP_API_URL     endereco da Evolution API
    WHATSAPP_API_KEY     chave (apikey) da Evolution API
    WHATSAPP_INSTANCIA   nome da instancia conectada ao chip
    WHATSAPP_GRUPO_ID    (opcional) ID do grupo - o normal e' escolher o grupo
                         na pagina /whatsapp, que salva no Upstash
Opcionais: WHATSAPP_PAUSA_MIN / WHATSAPP_PAUSA_MAX (segundos, padrao 40 / 90), so para o "Enviar agora"
"""

from __future__ import annotations

import os
import random
import re
import sys
import time

import requests

import whatsapp_dados as dados
from shopee import _consultar_api, gerar_link_curto, numero

VARIAVEIS_WHATSAPP = ("WHATSAPP_API_URL", "WHATSAPP_API_KEY", "WHATSAPP_INSTANCIA")

# Filtro de qualidade minima pra nao mandar produto ruim no grupo.
VENDAS_MINIMAS = 100
NOTA_MINIMA = 4.5      # estrelas (so vale quando a Shopee informa)
DESCONTO_MINIMO = 30   # % (o mesmo do Mercado Livre e da Amazon)

# PARADA DE EMERGENCIA (25/11/2026, religado em 30/11): o grupo do WhatsApp foi suspenso e a
# Keiti pediu para parar o robo. Com True, nada e' enviado (nem pelo
# agendamento do Railway/GitHub nem pelo "Enviar agora" da pagina).
# Para voltar: trocar para False, fazer commit e push.
ROBO_PARADO = False
PRECO_MAXIMO = 2500    # R$ (era 100, depois 250; em 13/12 a Keiti pediu tambem produtos caros: eletronicos e eletrodomesticos)
# Produto caro raramente tem 30% de desconto: acima deste preco, basta DESCONTO_MINIMO_CARO.
PRECO_CARO = 150
DESCONTO_MINIMO_CARO = 15
# Buscas de "produto legal" (desejo, presente, tecnologia de casa): 2 sorteadas entram em toda rodada.
PRODUTOS_LEGAIS = [
    "fone bluetooth", "caixa de som bluetooth", "smartwatch", "mini projetor", "luminaria led",
    "fita led", "umidificador", "aspirador portatil", "mop giratorio", "panela eletrica", "mixer",
    "cafeteira", "garrafa termica", "mochila feminina", "relogio feminino", "bolsa feminina",
    "escova secadora", "chapinha", "kit maquiagem", "organizador acrilico", "suporte notebook",
    "ring light", "carregador portatil", "massageador", "tapete sala", "cortina blackout",
    "jogo de panelas", "luminaria de mesa", "mala de viagem", "kit churrasco",
    # 13/12: eletronicos, eletrodomesticos e cama mesa e banho (pedido da Keiti)
    "air fryer", "liquidificador", "batedeira", "sanduicheira", "chaleira eletrica", "panela de pressao eletrica",
    "cafeteira expresso", "aspirador robo", "aspirador vertical", "ventilador", "purificador de agua",
    "forno eletrico", "micro-ondas", "ferro de passar", "tablet", "caixa de som", "headphone", "teclado e mouse",
    "camera de seguranca", "lampada inteligente", "tomada inteligente", "echo dot", "fire tv stick",
    "jogo de cama", "jogo de lencol", "edredom", "cobertor", "kit toalhas", "toalha de banho", "travesseiro",
    "toalha de mesa", "jogo americano", "faqueiro", "aparelho de jantar", "jogo de copos",
]
PRODUTOS_LEGAIS_POR_RODADA = 3
COTA_ML = 10           # (era 4; a Keiti pediu ~10 em 03/12) ofertas do Mercado Livre (fila + reserva) em cada rodada; a Shopee completa
PRECO_MINIMO = 5       # R$ (abaixo disso costuma ser so a variacao mais barata do anuncio)
# Se o GitHub atrasar, o lote ainda sai ate esse tanto de horas depois do horario.
CATEGORIAS_POR_LOTE = 5
TENTATIVAS_BUSCA = 6   # a Shopee falha muito ao acaso ("System Error"); cada tentativa sorteia outra pagina
BELEZA_POR_COMPLEMENTO = 5  # categorias de beleza sorteadas quando a rodada fica curta
PAUSA_RODADA = (10, 20)  # segundos entre as mensagens de uma rodada
PAGINAS = [1, 1, 2, 2, 3, 3, 4, 5, 6, 7, 8]  # sorteia a pagina (as primeiras com mais chance); ate 30/11 era so 1 a 3
CAMPOS_EXTRAS = "shopId productLink ratingStar"
# Tempo maximo das buscas da Shopee numa rodada. Sem limite, com a Shopee lenta
# (5 tentativas x 30 s em dezenas de buscas) a rodada passava de 1 hora, e o
# Railway pula as proximas execucoes enquanto a anterior ainda roda: o robo
# "parava". Esgotado o prazo, a rodada sai com o que ja achou.
LIMITE_BUSCAS_S = 6 * 60
# Tempo maximo de uma execucao agendada inteira (Instagram + rodada). Passou
# disso, ela e' encerrada para nao travar as proximas do Railway.
LIMITE_EXECUCAO_S = 40 * 60
_prazo_buscas = 0.0  # time.time() limite das buscas da rodada atual (0 = sem limite)


def _env(nome: str, padrao: str = "") -> str:
    return os.environ.get(nome, padrao).strip()


def _aviso_actions(nivel: str, titulo: str, texto: str) -> None:
    """No GitHub Actions, aparece como aviso na pagina da execucao."""
    if os.environ.get("GITHUB_ACTIONS"):
        msg = texto.replace("%", "%25").replace("\r", "").replace("\n", "%0A")
        print(f"::{nivel} title={titulo}::{msg}")


def conexao_configurada() -> list:
    """Variaveis de conexao com a Evolution API que ainda faltam."""
    return [n for n in VARIAVEIS_WHATSAPP if not _env(n)]


def grupo_destino() -> str:
    """Grupo escolhido na pagina /whatsapp; o Secret WHATSAPP_GRUPO_ID so
    vale se nenhum grupo tiver sido escolhido la."""
    try:
        escolhido = (dados.ler_config().get("grupo_id") or "").strip()
    except RuntimeError:
        escolhido = ""
    return escolhido or _env("WHATSAPP_GRUPO_ID")


def whatsapp_configurado() -> list:
    """Lista o que ainda falta para o robo conseguir enviar."""
    faltando = conexao_configurada()
    if not grupo_destino():
        faltando.append("grupo (escolha na pagina /whatsapp)")
    return faltando


# ================================================================ Shopee

def _buscar_lista(sort_type: int, termo: str = "", pagina: int = 1) -> list:
    """sortType da API de afiliados: 1 = relevancia, 2 = mais vendidos, 4 = menor preco,
    5 = maior comissao (nao existe ordenacao por desconto)."""
    try:
        return _consultar_api(termo, sort_type, False, CAMPOS_EXTRAS, pagina)
    except RuntimeError as erro:
        # Se a Shopee nao aceitar algum campo extra, busca sem eles.
        if any(c in str(erro) for c in CAMPOS_EXTRAS.split()):
            return _consultar_api(termo, sort_type, False, "", pagina)
        raise


def _categorias_da_vez(categorias: list) -> list:
    """Cada horario pega um grupo diferente de categorias, em rodizio."""
    categorias = categorias or [""]
    rodada = int(time.time() // 3600)  # muda a cada hora
    inicio = (rodada * CATEGORIAS_POR_LOTE) % len(categorias)
    qtd = min(CATEGORIAS_POR_LOTE, len(categorias))
    return [categorias[(inicio + i) % len(categorias)] for i in range(qtd)]


def _juntar(listas: list) -> list:
    vistos, saida = set(), []
    for lista in listas:
        for p in lista:
            k = str(p.get("itemId"))
            if k not in vistos:
                vistos.add(k)
                saida.append(p)
    return saida


def _passa_no_filtro(p: dict, palavras_bloqueadas: list) -> bool:
    if not p.get("imageUrl") or not (p.get("offerLink") or p.get("productLink")):
        return False
    if numero(p.get("sales")) < VENDAS_MINIMAS:
        return False
    preco = numero(p.get("priceMin"))
    minimo = DESCONTO_MINIMO_CARO if preco > PRECO_CARO else DESCONTO_MINIMO
    if numero(p.get("priceDiscountRate")) < minimo:
        return False
    if not PRECO_MINIMO <= preco <= PRECO_MAXIMO:
        return False
    if dados.produto_profissional(p.get("productName", "")):
        return False
    nota = numero(p.get("ratingStar"))
    if nota and nota < NOTA_MINIMA:
        return False
    if dados.tem_palavra_bloqueada(p.get("productName", ""), palavras_bloqueadas):
        return False
    return True


# ---------------------------------------------------------------- produto parecido
# O mesmo produto aparece em varias lojas da Shopee, cada uma com um codigo
# diferente. Pra nao mandar "a mesma garrafinha" duas vezes, comparamos
# tambem a FOTO e o NOME (palavras principais).

palavras_do_nome = dados.palavras_do_nome
nome_parecido = dados.nome_parecido


def chave_foto(url: str) -> str:
    """Identificador da foto (o fim do endereco, sem tamanho/extensao)."""
    fim = str(url or "").rstrip("/").split("/")[-1]
    fim = fim.split("?")[0].split("_tn")[0].split(".")[0]
    return f"img:{fim}" if len(fim) >= 8 else ""


def chave_nome(nome: str) -> str:
    palavras = palavras_do_nome(nome)
    return "nome:" + " ".join(sorted(palavras)) if palavras else ""


def nomes_recentes(usados: set) -> list:
    return [frozenset(k[5:].split()) for k in usados if k.startswith("nome:")]


def _proxima_lista(nomes: list) -> int:
    """Qual lista usar agora: a seguinte a da ultima oferta da Shopee enviada.
    Como sai 1 oferta por vez, sem isso a primeira lista ganharia sempre."""
    for registro in dados.ler_log():
        achou = re.match(r"Shopee \((.+?)\):", str(registro.get("titulo") or ""))
        if achou and registro.get("ok") and achou.group(1) in nomes:
            return (nomes.index(achou.group(1)) + 1) % len(nomes)
    return 0


def escolher_ofertas_shopee(quantidade: int, ja_usados: set, config: dict,
                            categorias: list | None = None,
                            tipos_extra: set | None = None) -> list:
    """Busca em categorias e paginas variadas e mistura as 3 listas
    (uma de cada vez, em rodizio) ate completar a quantidade. Com "categorias"
    (rodada tematica), busca em todas elas em vez do rodizio. "tipos_extra":
    tipos que ja sairam nesta rodada (para nao repetir no complemento)."""
    if quantidade <= 0:
        return []
    bloqueadas = config.get("palavras_bloqueadas") or []
    import curadoria

    # A Curadora escolhe 3 buscas em alta (vendas do Clube, datas, ML) + 2 da lista fixa.
    if not categorias:
        # 3 em alta da Curadora + 1 fixa + 2 "produtos legais" sorteados
        categorias = curadoria.categorias_da_rodada(config.get("categorias") or [""])[:3]
        categorias += random.sample(PRODUTOS_LEGAIS, PRODUTOS_LEGAIS_POR_RODADA)
    try:
        em_alta = set(curadoria.escolha_do_dia().get("termos") or [])
    except Exception:
        em_alta = set()
    print("Categorias desta rodada: " + ", ".join(c or "vitrine geral" for c in categorias))

    # 13/12: "menor preco" (4) saiu e entrou "relevancia" (1): a Keiti quer produtos legais,
    # inclusive caros e com menos comissao. Comissao (5) ficou por ultimo na mistura.
    buscas = {2: [], 1: [], 5: []}
    pares = [(termo, sort_type) for termo in categorias for sort_type in buscas]
    for termo, sort_type in pares:
        if _prazo_buscas and time.time() >= _prazo_buscas:
            print("  Aviso: tempo de busca da rodada esgotado, seguindo com o que achou.")
            break
        # A Shopee devolve "System Error" em boa parte das buscas, ao acaso:
        # insistir costuma dar certo. A vitrine geral quase sempre falha,
        # entao nela tenta menos para nao atrasar a rodada.
        tentativas = TENTATIVAS_BUSCA if termo else 2
        for tentativa in range(1, tentativas + 1):
            try:
                lista = _buscar_lista(sort_type, termo, random.choice(PAGINAS))
                if termo in em_alta:
                    for p in lista:
                        p["_em_alta"] = True
                buscas[sort_type].append(lista)
                break
            except RuntimeError as erro:
                sem_tempo = bool(_prazo_buscas) and time.time() >= _prazo_buscas
                if tentativa == tentativas or sem_tempo:
                    print(f"  Aviso: busca '{termo or 'geral'}' falhou ({erro}).")
                    break
                else:
                    time.sleep(1.5 * tentativa)

    # A Curadora da uma nota (0 a 100) para cada oferta que passou nos filtros:
    # so entra quem tira NOTA_MINIMA ou mais, e as melhores saem primeiro.
    # Se faltar oferta boa, a rodada sai menor em vez de sair fraca.
    # Ofertas boas garimpadas em outros grupos (espelho.py) entram junto, e saem
    # com o link da Keiti (link_afiliado_shopee gera sempre o dela).
    try:
        import espelho

        do_espelho = espelho.candidatas()
    except Exception as erro:
        print(f"  Espelho indisponivel ({erro}).")
        do_espelho = []
    candidatas = [p for p in _juntar(buscas[2] + buscas[1] + buscas[5] + [do_espelho])
                  if _passa_no_filtro(p, bloqueadas)]
    for p in candidatas:
        p["_nota"] = curadoria.nota_da_oferta(p, list(em_alta))
    boas = sorted((p for p in candidatas if p["_nota"] >= curadoria.NOTA_MINIMA),
                  key=lambda p: p["_nota"], reverse=True)
    if len(boas) < len(candidatas):
        print(f"  Curadora: {len(candidatas) - len(boas)} oferta(s) com nota baixa ficaram de fora.")
    filas = [("curadoria", boas)]

    escolhidos, usados = [], set(ja_usados)
    nomes_usados = nomes_recentes(usados)
    # Fora: tipos que ja chegaram ao limite do dia, os da fila e, a cada escolha, o tipo
    # escolhido (assim nao saem 2 iguais na mesma rodada).
    tipos_usados = dados.tipos_de_hoje() | dados.tipos_na_fila() | set(tipos_extra or ())
    pulados = 0
    while len(escolhidos) < quantidade and any(f for _, f in filas):
        for nome, fila in filas:
            while fila:
                p = fila.pop(0)
                item_id = str(p.get("itemId"))
                if item_id in usados:
                    continue
                foto = chave_foto(p.get("imageUrl"))
                palavras = palavras_do_nome(p.get("productName", ""))
                tipo = dados.tipo_do_produto(p.get("productName", ""))
                if ((foto and foto in usados) or nome_parecido(palavras, nomes_usados)
                        or tipo in tipos_usados):
                    usados.add(item_id)
                    pulados += 1
                    continue
                usados.add(item_id)
                if foto:
                    usados.add(foto)
                nomes_usados.append(palavras)
                tipos_usados.add(tipo)
                p["_lista"] = nome
                escolhidos.append(p)
                break
            if len(escolhidos) >= quantidade:
                break
    if pulados:
        print(f"  {pulados} produto(s) parecido(s) com outros ja enviados foram pulados.")
    return escolhidos


def link_afiliado_shopee(p: dict) -> str:
    """Link curto com subIds 'whatsapp' e a hora do envio (ex.: 'h20'), para
    o relatorio da Shopee mostrar qual horario vende mais; se falhar, usa o
    link normal."""
    origem = p.get("productLink")
    if not origem and p.get("shopId") and p.get("itemId"):
        origem = f"https://shopee.com.br/product/{p['shopId']}/{p['itemId']}"
    if origem:
        try:
            hora = f"h{dados.agora_brasil().hour:02d}"
            return gerar_link_curto(origem, ["whatsapp", hora])
        except (RuntimeError, requests.RequestException) as erro:
            print(f"  Aviso: link curto falhou ({erro}); usando o link normal.")
    return str(p.get("offerLink") or origem or "")


# ================================================================ mensagens

RODAPE = "_Preço e estoque podem mudar a qualquer momento._"


def _moeda(valor: float) -> str:
    return f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _vendas_texto(vendas: float) -> str:
    v = int(vendas)
    if v >= 1000:
        return f"+{v // 1000} mil vendidos"
    return f"+{v} vendidos"


def _encurtar(nome: str, limite: int = 90) -> str:
    nome = str(nome or "Oferta").strip()
    return nome if len(nome) <= limite else nome[:limite - 3].rstrip() + "..."


def nome_curto_local(nome: str, max_palavras: int = 9) -> str:
    """Plano B quando o Gemini nao encurta: fica com o 1o pedaco do nome
    (antes de ' - ', ' | ', ', ' ou '(') se ele tiver 3+ palavras, e corta
    em ate ~9 palavras, sem deixar preposicao solta no fim."""
    nome = " ".join(str(nome or "Oferta").split())
    primeiro = re.split(r"\s[-|–]\s|,\s|\s\(", nome)[0]
    if len(primeiro.split()) >= 3:
        nome = primeiro
    palavras = nome.split()[:max_palavras]
    while len(palavras) > 3 and palavras[-1].lower() in {
            "de", "da", "do", "das", "dos", "para", "pra", "com", "e", "em", "a", "o"}:
        palavras.pop()
    return " ".join(palavras)


class Estilo:
    """Ganchos (1a linha) e chamadas (antes do link) de um lote. Escolhe o
    gancho pelo produto quando da e nao repete gancho no mesmo lote."""

    def __init__(self, config: dict | None = None):
        config = config or {}
        self.ganchos = list(config.get("ganchos") or dados.GANCHOS_PADRAO)
        self.chamadas = list(config.get("chamadas") or dados.CHAMADAS_PADRAO)
        self.link_cupons = str(config.get("link_cupons_shopee",
                                          dados.CONFIG_PADRAO["link_cupons_shopee"]) or "")
        self.usados: set = set()

    def gancho(self, desconto: float = 0, vendas: float = 0, preco: float = 0) -> str:
        livres = [g for g in self.ganchos if g not in self.usados] or self.ganchos
        regras = [("BAIXOU", desconto >= 60), ("MAIS VENDIDO", vendas >= 10000),
                  ("BARATO", 0 < preco <= 30)]
        escolhido = ""
        for palavra, vale in regras:
            if vale:
                escolhido = next((g for g in livres if palavra in g.upper()), "")
                if escolhido:
                    break
        if not escolhido:
            # Sem regra: sorteia entre os que nao dependem de regra (se
            # acabaram no lote, repete um deles - nunca usa "BAIXOU DEMAIS"
            # num produto que nao tem desconto pra isso).
            def _comum(g):
                return not any(p in g.upper() for p, _ in regras)

            comuns = ([g for g in livres if _comum(g)]
                      or [g for g in self.ganchos if _comum(g)] or livres)
            escolhido = random.choice(comuns)
        self.usados.add(escolhido)
        return escolhido

    def chamada(self) -> str:
        return random.choice(self.chamadas)


def _topo(estilo: Estilo, nome: str, **sinais) -> list:
    return [f"*{estilo.gancho(**sinais)}*", "", f"*{_encurtar(nome_curto_local(nome, 12))}*"]


def _na_loja(loja: str) -> str:
    return f"no {loja}" if loja == "Mercado Livre" else f"na {loja}"


def _prova_social(nota: float, vendas: float) -> str:
    extras = []
    if nota:
        extras.append(f"⭐ {nota:.1f}".replace(".", ","))
    if vendas:
        extras.append(f"🛒 {_vendas_texto(vendas)}")
    return " · ".join(extras)


def _final(estilo: Estilo, link: str, cupons_shopee: bool = False) -> list:
    linhas = ["", estilo.chamada(), f"{link}"]
    if cupons_shopee and estilo.link_cupons:
        linhas += ["", "🎟️ Resgate seus cupons aqui:", estilo.link_cupons]
    return linhas + ["", RODAPE]


def mensagem_shopee(p: dict, link: str, estilo: Estilo | None = None,
                    nome: str = "") -> str:
    estilo = estilo or Estilo()
    preco = numero(p.get("priceMin"))
    desconto = numero(p.get("priceDiscountRate"))
    vendas = numero(p.get("sales"))

    linhas = _topo(estilo, nome or p.get("productName"),
                   desconto=desconto, vendas=vendas, preco=preco)
    # A Shopee informa o MAIOR desconto entre as variacoes e o MENOR preco,
    # que podem ser de variacoes diferentes - por isso nao calculamos "De R$".
    if preco > 0 and desconto >= 5:
        linhas.append(f"A partir de *{_moeda(preco)}* · até {desconto:g}% OFF")
    elif preco > 0:
        linhas.append(f"A partir de *{_moeda(preco)}*")
    social = _prova_social(numero(p.get("ratingStar")), vendas)
    if social:
        linhas.append(social)
    linhas.append("🏬 Shopee")
    return "\n".join(linhas + _final(estilo, link, cupons_shopee=True))


def _valor_do_texto(texto: str) -> float:
    """'R$ 1.234,56' -> 1234.56 (0 se nao der pra ler)."""
    limpo = re.sub(r"[^0-9,.]", "", str(texto or ""))
    if "," in limpo:
        limpo = limpo.replace(".", "").replace(",", ".")
    try:
        return float(limpo)
    except ValueError:
        return 0.0


def _vendas_da_observacao(texto: str) -> float:
    """'... 🛒 +750 mil vendidos' -> 750000 (usado para escolher o gancho)."""
    achado = re.search(r"\+(\d+)\s*(mil)?\s*vendidos", str(texto or ""))
    if not achado:
        return 0
    return int(achado.group(1)) * (1000 if achado.group(2) else 1)


def mensagem_fila(item: dict, estilo: Estilo | None = None, nome: str = "") -> str:
    estilo = estilo or Estilo()
    preco = str(item.get("preco") or "").strip()
    valor = _valor_do_texto(preco)
    antigo = _valor_do_texto(item.get("preco_antigo"))
    desconto = round((1 - valor / antigo) * 100) if valor > 0 and antigo > valor else 0
    observacao = str(item.get("observacao") or "").replace(" | ", " · ")

    linhas = _topo(estilo, nome or item.get("nome"), desconto=desconto,
                   vendas=_vendas_da_observacao(observacao), preco=valor)
    if desconto:
        linhas.append(f"~{_moeda(antigo)}~ por *{_moeda(valor)}* ({desconto}% OFF)")
    elif preco:
        if not preco.upper().startswith("R$"):
            preco = "R$ " + preco
        linhas.append(f"Por *{preco}*")
    if observacao:
        linhas.append(observacao)
    cupom = str(item.get("cupom") or "").strip()
    if cupom:
        linhas.append(f"🎟️ Use o cupom: *{cupom}*")
    linhas.append(f"🏬 {item.get('loja') or 'Oferta'}")
    return "\n".join(linhas + _final(estilo, item.get("link"),
                                     cupons_shopee=item.get("loja") == "Shopee"))


def mensagem_cupom(cupom: dict, estilo: Estilo | None = None) -> str:
    loja = str(cupom.get("loja") or "").strip()
    linhas = ["🎟️ *CUPOM LIBERADO!*", ""]
    descricao = str(cupom.get("descricao") or "").strip()
    if descricao:
        linhas.append(f"*{descricao}* {_na_loja(loja)}" if loja else f"*{descricao}*")
    elif loja:
        linhas.append(f"*{loja}*")
    if cupom.get("detalhes"):
        linhas.append(str(cupom["detalhes"]))
    if cupom.get("codigo"):
        linhas.append(f"Código: *{cupom['codigo']}*")
    validade = cupom.get("validade")
    if validade:
        try:
            _ano, mes, dia = validade.split("-")
            linhas.append(f"⏰ Só até {dia}/{mes}")
        except ValueError:
            pass
    if cupom.get("como_ativar"):
        # Cupom sem codigo (ex.: Mercado Livre, que se ativa no app).
        linhas += ["", str(cupom["como_ativar"])]
    elif cupom.get("link"):
        linhas += ["", "Ativar cupom 👇"]
    if cupom.get("link"):
        linhas.append(str(cupom["link"]))
    linhas += ["", "_Cupons podem esgotar antes do prazo._"]
    return "\n".join(linhas)


def mensagem_link_cupons(estilo: Estilo) -> str:
    return "\n".join([
        "🎟️ *Cupons da Shopee*", "",
        "Resgate seus cupons aqui 👇", estilo.link_cupons, "",
        "_Cupons podem esgotar antes do prazo._",
    ])


# ================================================================ montar o lote

def _misturar(fila: list, shopee: list) -> list:
    """Espalha as duas listas por igual, sem mudar a ordem dentro de cada uma."""
    com_posicao = [((i + 0.5) / len(fila), m) for i, m in enumerate(fila)]
    com_posicao += [((i + 0.5) / len(shopee), m) for i, m in enumerate(shopee)]
    return [m for _, m in sorted(com_posicao, key=lambda par: par[0])]


def montar_lote(config: dict, gerar_links: bool = True, quantidade: int = 0,
                com_cupom: bool = True, primeira_do_dia: bool = False,
                tema: bool = False, registrar_avisos: bool = False) -> list:
    """Devolve a lista de mensagens do proximo lote, cada uma como
    {tipo, titulo, texto, imagem, link, ref}. Nao envia nada. Com "quantidade"
    (rodada), usa a fila toda que couber e completa com a Shopee; sem ela
    (botao "Enviar agora"), segue os ajustes por_lote e fila_por_lote."""
    global _prazo_buscas
    _prazo_buscas = time.time() + LIMITE_BUSCAS_S
    lote = []
    hoje = dados.agora_brasil().strftime("%Y-%m-%d")
    estilo = Estilo(config)

    # 1) Cupons esgotam rapido: abrem a primeira rodada do dia, antes das ofertas.
    if quantidade and primeira_do_dia and estilo.link_cupons:
        lote.append({
            "tipo": "link_cupons", "titulo": "Link de cupons da Shopee",
            "texto": mensagem_link_cupons(estilo), "imagem": "",
            "link": estilo.link_cupons, "ref": "",
        })
    if com_cupom:
        cupons = [c for c in dados.listar_cupons()
                  if dados.cupom_valido(c, hoje) and c.get("ultimo_envio") != hoje]
        cupons.sort(key=lambda c: not c.get("prioridade"))  # "Usar na rodada" sai primeiro
        if not quantidade:
            # Botao "Enviar agora" e previa: segue o ajuste da pagina.
            cupons = cupons[:max(0, int(config.get("cupons_por_lote") or 0))]
        elif not primeira_do_dia:
            # Depois da primeira rodada, so "Usar na rodada" e os cupons da
            # tarefa que chegaram atrasados: esses nao podem esperar ate amanha.
            cupons = [c for c in cupons if c.get("prioridade") or c.get("uma_vez")]
        for c in cupons:
            lote.append({
                "tipo": "cupom",
                "titulo": f"Cupom {c.get('loja')}: {c.get('codigo') or c.get('descricao')}",
                "texto": mensagem_cupom(c, estilo), "imagem": "", "link": c.get("link", ""),
                "ref": c.get("id"), "codigo": c.get("codigo", ""),
            })

    por_lote = quantidade or max(0, int(config.get("por_lote") or 0))

    # 2) Fila de outras lojas: sem as vencidas e com as prioritarias na frente.
    # Na rodada tematica (so beleza), a fila espera a rodada seguinte.
    na_fila = [] if tema else dados.fila_para_envio()
    # Tipo que ja chegou ao limite do dia fica de fora (e vence, se tiver prazo).
    tipos_hoje = dados.tipos_de_hoje()
    na_fila = [i for i in na_fila
               if dados.tipo_do_produto(str(i.get("nome") or "")) not in tipos_hoje]
    if quantidade:
        # Dois do mesmo tipo tambem nao saem juntos na mesma rodada.
        da_fila, tipos_rodada = [], set()
        for item in na_fila:
            tipo = dados.tipo_do_produto(str(item.get("nome") or ""))
            if tipo and tipo in tipos_rodada:
                continue
            tipos_rodada.add(tipo)
            da_fila.append(item)
        da_fila = da_fila[:quantidade]
        # Cota do Mercado Livre: se a fila trouxe pouco ML, a reserva completa ate COTA_ML
        # (antes a reserva so saia quando a Shopee nao completava a rodada, e quase nunca saia).
        if not tema:
            ml = sum(1 for i in da_fila if i.get("loja") == "Mercado Livre")
            ids = {i.get("id") for i in da_fila}
            for item in dados.reserva_para_envio():
                if ml >= COTA_ML or len(da_fila) >= quantidade:
                    break
                tipo = dados.tipo_do_produto(str(item.get("nome") or ""))
                if (item.get("loja") != "Mercado Livre" or item.get("id") in ids
                        or (tipo and (tipo in tipos_rodada or tipo in tipos_hoje))):
                    continue
                tipos_rodada.add(tipo)
                ids.add(item.get("id"))
                da_fila.append(item)
                ml += 1
    else:
        da_fila = na_fila[: min(por_lote, int(config.get("fila_por_lote") or 0))]

    # 3) Completa com Shopee.
    faltam = por_lote - len(da_fila)
    da_shopee = []
    if faltam > 0:
        historico = dados.ler_historico()
        usados = dados.ids_recentes(historico)
        beleza = list(config.get("tema_categorias") or dados.CATEGORIAS_BELEZA_PADRAO)
        da_shopee = escolher_ofertas_shopee(
            faltam, usados, config, categorias=beleza if tema else None)
        # Rodada curta (faltou promocao nas categorias da vez): completa com
        # produtos de beleza, com as mesmas regras de desconto e preco.
        faltam -= len(da_shopee)
        # Ainda curta: entra a reserva do Mercado Livre (tarefa do notebook),
        # respeitando o limite de tipos do dia e sem 2 do mesmo tipo na rodada.
        if quantidade and not tema and faltam > 0:
            tipos = {dados.tipo_do_produto(str(i.get("nome") or "")) for i in da_fila}
            tipos |= {dados.tipo_do_produto(str(p.get("productName") or "")) for p in da_shopee}
            tipos |= dados.tipos_de_hoje()
            tipos.discard("")
            da_reserva = []
            ja_na_rodada = {i.get("id") for i in da_fila}
            for item in dados.reserva_para_envio():
                if len(da_reserva) >= faltam:
                    break
                tipo = dados.tipo_do_produto(str(item.get("nome") or ""))
                if item.get("id") in ja_na_rodada or (tipo and tipo in tipos):
                    continue
                tipos.add(tipo)
                da_reserva.append(item)
            if da_reserva:
                print(f"Rodada curta: completando {len(da_reserva)} com a reserva do Mercado Livre.")
                if registrar_avisos:
                    dados.registrar("aviso", f"Rodada completada com {len(da_reserva)} "
                                    "oferta(s) da reserva do Mercado Livre", ok=False,
                                    origem="automatico")
                da_fila += da_reserva
                faltam -= len(da_reserva)
            elif registrar_avisos:
                dados.registrar("aviso", "Rodada curta e sem reserva do Mercado Livre "
                                "(notebook desligado ou reserva acabou)", ok=False,
                                origem="automatico")
        if quantidade and not tema and faltam > 0 and beleza:
            print(f"Rodada curta: completando {faltam} com produtos de beleza.")
            ja = set(usados)
            for p in da_shopee:
                ja.update(k for k in (str(p.get("itemId")), chave_foto(p.get("imageUrl")),
                                      chave_nome(p.get("productName", ""))) if k)
            tipos = {dados.tipo_do_produto(str(i.get("nome") or "")) for i in da_fila}
            tipos |= {dados.tipo_do_produto(str(p.get("productName") or "")) for p in da_shopee}
            tipos.discard("")
            da_shopee += escolher_ofertas_shopee(
                faltam, ja, config, tipos_extra=tipos,
                categorias=random.sample(beleza, min(BELEZA_POR_COMPLEMENTO, len(beleza))))

    # Nome curto pelo Gemini: uma chamada so para o lote todo (se falhar,
    # ficam os nomes originais). O titulo do historico usa o nome original,
    # que e' o que o robo compara para nao repetir produto.
    nomes = [str(i.get("nome") or "") for i in da_fila]
    nomes += [str(p.get("productName") or "") for p in da_shopee]
    curtos = nomes
    if nomes and config.get("nome_curto_ia", True):
        from campanhas_ia import encurtar_nomes

        curtos = encurtar_nomes(nomes)

    msgs_fila, msgs_shopee = [], []
    for item, curto in zip(da_fila, curtos):
        msgs_fila.append({
            "tipo": "fila", "titulo": f"{item.get('loja')}: {item.get('nome')}",
            "texto": mensagem_fila(item, estilo, curto), "imagem": item.get("imagem", ""),
            "link": item.get("link", ""), "ref": item.get("id"),
            "nome": str(item.get("nome") or ""),
        })
    for p, curto in zip(da_shopee, curtos[len(da_fila):]):
        link = link_afiliado_shopee(p) if gerar_links else str(p.get("offerLink") or "")
        msgs_shopee.append({
            "tipo": "shopee", "lista": p["_lista"],
            "titulo": f"Shopee ({p['_lista']}): {p.get('productName')}",
            "texto": mensagem_shopee(p, link, estilo, curto),
            "imagem": str(p.get("imageUrl") or ""),
            "link": link, "ref": str(p.get("itemId")),
            "nome": str(p.get("productName") or ""),
        })
    return lote + (_misturar(msgs_fila, msgs_shopee) if quantidade else msgs_fila + msgs_shopee)


# ================================================================ WhatsApp

def _evolution(metodo: str, caminho: str, corpo: dict | None = None, timeout: int = 60):
    base = _env("WHATSAPP_API_URL").rstrip("/")
    chave = _env("WHATSAPP_API_KEY")
    if not base or not chave:
        raise RuntimeError("WhatsApp nao configurado (WHATSAPP_API_URL / WHATSAPP_API_KEY).")
    resp = requests.request(
        metodo, f"{base}{caminho}", headers={"apikey": chave}, json=corpo, timeout=timeout
    )
    if resp.status_code >= 300:
        raise RuntimeError(f"Evolution API erro HTTP {resp.status_code}: {resp.text[:300]}")
    return resp.json() if resp.text else {}


# ================================================================ chip

CHAVE_CHIP_CAIDO = "alerta:chip_caido"


def situacao_chip(timeout: int = 20) -> dict:
    """Estado do chip na Evolution: {"estado": "open"/"close"/"connecting"/erro,
    "numero": "5519..."}. "open" = conectado."""
    instancia = _env("WHATSAPP_INSTANCIA")
    lista = _evolution("GET", f"/instance/fetchInstances?instanceName={instancia}", timeout=timeout)
    info = (lista[0] if isinstance(lista, list) and lista else lista) or {}
    info = info.get("instance", info) if isinstance(info, dict) else {}
    numero = re.sub(r"\D", "", str(info.get("ownerJid") or info.get("owner") or "").split("@")[0])
    estado = info.get("connectionStatus") or info.get("status") or info.get("state") or ""
    if not estado:
        bruto = _evolution("GET", f"/instance/connectionState/{instancia}", timeout=timeout)
        estado = ((bruto or {}).get("instance") or {}).get("state") or ""
    return {"estado": str(estado), "numero": numero}


def pedir_codigo_conexao(numero: str) -> dict:
    """Pede para a Evolution um codigo de pareamento (8 letras/numeros, para
    digitar no celular em Aparelhos conectados) e o QR code.
    Devolve {"codigo": "ABCD-1234" ou "", "qr": "data:image..." ou "", "estado": ...}."""
    numero = re.sub(r"\D", "", numero or "")
    caminho = f"/instance/connect/{_env('WHATSAPP_INSTANCIA')}"
    if numero:
        caminho += f"?number={numero}"
    resp = _evolution("GET", caminho, timeout=40) or {}
    codigo = str(resp.get("pairingCode") or "").strip()
    if len(codigo) == 8 and "-" not in codigo:
        codigo = f"{codigo[:4]}-{codigo[4:]}"
    estado = ((resp.get("instance") or {}).get("state") or "") if isinstance(resp.get("instance"), dict) else ""
    return {"codigo": codigo, "qr": resp.get("base64") or "", "estado": estado}


def vigiar_chip() -> None:
    """Roda a cada 10 min no Railway: se o chip cair, avisa no celular na hora
    (no maximo 1 aviso a cada 3 horas); quando voltar, avisa que voltou."""
    import alerta_celular

    if ROBO_PARADO or conexao_configurada():
        return
    try:
        estado = situacao_chip()["estado"]
    except (RuntimeError, requests.RequestException) as erro:
        estado = f"erro: {erro}"
    try:
        if estado == "open":
            if dados._cmd(["DEL", CHAVE_CHIP_CAIDO]):
                alerta_celular.liberar("chip_caido")
                alerta_celular.avisar("Chip do WhatsApp conectado de novo",
                                      "O robô voltou a poder mandar ofertas no grupo.",
                                      urgente=False)
            return
        if estado.startswith("erro:"):
            print(f"Chip: nao consegui conferir ({estado[:200]})")
            return
        dados._cmd(["SET", CHAVE_CHIP_CAIDO, "1"])
    except RuntimeError:
        return
    print(f"Chip DESCONECTADO (estado: {estado}). Avisando no celular.")
    alerta_celular.avisar(
        "Chip do WhatsApp desconectado",
        "O robô não consegue mandar ofertas no grupo. Toque aqui, abra a página "
        "do WhatsApp e use RECONECTAR CHIP.",
        chave="chip_caido", horas=3, link=alerta_celular.LINK_PAGINA_WHATSAPP)


def _enviar_texto(grupo_id: str, texto: str) -> None:
    # linkPreview: o WhatsApp mostra a foto/titulo do link (usado na Amazon,
    # que vai sem foto anexada).
    _evolution("POST", f"/message/sendText/{_env('WHATSAPP_INSTANCIA')}",
               {"number": grupo_id, "text": texto, "linkPreview": True})


def _foto_com_marca(url: str) -> str:
    """Baixa a foto e devolve em base64 com a marca d'agua @clube.doquero.
    Se algo falhar (ou a marca estiver desligada), devolve o link original,
    pra nunca deixar de mandar a oferta por causa da marca."""
    try:
        import marca_dagua
        if not marca_dagua.ligada():
            return url
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        return marca_dagua.jpeg_base64(resp.content)
    except Exception as erro:  # noqa: BLE001 - a marca e' opcional
        print(f"  Aviso: nao consegui colocar a marca d'agua ({erro}); mandando a foto original.")
        return url


def enviar_mensagem(grupo_id: str, msg: dict) -> None:
    instancia = _env("WHATSAPP_INSTANCIA")
    enviado = False
    if msg.get("imagem"):
        try:
            _evolution("POST", f"/message/sendMedia/{instancia}", {
                "number": grupo_id,
                "mediatype": "image",
                "mimetype": "image/jpeg",
                "media": _foto_com_marca(msg["imagem"]),
                "fileName": "oferta.jpg",
                "caption": msg["texto"],
            })
            enviado = True
        except RuntimeError as erro:
            # Se a foto falhar, manda pelo menos o texto com o link.
            print(f"  Aviso: envio com foto falhou ({erro}); mandando so o texto.")
    if not enviado:
        _enviar_texto(grupo_id, msg["texto"])
    # Cupom: manda o codigo sozinho tambem, pra copiar com um toque.
    if msg.get("tipo") == "cupom" and msg.get("codigo"):
        time.sleep(3)
        _enviar_texto(grupo_id, str(msg["codigo"]))


def listar_grupos() -> list:
    instancia = _env("WHATSAPP_INSTANCIA")
    grupos = _evolution("GET", f"/group/fetchAllGroups/{instancia}?getParticipants=false")
    return [{"nome": g.get("subject"), "id": g.get("id")} for g in (grupos or [])
            if isinstance(g, dict) and str(g.get("id", "")).endswith("@g.us")]


def enviar_teste(texto: str = "") -> None:
    """Manda uma mensagem simples no grupo escolhido, so pra conferir."""
    grupo = grupo_destino()
    if not grupo:
        raise RuntimeError("Nenhum grupo escolhido ainda.")
    _enviar_texto(grupo, texto or "✅ Teste do robô do Radar Afiliados: conexão funcionando!")


def _depois_de_enviar(msg: dict) -> None:
    """Tira da fila / marca cupom / guarda no historico da Shopee."""
    if msg["tipo"] == "fila":
        dados.remover_da_fila(msg["ref"])
    elif msg["tipo"] == "cupom":
        dados.marcar_cupom_enviado(msg["ref"])
    if msg["tipo"] in ("shopee", "fila"):
        # Guarda o codigo, a foto e o nome, pra nao repetir o mesmo
        # produto nem quando ele vier de outra loja.
        historico = dados.ler_historico()
        agora = time.time()
        chaves = [chave_foto(msg.get("imagem")), chave_nome(msg.get("nome", ""))]
        if msg["tipo"] == "shopee":
            chaves.append(str(msg["ref"]))
        for chave in chaves:
            if chave:
                historico[chave] = agora
        dados.salvar_historico(historico)


def enviar_lote(origem: str = "automatico", quantidade: int = 0,
                primeira_do_dia: bool = False, tema: bool = False) -> int:
    """Monta e envia um lote. Devolve quantas mensagens foram enviadas."""
    if ROBO_PARADO:
        print("Robo PARADO (ROBO_PARADO = True em robo_whatsapp.py). Nada enviado.")
        return 0
    faltando = whatsapp_configurado()
    if faltando:
        raise RuntimeError("WhatsApp ainda nao configurado (falta: " + ", ".join(faltando) + ").")
    if not dados.pegar_trava():
        raise RuntimeError("Ja tem um lote sendo enviado agora. Tente de novo em alguns minutos.")

    try:
        config = dados.ler_config()
        # Oferta vencida nao vai para o grupo: quem abre o link tem que achar
        # o preco da mensagem.
        for vencida in dados.limpar_fila_vencida():
            print(f"Oferta vencida, nao enviada: {vencida.get('nome')}")
            dados.registrar("aviso", f"Oferta vencida, não enviada: {vencida.get('nome')}",
                            vencida.get("link", ""), ok=False, origem=origem)
        lote = montar_lote(config, quantidade=quantidade, primeira_do_dia=primeira_do_dia,
                           tema=tema, registrar_avisos=bool(quantidade))
        if not lote:
            print("Nada para enviar agora (sem ofertas novas, fila e cupons vazios).")
            dados.registrar("aviso", "Lote vazio: nenhuma oferta nova encontrada",
                            ok=False, origem=origem)
            return 0

        ofertas = sum(1 for m in lote if m["tipo"] not in ("cupom", "link_cupons"))
        if quantidade and ofertas < quantidade:
            aviso = f"Rodada menor: {ofertas} de {quantidade} ofertas (faltou oferta nova que passe nas regras)"
            print(aviso)
            dados.registrar("aviso", aviso, ok=False, origem=origem)

        if quantidade:
            pausa_min, pausa_max = PAUSA_RODADA
        else:
            pausa_min = int(_env("WHATSAPP_PAUSA_MIN", "40") or 40)
            pausa_max = max(pausa_min, int(_env("WHATSAPP_PAUSA_MAX", "90") or 90))
        grupo = grupo_destino()
        enviados = 0
        for n, msg in enumerate(lote, start=1):
            print(f"\n--- {n}/{len(lote)} {msg['titulo']} ---\n{msg['texto']}")
            if n > 1:
                pausa = random.randint(pausa_min, pausa_max)
                print(f"  (esperando {pausa}s antes de enviar)")
                time.sleep(pausa)
            try:
                enviar_mensagem(grupo, msg)
            except (RuntimeError, requests.RequestException) as erro:
                print(f"  ERRO ao enviar: {erro}")
                dados.registrar(msg["tipo"], msg["titulo"], msg["link"], ok=False,
                                erro=str(erro), origem=origem)
                continue
            enviados += 1
            print("  Enviada!")
            dados.registrar(msg["tipo"], msg["titulo"], msg["link"], origem=origem)
            try:
                _depois_de_enviar(msg)
            except RuntimeError as erro:
                print(f"  Aviso: enviada, mas nao atualizei fila/historico ({erro}).")
        print(f"\nConcluido: {enviados} de {len(lote)} mensagens enviadas.")
        return enviados
    finally:
        dados.soltar_trava()


# ================================================================ principal

def _primeira_do_dia(agora) -> bool:
    """Ainda nao saiu rodada hoje? Olha a ultima rodada em vez do horario, para
    os cupons sairem mesmo se a primeira rodada for perdida."""
    return not dados.ler_ultimo_lote().startswith(f"{agora:%Y-%m-%d} ")


def rodar_agendado() -> None:
    """Chamado a cada 10 minutos pelo Railway: se for hora de uma rodada,
    manda ela inteira, uma vez so."""
    if ROBO_PARADO:
        print("Robo PARADO (ROBO_PARADO = True em robo_whatsapp.py). Nada enviado.")
        return
    config = dados.ler_config()
    agora = dados.agora_brasil()
    if not config.get("ativo"):
        print("Robo pausado na pagina /whatsapp. Nada enviado.")
        return
    rodada = dados.rodada_atual(config, agora)
    if not rodada:
        print(f"Agora sao {agora:%H:%M} (Brasilia): fora das rodadas {config.get('rodadas')}. Nada a fazer.")
        return
    if dados.ler_ultimo_lote() == rodada["marca"]:
        print(f"A rodada das {rodada['hora']} ja foi enviada.")
        return
    faltando = whatsapp_configurado()
    if faltando:
        print("WhatsApp ainda nao configurado (falta: " + ", ".join(faltando) + "). Nada enviado.")
        _aviso_actions("warning", "WhatsApp nao configurado", "Falta: " + ", ".join(faltando))
        return
    primeira = _primeira_do_dia(agora)
    tema = bool(config.get("tema_hora")) and config.get("tema_hora") == rodada["hora"]
    if tema:
        print(f"Rodada das {rodada['hora']}: so beleza, cabelo e pele.")
    dados.marcar_ultimo_lote(rodada["marca"])
    enviados = enviar_lote("automatico", int(config.get("ofertas_por_rodada") or 0),
                           primeira_do_dia=primeira, tema=tema)
    if enviados == 0:
        _aviso_actions("warning", "Lote vazio", "Nenhuma mensagem foi enviada neste horario.")


def rodar_teste() -> None:
    config = dados.ler_config()
    print(f"Robo {'LIGADO' if config.get('ativo') else 'PAUSADO'} | rodadas {config.get('rodadas')}")
    lote = montar_lote(config, quantidade=int(config.get("ofertas_por_rodada") or 0),
                       primeira_do_dia=_primeira_do_dia(dados.agora_brasil()))
    if not lote:
        print("Lote vazio.")
        _aviso_actions("warning", "Lote vazio", "Nenhuma oferta, item da fila ou cupom disponivel.")
    for n, msg in enumerate(lote, start=1):
        print(f"\n--- {n}/{len(lote)} {msg['titulo']} ---\n{msg['texto']}")
        foto = f"\n[foto] {msg['imagem']}" if msg.get("imagem") else ""
        _aviso_actions("notice", f"{n} - {msg['tipo']}", msg["texto"] + foto)
    print("\nModo teste: nada foi enviado.")


class TempoEsgotado(BaseException):  # BaseException: nenhum "except Exception" engole
    pass


def _ligar_limite_execucao() -> None:
    """Encerra a execucao agendada se ela passar de LIMITE_EXECUCAO_S, para o
    Railway nao pular as proximas (a trava do lote e' solta no finally)."""
    import signal

    if not hasattr(signal, "SIGALRM"):  # Windows (teste no notebook)
        return

    def _estourou(_sinal, _quadro):
        raise TempoEsgotado(
            f"Execucao passou de {LIMITE_EXECUCAO_S // 60} min e foi encerrada "
            "(Shopee ou WhatsApp lentos); a proxima rodada sai normalmente.")

    signal.signal(signal.SIGALRM, _estourou)
    signal.alarm(LIMITE_EXECUCAO_S)


if __name__ == "__main__":
    args = sys.argv[1:]
    try:
        if "--listar-grupos" in args:
            grupos = listar_grupos()
            print("Grupos deste numero (ou escolha o grupo na pagina /whatsapp):")
            for g in grupos:
                print(f"  {g['nome']}  ->  {g['id']}")
                _aviso_actions("notice", g["nome"] or "grupo", g["id"] or "")
            if not grupos:
                print("Nenhum grupo encontrado. O chip ja esta em algum grupo?")
        elif "--teste" in args:
            rodar_teste()
        elif "--agora" in args:
            enviar_lote("manual (Actions)")
        else:
            _ligar_limite_execucao()
            try:
                vigiar_chip()
            except Exception as erro:  # noqa: BLE001 - nunca derruba o robo
                print(f"Vigia do chip: {type(erro).__name__}: {erro}")
            # O Render gratuito dorme depois de 15 min sem visita, e o aviso da Meta (comentario
            # QUERO) acordando o site demora ~1 min. Esta visita a cada 10 min o mantem acordado
            # para a resposta sair na hora (pedido da Keiti em 14/12).
            try:
                requests.get("https://radar-afiliados-web.onrender.com/healthz", timeout=60)
            except requests.RequestException as erro:
                print(f"Site: nao respondeu ao /healthz ({type(erro).__name__}).")
            try:
                from web import instagram_token

                print(f"Chave do Instagram: {instagram_token.renovar_se_preciso()}")
            except Exception as erro:  # noqa: BLE001 - nunca derruba o robo
                print(f"Chave do Instagram: {type(erro).__name__}")
            try:
                import robo_instagram

                robo_instagram.rodar()
            except Exception as erro:  # noqa: BLE001 - o WhatsApp sai mesmo se o Instagram falhar
                print(f"Instagram: {type(erro).__name__}")
            rodar_agendado()
            try:
                import especialista_ig

                print(f"Especialista do Instagram: {especialista_ig.rodar()}")
            except Exception as erro:  # noqa: BLE001 - nunca derruba o robo
                print(f"Especialista do Instagram: {type(erro).__name__}")
            try:
                import espelho

                espelho.coletar()  # le os outros grupos para a proxima rodada
            except Exception as erro:  # noqa: BLE001 - o espelho nunca derruba o robo
                print(f"Espelho: {type(erro).__name__}: {erro}")
    except TempoEsgotado as erro:
        print(f"ERRO: {erro}")
        try:
            dados.registrar("aviso", str(erro), ok=False, origem="automatico")
        except RuntimeError:
            pass
        sys.exit(1)
    except (RuntimeError, requests.RequestException) as erro:
        print(f"ERRO: {erro}")
        _aviso_actions("error", "Robo WhatsApp", str(erro)[:500])
        sys.exit(1)
