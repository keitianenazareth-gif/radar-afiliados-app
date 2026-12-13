"""
vigia.py
--------
O "gerente" da equipe de robos: confere se o robo do WhatsApp e o robo do
Instagram estao funcionando e escreve um resumo curto.

Roda sozinho no GitHub Actions (workflow "Vigia dos robos"), separado do
Railway: se o Railway parar, o vigia continua de pe para avisar.
Quando encontra problema, termina com erro -> o GitHub manda e-mail, e
manda tambem um aviso no celular (app ntfy; ver alerta_celular.py).

Nao envia nada e nao muda nada: so le.

Uso:
    python vigia.py
Precisa de: UPSTASH_REDIS_REST_URL, UPSTASH_REDIS_REST_TOKEN
Opcional (para conferir o chip): WHATSAPP_API_URL, WHATSAPP_API_KEY, WHATSAPP_INSTANCIA
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta

import whatsapp_dados as dados

RAILWAY_ATRASO_MAX = timedelta(minutes=40)  # o Railway roda a cada 10 min
FOLGA_RODADA = timedelta(minutes=30)        # tempo para a rodada terminar de sair


def _quando(texto: str, agora: datetime) -> datetime | None:
    """Converte "dd/mm HH:MM" (formato dos registros) em data com ano."""
    try:
        data = datetime.strptime(f"{agora.year}/{texto}", "%Y/%d/%m %H:%M").replace(tzinfo=agora.tzinfo)
    except (TypeError, ValueError):
        return None
    if data > agora + timedelta(days=1):  # virada de ano
        data = data.replace(year=agora.year - 1)
    return data


def _ultima_rodada_esperada(config: dict, agora: datetime) -> datetime | None:
    """Horario da ultima rodada que ja deveria ter saido (com folga)."""
    horas = []
    for hora in config.get("rodadas") or []:
        try:
            h, m = str(hora).split(":")
            horas.append((int(h), int(m)))
        except ValueError:
            continue
    if not horas:
        return None
    candidatas = []
    for dias in (0, 1):
        dia = agora - timedelta(days=dias)
        for h, m in horas:
            momento = dia.replace(hour=h, minute=m, second=0, microsecond=0)
            if momento + FOLGA_RODADA <= agora:
                candidatas.append(momento)
    return max(candidatas) if candidatas else None


def conferir_whatsapp(agora: datetime, problemas: list, linhas: list) -> None:
    import robo_whatsapp as robo

    config = dados.ler_config()
    if robo.ROBO_PARADO:
        linhas.append("WhatsApp: robo PARADO no codigo (ROBO_PARADO = True). Nada sai.")
        return
    if not config.get("ativo"):
        linhas.append("WhatsApp: robo pausado na pagina /whatsapp. Nada sai.")
        return

    # Chip conectado?
    if robo.conexao_configurada():
        linhas.append("WhatsApp: nao deu para conferir o chip (faltam as chaves da Evolution aqui).")
    else:
        try:
            estado = robo._evolution("GET", f"/instance/connectionState/{robo._env('WHATSAPP_INSTANCIA')}")
            estado = ((estado or {}).get("instance") or {}).get("state") or estado
        except RuntimeError as erro:
            estado = f"erro: {erro}"
        if estado == "open":
            linhas.append("WhatsApp: chip conectado.")
            grupo = robo.grupo_destino()
            try:
                ids = {g["id"] for g in robo.listar_grupos()}
                if grupo and grupo not in ids:
                    problemas.append(f"O chip nao esta mais no grupo escolhido ({config.get('grupo_nome') or grupo}).")
            except RuntimeError as erro:
                if "Connection Closed" in str(erro):
                    problemas.append("A Evolution diz que o chip esta conectado, mas a conexao com o "
                                     "WhatsApp esta FECHADA. Precisa reconectar (ler o QR code de novo).")
                else:
                    linhas.append(f"WhatsApp: nao consegui listar os grupos ({erro}).")
        else:
            problemas.append(f"Chip do WhatsApp DESCONECTADO (estado: {str(estado)[:150]}). "
                             "Precisa reconectar na Evolution API (ler o QR code de novo).")

    # A ultima rodada saiu?
    log = dados._ler_json(dados.CHAVE_LOG, [])
    oks = [d for d in (_quando(e.get("quando"), agora) for e in log if e.get("ok")) if d]
    ultimo_ok = max(oks) if oks else None
    esperada = _ultima_rodada_esperada(config, agora)
    texto_ultimo = f"{ultimo_ok:%d/%m %H:%M}" if ultimo_ok else "nenhum no registro"
    linhas.append(f"WhatsApp: ultimo envio que deu certo: {texto_ultimo}.")
    if esperada and (not ultimo_ok or ultimo_ok < esperada - timedelta(minutes=5)):
        problemas.append(f"A rodada das {esperada:%d/%m %H:%M} nao saiu (ultimo envio certo: {texto_ultimo}).")

    # Erros das ultimas 24 horas
    erros = {}
    for e in log:
        data = _quando(e.get("quando"), agora)
        if data and data > agora - timedelta(hours=24) and not e.get("ok") and e.get("erro"):
            chave = str(e["erro"])[:120]
            erros[chave] = erros.get(chave, 0) + 1
    for erro, vezes in sorted(erros.items(), key=lambda x: -x[1])[:3]:
        linhas.append(f"WhatsApp: erro {vezes}x nas ultimas 24h: {erro}")


def conferir_instagram(agora: datetime, problemas: list, linhas: list) -> None:
    execucao = dados._ler_json("instagram:execucao", {})
    data = _quando(execucao.get("quando"), agora)
    if not data:
        problemas.append("Nao achei a ultima execucao do robo do Instagram/Railway.")
        return
    if agora - data > RAILWAY_ATRASO_MAX:
        problemas.append(f"O Railway parece parado: a ultima execucao foi em {data:%d/%m %H:%M}.")
    else:
        linhas.append(f"Railway: rodando (ultima execucao {data:%H:%M}).")
    if not execucao.get("ativo"):
        linhas.append("Instagram: robo do QUERO desligado na pagina /instagram-robo.")
        return
    erro = execucao.get("erro") or execucao.get("erro_direct")
    if erro:
        if "190" in str(erro) or "expired" in str(erro).lower():
            problemas.append("Instagram: a chave de acesso VENCEU. O robo do QUERO nao esta respondendo "
                             "ninguem. Abra /instagram-robo e clique em \"Conectar Instagram\".")
        else:
            problemas.append(f"Instagram: erro no robo do QUERO: {str(erro)[:200]}")
    else:
        linhas.append(f"Instagram: robo do QUERO ok ({execucao.get('enviadas', 0)} respostas na ultima execucao, "
                      f"{execucao.get('esperando', 0)} esperando).")


def main() -> int:
    agora = dados.agora_brasil()
    problemas: list = []
    linhas: list = []
    por_agente: dict = {}  # para o Escritorio: problemas de cada funcionario
    for agente, conferir in (("garimpeiro", conferir_whatsapp), ("atendente", conferir_instagram)):
        antes = len(problemas)
        try:
            conferir(agora, problemas, linhas)
        except Exception as erro:  # o vigia nunca pode cair calado
            problemas.append(f"O vigia nao conseguiu conferir ({conferir.__name__}): {erro}")
        por_agente[agente] = problemas[antes:]

    try:
        import escritorio_dados

        escritorio_dados.gravar_vigia({
            "quando": agora.strftime("%d/%m %H:%M"),
            "problemas": problemas,
            "linhas": linhas,
            "por_agente": por_agente,
        })
    except Exception as erro:
        linhas.append(f"Nao consegui gravar o resultado no Escritorio: {erro}")

    titulo = "TUDO CERTO" if not problemas else f"{len(problemas)} PROBLEMA(S)"
    texto = [f"Vigia dos robos - {agora:%d/%m %H:%M} - {titulo}", ""]
    if problemas:
        texto += ["PROBLEMAS:"] + [f"- {p}" for p in problemas] + [""]
    texto += ["Situacao:"] + [f"- {l}" for l in linhas]
    resumo = "\n".join(texto)
    print(resumo)

    arquivo = os.environ.get("GITHUB_STEP_SUMMARY")
    if arquivo:
        with open(arquivo, "a", encoding="utf-8") as f:
            f.write("```\n" + resumo + "\n```\n")
    if problemas:
        try:
            import alerta_celular

            alerta_celular.avisar(f"Vigia dos robôs: {len(problemas)} problema(s)",
                                  "\n".join(f"- {p}" for p in problemas)[:1500],
                                  chave="vigia", horas=10,
                                  link=alerta_celular.LINK_PAGINA_WHATSAPP)
        except Exception as erro:  # noqa: BLE001 - o vigia nunca cai por causa do aviso
            print(f"Aviso no celular falhou: {erro}")
    if problemas and os.environ.get("GITHUB_ACTIONS"):
        for p in problemas:
            print(f"::error title=Vigia::{p}")
    return 1 if problemas else 0


if __name__ == "__main__":
    sys.exit(main())
