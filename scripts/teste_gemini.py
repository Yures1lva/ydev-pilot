"""Testa o Gemini com uma tela de mentira, desenhada aqui.

Não captura a tela do Mac, não clica e não digita. A chave é pedida escondida, vale só enquanto o
teste roda e não é gravada. Só o desenho e os pedidos de teste vão para o Google.

Uso: .venv/bin/python scripts/teste_gemini.py [--modelo NOME]
"""

import argparse
import getpass
import os
import re
import sys
import termios
import time
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFont

from ydev_pilot.config import hosted_config
from ydev_pilot.decide.engine import JevDecider
from ydev_pilot.decide.types import Question
from ydev_pilot.grounding.grounder import VLMLocator, adapter_for
from ydev_pilot.interfaces import Shot
from ydev_pilot.providers import ProviderError, make_brain, openai_compat
from ydev_pilot.providers.openai_compat import parse_tool_call

TAMANHO = (1280, 800)
BOTOES = {
    "Anexar": (300, 700, 430, 750),
    "Enviar": (1090, 700, 1230, 750),
    "Ajustes": (30, 730, 230, 775),
    "Pesquisar": (30, 90, 230, 130),
}
PEDIDOS = {
    "o botão Enviar": "Enviar",
    "o botão de anexar arquivo": "Anexar",
    "o botão Ajustes": "Ajustes",
    "o campo de pesquisa": "Pesquisar",
}
PASTA = Path(__file__).resolve().parents[2] / "resultados"
ESPERA = 60
#: O Google pode segurar um pedido por minutos antes de dizer que está cheio.
PACIENCIA = 40
CHEIO, LIMITE = "is overloaded for now", "is used up for now"
#: Quando um modelo está sobrecarregado, o próximo assume. Todos têm uso grátis.
#: O primeiro acertou tudo em cerca de 1,3 s por botão, e os outros demoraram demais (26/12/2026).
MODELOS = ("gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.8-flash")


def chamada(resposta) -> tuple[str, dict]:
    """A ferramenta que o modelo escolheu, ou nada."""
    return parse_tool_call(resposta.tool_calls[0]) if resposta.tool_calls else ("nada", {})


def desenhar() -> Image.Image:
    tela = Image.new("RGB", TAMANHO, "#f4f5f8")
    d = ImageDraw.Draw(tela)
    letra, titulo = ImageFont.load_default(20), ImageFont.load_default(26)
    d.rectangle((0, 0, 1280, 56), fill="#20304a")
    d.text((30, 13), "Mensagens (tela de mentira)", fill="white", font=titulo)
    d.rectangle((0, 56, 260, 800), fill="#e4e8f0")
    for i, nome in enumerate(("Contato A", "Contato B", "Contato C")):
        d.text((40, 170 + i * 60), nome, fill="#20304a", font=letra)
    d.rounded_rectangle((300, 110, 760, 170), 16, fill="white")
    d.text((320, 128), "Que horas sai a live?", fill="#222222", font=letra)
    d.rounded_rectangle((450, 700, 1070, 750), 10, fill="white", outline="#9aa4b5")
    d.text((470, 713), "Escreva uma mensagem", fill="#808998", font=letra)
    for nome, caixa in BOTOES.items():
        cor = "#2563eb" if nome == "Enviar" else "#ffffff"
        d.rounded_rectangle(caixa, 10, fill=cor, outline="#9aa4b5")
        meio = ((caixa[0] + caixa[2]) / 2, (caixa[1] + caixa[3]) / 2)
        d.text(meio, nome, fill="white" if nome == "Enviar" else "#20304a", font=letra, anchor="mm")
    return tela


def cheio(erro: ProviderError) -> bool:
    return erro.kind == "timeout" or CHEIO in str(erro)


def tentar(funcao, pausa=time.sleep):
    """Espera e tenta de novo no limite por minuto ou com o servidor sobrecarregado."""
    for espera in (10, 0):
        try:
            print(f"   Aguardando o Gemini (até {PACIENCIA} s)...", flush=True)
            return funcao()
        except ProviderError as erro:
            limite = LIMITE in str(erro)
            if not espera or not (limite or cheio(erro)):
                raise
            segundos = ESPERA if limite else espera
            motivo = "Limite por minuto atingido" if limite else "O Gemini está cheio ou demorou"
            print(f"   {motivo}. Esperando {segundos} segundos...", flush=True)
            pausa(segundos)


def testar_modelos(criar, modelos, pasta: Path, pausa=time.sleep, trabalho=None) -> bool:
    """Passa para o próximo modelo só quando o atual continua sobrecarregado."""
    for numero, modelo in enumerate(modelos, 1):
        ia = criar(modelo)
        try:
            print(f"\nModelo: {modelo}", flush=True)
            return (trabalho or testar)(ia, pasta, pausa)
        except ProviderError as erro:
            if not cheio(erro) or numero == len(modelos):
                raise
            print("   Continua cheio. Vou tentar outro modelo do Gemini.", flush=True)
        finally:
            ia.close()
    return False


def testar(ia, pasta: Path = PASTA, pausa=time.sleep) -> bool:
    linhas: list[str] = []

    def dizer(certo: bool, texto: str) -> None:
        linhas.append(f"{'CERTO' if certo else 'ERRADO'}  {texto}")
        print("  " + linhas[-1], flush=True)

    print("\nEtapa 1 de 3: o Gemini escolhe uma ação", flush=True)
    clicar = {
        "type": "function",
        "function": {
            "name": "click",
            "description": "Click one element on the screen.",
            "parameters": {
                "type": "object",
                "properties": {"target": {"type": "string"}},
                "required": ["target"],
            },
        },
    }
    pedido = [{"role": "user", "content": "Use the tool to click the button named Enviar."}]
    acao, dados = chamada(tentar(lambda: ia.step(pedido, [clicar]), pausa))
    alvo = str(dados.get("target", ""))
    dizer(acao == "click" and "enviar" in alvo.lower(), f"pediu: {acao} em {alvo!r}")

    print("\nEtapa 2 de 3: o Gemini toma uma decisão", flush=True)
    opcoes = {"send": "Send the message now", "cancel": "Discard the message"}
    escolha = tentar(
        lambda: JevDecider(ia).decide(
            {"request": "Send the message to Contato A.", "status": "The message is written."},
            {"next": Question("choice", opcoes)},
        ),
        pausa,
    ).fields["next"]
    dizer(escolha.value == "send", f"escolheu: {escolha.value}")

    print("\nEtapa 3 de 3: o Gemini acha os botões na tela de mentira", flush=True)
    tela = desenhar()
    marcada = tela.copy()
    d = ImageDraw.Draw(marcada)
    olhos = VLMLocator(ia, adapter_for("generic-json"))
    for descricao, nome in PEDIDOS.items():
        inicio = time.monotonic()
        ponto = tentar(lambda alvo=descricao: olhos.locate(Shot(tela, 1, (0, 0), 1.0), alvo), pausa)
        x0, y0, x1, y1 = BOTOES[nome]
        certo = ponto.found and x0 <= ponto.x <= x1 and y0 <= ponto.y <= y1
        dizer(certo, f"{descricao} ({time.monotonic() - inicio:.1f} s)")
        if ponto.found:
            cor = "#16a34a" if certo else "#dc2626"
            for r in (14, 13, 12, 3):
                d.ellipse((ponto.x - r, ponto.y - r, ponto.x + r, ponto.y + r), outline=cor)

    certos = sum(linha.startswith("CERTO") for linha in linhas)
    linhas.append(f"{certos} de {len(linhas)} certos, com {ia.model}")
    pasta.mkdir(exist_ok=True)
    marcada.save(pasta / "teste-gemini.png")
    (pasta / "teste-gemini.txt").write_text("\n".join(linhas) + "\n", encoding="utf-8")
    print(f"\nResultado: {linhas[-1]}\nImagem marcada: {pasta / 'teste-gemini.png'}")
    return certos == len(linhas) - 1


def pedir_chave(nome: str) -> None:
    """A chave fica só na memória deste programa."""
    if os.environ.get(nome, "").strip():
        return
    chave = getpass.getpass("Cole a chave do Gemini e aperte Enter (ela não aparece): ").strip()
    if not re.fullmatch(r"[\x21-\x7e]{10,}", chave):
        raise SystemExit("Isso não parece uma chave. Nada foi enviado.")
    os.environ[nome] = chave
    print("\nPronto, chave recebida. Agora é só esperar, não precisa digitar nada.")


def rodar(modelos, trabalho=None) -> bool:
    """Tenta cada modelo. Se todos estiverem cheios, oferece tentar de novo com a mesma chave."""
    openai_compat.BUSY_WAITS = ()  # as novas tentativas são daqui, com aviso na tela
    ajustes = hosted_config("gemini")["eyes"]
    pedir_chave(ajustes["api_key_env"])

    def criar(modelo: str):
        limites = {"timeout": PACIENCIA, "load_timeout": PACIENCIA}
        return make_brain({**ajustes, **limites, "model": modelo}, role="eyes")

    while True:
        try:
            return testar_modelos(criar, modelos, PASTA, trabalho=trabalho)
        except ProviderError as erro:
            if not cheio(erro):
                raise SystemExit(f"\nNão deu certo: {erro}\nO que fazer: {erro.fix}") from None
        print("\nTodos os modelos estão cheios agora. A chave continua valendo aqui.")
        termios.tcflush(sys.stdin, termios.TCIFLUSH)  # o que foi digitado durante a espera
        input("Aperte Enter para tentar de novo, ou feche esta aba para sair: ")


def destino() -> str:
    return httpx.URL(hosted_config("gemini")["eyes"]["base_url"]).host


def main() -> None:
    parser = argparse.ArgumentParser(description="Testa o Gemini com uma tela de mentira.")
    parser.add_argument("--modelo", help="outro modelo do Gemini")
    argumentos = parser.parse_args()
    print("Teste com tela de mentira. Nada da sua tela real é enviado.")
    print(f"Destino: {destino()}")
    raise SystemExit(0 if rodar([argumentos.modelo] if argumentos.modelo else MODELOS) else 1)


if __name__ == "__main__":
    main()
