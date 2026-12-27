"""Liga o Ydev Pilot ao Gemini: guarda a chave nas Chaves do macOS e salva a configuração.

A chave é pedida escondida e testada com um "oi", sem nada da sua tela. Ela não vai para nenhum
arquivo. Voz e microfone ficam desligados, porque precisariam baixar modelos.

Uso: .venv/bin/python scripts/ligar_gemini.py            (liga)
     .venv/bin/python scripts/ligar_gemini.py --nova     (troca a chave guardada)
"""

import argparse
import getpass
import re

from ydev_pilot import keychain
from ydev_pilot.config import config_path, hosted_config, save_config
from ydev_pilot.providers import ProviderError, make_brain

SERVICO = "Ydev Pilot Gemini"


def configuracao() -> dict:
    config = hosted_config("gemini")
    config["listen"]["mode"] = "off"
    config["reply"]["voice"] = False
    return config


def testar(config: dict, chave: str) -> None:
    ajustes = {**config["brain"], "api_key": chave, "timeout": 40, "load_timeout": 40}
    make_brain(ajustes).step([{"role": "user", "content": "Responda só: oi"}], [], max_tokens=8)


def main() -> None:
    parser = argparse.ArgumentParser(description="Liga o Ydev Pilot ao Gemini.")
    parser.add_argument("--nova", action="store_true", help="troca a chave guardada")
    nova = parser.parse_args().nova
    if not keychain.available():
        raise SystemExit("Por enquanto isto só funciona no Mac.")
    config = configuracao()
    chave = "" if nova else keychain.read(SERVICO)
    guardada = bool(chave)
    if guardada:
        print("Já existe uma chave guardada. Vou usar essa.")
    else:
        chave = getpass.getpass("Cole a chave do Gemini e aperte Enter (ela não aparece): ").strip()
        if not re.fullmatch(r"[A-Za-z0-9._\-]{8,512}", chave):
            raise SystemExit("Isso não parece uma chave. Nada foi enviado nem guardado.")
    print("Testando a chave com um oi...", flush=True)
    try:
        testar(config, chave)
    except ProviderError as erro:
        texto = str(erro)
        if "rejected the API key" in texto:
            raise SystemExit("O Google recusou a chave. Não guardei nada novo.") from None
        print(f"Não consegui testar agora: {texto}")
        if input("Quer continuar mesmo assim? [s/N]: ").strip().casefold() not in {"s", "sim"}:
            raise SystemExit("Certo. Não guardei nada novo.") from None
    else:
        print("A chave funciona.")
    if not guardada:
        try:
            keychain.save(SERVICO, chave)
        except (OSError, ValueError) as erro:
            raise SystemExit(f"Não consegui guardar nas Chaves do macOS: {erro}") from None
        print("Guardei a chave nas Chaves do macOS.")
    if config_path().exists():
        copia = config_path().with_suffix(".antes.toml")
        copia.write_bytes(config_path().read_bytes())
        print(f"Já havia uma configuração. Deixei uma cópia em {copia}")
    print(f"Configuração salva, sem a chave, em {save_config(config)}")
    print("\nPronto. Para abrir o Ydev Pilot: .venv/bin/ydev-pilot up")


if __name__ == "__main__":
    main()
