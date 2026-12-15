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
