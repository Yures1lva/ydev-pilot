"""Liga o Ydev Pilot ao Claude Desktop e ao ChatGPT.

Uso: .venv/bin/python scripts/ligar_apps.py              (só cria a extensão do Claude)
     .venv/bin/python scripts/ligar_apps.py --chatgpt    (também liga no ChatGPT, com cópia antes)
     .venv/bin/python scripts/ligar_apps.py --desligar-chatgpt

A extensão do Claude é um arquivo: dê dois cliques nela e confirme no próprio Claude.
"""

import argparse
import json
import re
import shlex
import sys
import time
import zipfile
from pathlib import Path

import tomllib

from ydev_pilot import __version__

RAIZ = Path(__file__).resolve().parents[1]
CODEX = Path.home() / ".codex" / "config.toml"
INICIO, FIM = "# >>> Ydev Pilot", "# <<< Ydev Pilot"
FERRAMENTAS = {
    "status": "Diz se o Ydev Pilot está aberto.",
    "look": "Vê a janela que você permitiu.",
    "open": "Abre um programa ou site.",
    "click": "Clica em um botão.",
    "type_text": "Escreve um texto.",
    "press_keys": "Aperta teclas.",
    "scroll": "Rola a janela.",
    "drag": "Arrasta alguma coisa na janela.",
    "choose_file": "Escolhe um arquivo quando um programa pede.",
    "point": "Mostra onde fica alguma coisa.",
    "do_steps": "Faz vários passos seguidos e mostra a janela no fim.",
}


def programa() -> str:
    # Sem resolver o atalho: é ele que faz o Python achar o ambiente do projeto.
    return str(Path(sys.executable).absolute())


def manifesto() -> dict:
    return {
        "manifest_version": "0.3",
        "name": "ydev-pilot",
        "display_name": "Ydev Pilot",
        "version": __version__,
        "description": "Controla o seu computador pelo Ydev Pilot, com tudo visível na tela.",
        "author": {"name": "Ydev"},
        "server": {
            "type": "binary",
            "entry_point": "server/ligar.sh",
            "mcp_config": {"command": "/bin/sh", "args": ["${__dirname}/server/ligar.sh"]},
        },
        "tools": [{"name": n, "description": d} for n, d in FERRAMENTAS.items()],
        "compatibility": {"platforms": ["darwin"]},
    }


def extensao(destino: Path) -> Path:
    destino.parent.mkdir(parents=True, exist_ok=True)
    comando = shlex.join([programa(), "-m", "ydev_pilot", "bridge", "--client", "Claude"])
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as pacote:
        pacote.writestr("manifest.json", json.dumps(manifesto(), ensure_ascii=False, indent=2))
        pacote.writestr("server/ligar.sh", f"#!/bin/sh\nexec {comando}\n")
    return destino


def sem_bloco(texto: str) -> str:
    return re.sub(rf"\n*{re.escape(INICIO)}.*?{re.escape(FIM)}\n?", "\n", texto, flags=re.DOTALL)


def chatgpt(arquivo: Path, ligar: bool) -> Path | None:
    """Põe ou tira só o bloco do Ydev Pilot. O resto do arquivo fica igual. Devolve a cópia."""
    antes = arquivo.read_text(encoding="utf-8") if arquivo.exists() else ""
    outros = tomllib.loads(sem_bloco(antes))
    if "ydev-pilot" in outros.get("mcp_servers", {}):
        raise SystemExit("O ChatGPT já tem um ydev-pilot configurado à mão. Não mexi em nada.")
    depois = sem_bloco(antes).rstrip("\n") + "\n" if INICIO in antes else antes
    if ligar:
        argumentos = json.dumps(["-m", "ydev_pilot", "bridge", "--client", "ChatGPT"])
        depois = (depois.rstrip("\n") + "\n\n" if depois.strip() else "") + (
            f"{INICIO}\n[mcp_servers.ydev-pilot]\n"
            f"command = {json.dumps(programa(), ensure_ascii=False)}\nargs = {argumentos}\n"
            f"startup_timeout_sec = 30\ntool_timeout_sec = 600\n{FIM}\n"
        )
    novo = tomllib.loads(depois)
    novo.get("mcp_servers", {}).pop("ydev-pilot", None)
    if not novo.get("mcp_servers"):
        novo.pop("mcp_servers", None)
    if novo != outros:
        raise SystemExit("O arquivo do ChatGPT mudaria em outra parte. Não mexi em nada.")
    copia = None
    if arquivo.exists():
        copia = arquivo.with_name(f"config.antes-do-ydev-{time.strftime('%Y%m%d-%H%M%S')}.toml")
        copia.write_bytes(arquivo.read_bytes())
        copia.chmod(0o600)
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(depois, encoding="utf-8")
    return copia


def main() -> None:
    parser = argparse.ArgumentParser(description="Liga o Ydev Pilot ao Claude e ao ChatGPT.")
    escolha = parser.add_mutually_exclusive_group()
    escolha.add_argument("--chatgpt", action="store_true", help="liga no ChatGPT do Mac")
    escolha.add_argument("--desligar-chatgpt", action="store_true", help="tira do ChatGPT")
    opcoes = parser.parse_args()
    if opcoes.chatgpt or opcoes.desligar_chatgpt:
        copia = chatgpt(CODEX, opcoes.chatgpt)
        print("Ligado no ChatGPT." if opcoes.chatgpt else "Desligado do ChatGPT.")
        print("Feche e abra o ChatGPT para valer.")
        if copia:
            print(f"Cópia do arquivo de antes: {copia}")
    if not opcoes.desligar_chatgpt:
        pronto = extensao(RAIZ.parent / "Ydev Pilot para o Claude.mcpb")
        print(f"Extensão do Claude pronta: {pronto}")
        print("Dê dois cliques nela e confirme no Claude.")


if __name__ == "__main__":
    main()
