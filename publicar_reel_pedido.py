"""
publicar_reel_pedido.py
-----------------------
Roda no GitHub Actions (workflow "Publicar Reel"), a partir de pedidos/publicar-*.json:
  {"modo": "conferir" | "publicar", "video": url, "legenda": texto, "nome": texto,
   "produtos": [{"busca": "cortina"}, ...]}
- conferir: so mostra no log os produtos achados nos stories ligados ao robo do QUERO.
- publicar: posta o Reel e liga o post ao robo do QUERO com esses produtos.
"""

import glob
import json
import sys

import robo_instagram as ri
import whatsapp_dados as dados
from web import instagram_publish as ig


def _achar(busca: str, stories: dict) -> dict:
    achados = [s for s in stories.values() if busca.lower() in (s.get("nome") or "").lower()]
    achados.sort(key=lambda s: s.get("quando", 0))
    return (achados[-1]["produtos"][0] if achados and achados[-1].get("produtos") else {})


def _preco_atual(link: str, titulo: str = "") -> str:
    """Preco de agora, consultado na API da loja (so para conferir; nunca derruba)."""
    import re

    import requests

    try:
        final = requests.get(link, allow_redirects=True, timeout=20,
                             headers={"User-Agent": "Mozilla/5.0"}).url
    except requests.RequestException as erro:
        return f"nao abriu ({erro})"
    try:
        if "shopee" in final:
            m = re.search(r"/(\d+)/(\d+)(?:\?|$)", final) or re.search(r"i\.(\d+)\.(\d+)", final)
            if not m:
                return f"sem id ({final[:80]})"
            from shopee import _chamar_graphql
            q = ("{productOfferV2(itemId:%s,limit:1){nodes{productName priceMin priceMax "
                 "priceDiscountRate sales}}}" % m.group(2))
            nos = _chamar_graphql(q)["productOfferV2"]["nodes"]
            return f"Shopee {nos[0]}" if nos else "Shopee: nao achei o item (acabou?)"
        m = re.search(r"(MLB-?\d+)", final)
        if not m:
            for item in dados._ler_json("whatsapp:fila", []) or []:
                if item.get("link") == link:
                    print("    na fila:", {k: v for k, v in item.items() if k != "imagem"})
                    m = re.search(r"(MLB-?\d+)", json.dumps(item, ensure_ascii=False))
        if not m:
            from mercado_livre import _buscar_bruto
            try:
                achados = _buscar_bruto(titulo, 5)
            except Exception as erro:  # noqa: BLE001
                return f"ML sem id; busca falhou ({erro})"
            return "ML busca pelo nome: " + " || ".join(
                f"{a['titulo'][:60]} R${a['preco']} (antes {a['preco'] and round(a['preco'] / (1 - a['desconto'] / 100), 2) if a['desconto'] else '-'})"
                for a in achados)
        from mercado_livre import _requisicao_ml
        item = _requisicao_ml(f"https://api.mercadolibre.com/items/{m.group(1).replace('-', '')}", {})
        return (f"ML preco={item.get('price')} original={item.get('original_price')} "
                f"status={item.get('status')} estoque={item.get('available_quantity')}")
    except Exception as erro:  # noqa: BLE001
        return f"erro ao consultar: {erro}"


def main() -> int:
    pedidos = sorted(glob.glob("pedidos/publicar-*.json"))
    if not pedidos:
        print("Nenhum pedido.")
        return 0
    with open(pedidos[-1], encoding="utf-8") as f:
        pedido = json.load(f)
    stories = ri.ler_config().get("stories") or {}
    produtos = []
    for p in pedido["produtos"]:
        achado = p.get("link") and p or _achar(p["busca"], stories)
        print(f"[{p.get('busca')}] -> {achado.get('titulo')} | {achado.get('link')}")
        if achado.get("link"):
            print(f"    preco agora: {_preco_atual(achado['link'], achado.get('titulo', ''))}")
        if achado.get("link", "").startswith("https://"):
            produtos.append({"titulo": achado.get("titulo", "")[:80], "foto": achado.get("foto", ""),
                             "link": achado["link"]})
    if pedido.get("modo") != "publicar":
        print("Modo conferir: nada publicado.")
        return 0
    if len(produtos) != len(pedido["produtos"]):
        print("Faltou link de algum produto: NAO publiquei.")
        return 1
    if dados._cmd(["SET", f"reel:publicado:{pedidos[-1]}", "1", "NX", "EX", "604800"]) != "OK":
        print("Este pedido ja foi publicado antes: NAO publiquei de novo.")
        return 0
    media_id = ig.postar_reel(pedido["video"], pedido["legenda"])
    midia = ig.dados_da_midia(media_id)
    if midia.get("shortcode"):
        ri.ligar_post(midia["shortcode"], pedido.get("nome", "Reel"), produtos)
    ri.registrar_publicado({"tipo": "reel", "media_id": media_id, "link": midia.get("permalink", ""),
                            "nome": pedido.get("nome", "")})
    print(f"Reel publicado: {midia.get('permalink') or media_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
