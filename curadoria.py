"""
curadoria.py
------------
A "Curadora" da equipe: escolhe o que buscar na Shopee a cada dia e da uma nota
para cada oferta, para o grupo receber so coisa boa.

De onde ela tira as ideias (uma vez por dia, na primeira rodada):
    1. Calendario: datas que vendem (Natal, volta as aulas, Dia das Maes...).
    2. Vendas reais do Clube: o relatorio de comissoes da Shopee (ultimos 30 dias).
    3. Mais buscados do Mercado Livre (quando a chave do ML funciona; fica guardado
       por 3 dias no Upstash para o Railway usar).

Tudo fica no Upstash:
    curadoria:dia          {"data", "termos", "fontes", "desligada"}
    curadoria:tendencias_ml {"quando": timestamp, "termos": [...]}

A escolha do dia vai para o Diario do Escritorio, com Desfazer (volta para as
categorias fixas da pagina /whatsapp so naquele dia).
"""

from __future__ import annotations

import math
import time
from datetime import date, timedelta

import whatsapp_dados as dados
from shopee import numero

CHAVE_DIA = "curadoria:dia"
CHAVE_ML = "curadoria:tendencias_ml"
VALIDADE_ML_S = 3 * 86400
NOTA_MINIMA = 45  # de 0 a 100; abaixo disso a oferta nao vai pro grupo
TERMOS_CURADOS_POR_RODADA = 3  # + 2 da lista fixa da pagina /whatsapp, para variar

# Termos do Mercado Livre que nao fazem sentido num grupo de achadinhos ate R$ 100.
_ML_FORA = ("playstation", "iphone", "notebook", "geladeira", "televis", "smart tv", "moto ",
            "carro", "pneu", "celular", "console", "consola", "ar condicionado", "triciclo",
            "bicicleta", "maquina de lavar", "fogao", "cadeira gamer", "ofertas", "starlink",
            "compressor", "bebedouro", "smartwatch")


# ------------------------------------------------------------------ calendario

def _segundo_domingo(ano: int, mes: int) -> date:
    d = date(ano, mes, 1)
    d += timedelta(days=(6 - d.weekday()) % 7)  # primeiro domingo
    return d + timedelta(days=7)


def _pascoa(ano: int) -> date:
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = ((h + l - 7 * m + 114) % 31) + 1
    return date(ano, mes, dia)


def termos_do_calendario(hoje: date) -> list:
    """Datas que vendem, comecando umas 3 semanas antes."""
    ano = hoje.year
    janelas = [
        (date(ano, 12, 1), date(ano, 12, 24), "Natal",
         ["decoracao de natal", "enfeite arvore de natal", "pisca pisca", "presente amigo secreto",
          "toalha de mesa natal", "kit presente"]),
        (date(ano, 12, 26), date(ano, 12, 31), "Ano Novo e verão",
         ["decoracao ano novo", "taca", "bolsa de praia", "protetor solar", "garrafa termica"]),
        (date(ano, 1, 1), date(ano, 2, 10), "Volta às aulas e verão",
         ["material escolar", "mochila", "estojo", "garrafa termica", "ventilador portatil", "bolsa de praia"]),
        (_pascoa(ano) - timedelta(days=50), _pascoa(ano) - timedelta(days=45), "Carnaval",
         ["glitter", "acessorios carnaval", "leque"]),
        (_pascoa(ano) - timedelta(days=21), _pascoa(ano), "Páscoa",
         ["forma ovo de pascoa", "embalagem pascoa", "decoracao pascoa"]),
        (_segundo_domingo(ano, 5) - timedelta(days=21), _segundo_domingo(ano, 5), "Dia das Mães",
         ["presente dia das maes", "kit skincare", "perfume feminino", "bolsa feminina"]),
        (date(ano, 5, 22), date(ano, 6, 12), "Dia dos Namorados",
         ["presente namorados", "caneca personalizada", "perfume"]),
        (date(ano, 6, 1), date(ano, 6, 30), "Festa Junina",
         ["decoracao festa junina", "bandeirinha"]),
        (date(ano, 6, 1), date(ano, 8, 15), "Inverno",
         ["manta", "meia termica", "pantufa"]),
        (_segundo_domingo(ano, 8) - timedelta(days=21), _segundo_domingo(ano, 8), "Dia dos Pais",
         ["presente dia dos pais", "carteira masculina", "kit barba"]),
        (date(ano, 9, 20), date(ano, 10, 12), "Dia das Crianças",
         ["brinquedo", "jogo educativo", "pelucia"]),
        (date(ano, 10, 15), date(ano, 10, 31), "Halloween",
         ["decoracao halloween"]),
    ]
    termos, motivos = [], []
    for inicio, fim, nome, lista in janelas:
        if inicio <= hoje <= fim:
            termos += lista
            motivos.append(nome)
    return [(t, "calendário: " + ", ".join(motivos)) for t in termos]


# ------------------------------------------------------------------ vendas do Clube

def termos_das_vendas() -> list:
    """O que vendeu de verdade pelo link do Clube nos ultimos 30 dias."""
    import shopee

    fim = int(time.time())
    inicio = fim - 30 * 86400
    consulta = ("{ conversionReport(purchaseTimeStart:%d, purchaseTimeEnd:%d, limit:100)"
                "{ nodes { orders { items { itemName } } } } }" % (inicio, fim))
    try:
        nodes = shopee._chamar_graphql(consulta)["conversionReport"]["nodes"] or []
    except Exception as erro:
        print(f"  Curadora: nao consegui ler as vendas da Shopee ({erro}).")
        return []
    contagem = {}
    for node in nodes:
        for pedido in node.get("orders") or []:
            for item in pedido.get("items") or []:
                palavras = dados._palavras(item.get("itemName") or "")[:3]
                if len(palavras) >= 2:
                    termo = " ".join(palavras)
                    contagem[termo] = contagem.get(termo, 0) + 1
    mais = sorted(contagem, key=contagem.get, reverse=True)[:6]
    return [(t, "vendeu no Clube") for t in mais]


# ------------------------------------------------------------------ Mercado Livre

def atualizar_tendencias_ml() -> list:
    """Busca os mais procurados do ML (precisa da chave do ML) e guarda no Upstash."""
    try:
        import mercado_livre

        lista = mercado_livre._requisicao_ml("https://api.mercadolibre.com/trends/MLB", {})
    except Exception as erro:
        print(f"  Curadora: mais buscados do ML indisponiveis ({erro}).")
        return []
    termos = []
    for item in lista or []:
        termo = dados.normalizar(str(item.get("keyword") or "")).strip()
        if termo and not any(fora in termo + " " for fora in _ML_FORA):
            termos.append(" ".join(termo.split()[:4]))
    if termos:
        dados._gravar_json(CHAVE_ML, {"quando": time.time(), "termos": termos[:20]})
    return termos


def termos_do_ml() -> list:
    salvo = dados._ler_json(CHAVE_ML, {})
    termos = salvo.get("termos") if time.time() - float(salvo.get("quando") or 0) < VALIDADE_ML_S else None
    if not termos:
        termos = atualizar_tendencias_ml()
    return [(t, "mais buscado no Mercado Livre") for t in (termos or [])[:8]]


# ------------------------------------------------------------------ escolha do dia

def escolha_do_dia(forcar: bool = False) -> dict:
    """Monta (uma vez por dia) a lista de termos em alta. Anota no Diario."""
    hoje = dados.agora_brasil()
    data = hoje.strftime("%Y-%m-%d")
    salvo = dados._ler_json(CHAVE_DIA, {})
    if salvo.get("data") == data and not forcar:
        return salvo

    vistos, termos, fontes = set(), [], {}
    for termo, fonte in termos_das_vendas() + termos_do_calendario(hoje.date()) + termos_do_ml():
        if termo not in vistos:
            vistos.add(termo)
            termos.append(termo)
            fontes[termo] = fonte
    escolha = {"data": data, "termos": termos, "fontes": fontes, "desligada": False}
    dados._gravar_json(CHAVE_DIA, escolha)

    if termos:
        try:
            import escritorio_dados

            por_fonte = {}
            for termo in termos:
                por_fonte.setdefault(fontes[termo].split(":")[0], []).append(termo)
            motivo = " · ".join(f"{f}: {', '.join(t[:4])}" for f, t in por_fonte.items())
            escritorio_dados.registrar_decisao(
                "curadora", f"Escolhi {len(termos)} buscas em alta para hoje", motivo,
                {"tipo": "curadoria_dia", "data": data})
        except Exception as erro:
            print(f"  Curadora: nao anotei no Diario ({erro}).")
    return escolha


def categorias_da_rodada(base: list) -> list:
    """3 buscas em alta + 2 da lista fixa da pagina /whatsapp (em rodizio)."""
    from robo_whatsapp import CATEGORIAS_POR_LOTE, _categorias_da_vez

    try:
        escolha = escolha_do_dia()
    except Exception as erro:
        print(f"  Curadora: fora do ar ({erro}); usando a lista fixa.")
        escolha = {}
    termos = [] if escolha.get("desligada") else list(escolha.get("termos") or [])
    if not termos:
        return _categorias_da_vez(base)
    rodada = int(time.time() // 3600)
    qtd = min(TERMOS_CURADOS_POR_RODADA, len(termos))
    inicio = (rodada * qtd) % len(termos)
    curados = [termos[(inicio + i) % len(termos)] for i in range(qtd)]
    fixos = [c for c in _categorias_da_vez(base) if c not in curados][:max(0, CATEGORIAS_POR_LOTE - qtd)]
    return curados + fixos


# ------------------------------------------------------------------ nota da oferta

def nota_da_oferta(p: dict, termos_em_alta: list | None = None) -> int:
    """De 0 a 100. Desconto pesa mais; depois vendas, preco de impulso, estrelas e moda."""
    desconto = numero(p.get("priceDiscountRate"))
    vendas = max(numero(p.get("sales")), 1)
    preco = numero(p.get("priceMin"))
    estrelas = numero(p.get("ratingStar"))

    pontos = min(desconto, 70) / 70 * 35
    pontos += max(0.0, min(1.0, (math.log10(vendas) - 2) / 3)) * 25
    # 13/12: produto caro deixou de perder ponto (a Keiti quer eletronicos e eletrodomesticos tambem)
    pontos += 13 if preco <= 30 else 10
    pontos += max(0.0, min(1.0, (estrelas - 4.5) / 0.5)) * 10 if estrelas else 5
    nome = set(dados._palavras(p.get("productName") or ""))
    if p.get("_em_alta") or any(set(dados._palavras(t)) <= nome for t in (termos_em_alta or []) if dados._palavras(t)):
        pontos += 15
    if p.get("_espelho"):
        pontos += 10  # outro grupo de ofertas tambem achou boa
    return int(round(min(pontos, 100)))
