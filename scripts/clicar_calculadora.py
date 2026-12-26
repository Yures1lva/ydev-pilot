"""Os primeiros cliques de verdade, só na Calculadora e com a sua permissão um a um.

O Gemini monta o plano a partir de uma foto da janela. Depois a seta mostra cada botão, o cartão
pergunta, e só um "Permitir" libera um único clique. Um não, a falta de resposta ou qualquer
surpresa encerra tudo. Este programa não digita nada.

Uso: .venv/bin/python scripts/clicar_calculadora.py [--pedido "Some 7 mais 8"]
"""

import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ensaio_tela_real import achar, fotografar, ler_argumentos, planejar, preparar
from PIL import ImageChops
from PySide6.QtCore import QEventLoop, QRect, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication
from teste_gemini import MODELOS, PASTA, rodar

from ydev_pilot.interfaces import Point, Shot
from ydev_pilot.overlay.confirm import ConfirmCard
from ydev_pilot.overlay.pointer import PointerOverlay
from ydev_pilot.overlay.timeline import Timeline, TimelinePanel
from ydev_pilot.perception.windows import Window
from ydev_pilot.safety.consent import Consent, guard_actuator

APP = "Calculadora"
#: A faixa de cima tem os botões de fechar e minimizar. Nela não se clica.
TOPO = 50
RESPOSTA = "r1"


class Parar(Exception):
    """Encerra tudo sem fazer mais nada. A mensagem diz o motivo."""


def esperar(ms: int) -> None:
    """Espera com as animações andando."""
    laco = QEventLoop()
    QTimer.singleShot(ms, laco.quit)
    laco.exec()


def mudou(antes: Shot, depois: Shot) -> bool:
    if antes.image.size != depois.image.size:
        return True
    diferenca = ImageChops.difference(antes.image, depois.image).convert("L")
    return sum(diferenca.histogram()[40:]) > 30


def igual_em_volta(antes: Shot, agora: Shot, ponto: Point, lado: int = 18) -> bool:
    """Se o botão continua o mesmo que estava na tela na hora da pergunta."""
    x = ponto.x * antes.scale - antes.origin[0]
    y = ponto.y * antes.scale - antes.origin[1]
    raio = lado * antes.scale
    area = tuple(round(v) for v in (x - raio, y - raio, x + raio, y + raio))
    diferenca = ImageChops.difference(antes.image.crop(area), agora.image.crop(area)).convert("L")
    return sum(diferenca.histogram()[40:]) <= 0.1 * diferenca.width * diferenca.height


class Cliques:
    def __init__(
        self,
        janela: Window,
        janelas: Any,
        maos: Any,
        *,
        foto: Callable[[Window], Shot] = fotografar,
        cartao: Callable[..., ConfirmCard] = ConfirmCard,
    ) -> None:
        self.janela, self.janelas, self.foto, self.cartao = janela, janelas, foto, cartao
        self.permissao = Consent(lambda: True)
        # A mesma trava do programa: um clique sem um sim é recusado aqui também.
        self.maos = guard_actuator(maos, self.permissao)
        self.linha = Timeline("pt-BR")
        self.painel = TimelinePanel(self.linha)
        self.linha.changed = self.painel.changed
        self.setas = PointerOverlay()
        self.setas.sync_screens()

    def contar(self, evento: str, **dados: Any) -> None:
        self.linha.note(evento, {"response_id": RESPOSTA, **dados})

    def abrir_linha(self) -> None:
        """No canto direito de baixo, ou no esquerdo quando cobriria a Calculadora."""
        self.painel.toggle()
        if self.painel.geometry().intersects(QRect(*self.janela.box)):
            area = QGuiApplication.primaryScreen().availableGeometry()
            self.painel.move(area.left(), self.painel.y())

    def perguntar(self, pergunta: str) -> str:
        """Allow, Deny ou nada. Volta só quando o cartão já saiu da tela."""
        respostas: list[str] = []
        self.contar("confirm.request", prompt=pergunta, options=["Allow", "Deny"])
        cartao = self.cartao(pergunta, timeout=60, locale="pt-BR", response_id=RESPOSTA)
        cartao.answered.connect(lambda _id, escolha: respostas.append(escolha))
        cartao.answered.connect(lambda *_: self.setas.hide())
        laco = QEventLoop()
        cartao.finished.connect(lambda sim: laco.exit(int(sim)))
        cartao.show_card()
        permitido = laco.exec() == 1
        cartao.deleteLater()
        self.setas.hide()
        # O tempo que acabou é uma falta de resposta, e só "Allow" com o cartão de acordo libera.
        resposta = respostas[0] if respostas else ""
        if resposta == "Allow" and not permitido:
            resposta = ""
        self.contar("confirm.closed", choice=resposta)
        return resposta

    def conferir(self, ponto: Point | None = None) -> None:
        """A mesma janela, no mesmo lugar e sem nada na frente do botão."""
        todas = self.janelas.windows()
        atual = next((j for j in todas if j.id == self.janela.id), None)
        if atual is None:
            raise Parar(f"A janela da {APP} não está mais na tela.")
        if atual.box != self.janela.box:
            raise Parar(f"A janela da {APP} mudou de lugar ou de tamanho depois da foto.")
        if ponto is None:
            return
        x, y, largura, altura = atual.box
        if not (x < ponto.x < x + largura and y + TOPO < ponto.y < y + altura):
            raise Parar(f"O ponto fica fora dos botões da {APP}.")
        em_cima = next(
            j
            for j in todas
            if j.box[0] <= ponto.x < j.box[0] + j.box[2]
            and j.box[1] <= ponto.y < j.box[1] + j.box[3]
        )
        if em_cima.id != self.janela.id:
            raise Parar(f"Outra janela está na frente do botão: {em_cima.app or 'sem nome'}.")

    def trazer(self) -> None:
        if not self.janelas.activate(self.janela):
            raise Parar(f"Não consegui trazer a {APP} para a frente.")
        esperar(350)

    def fazer(self, pedido: str, plano: list[tuple[str, Point]]) -> bool:
        self.contar("input_text", text=pedido)
        self.abrir_linha()
        esperar(500)
        feitos = 0
        numero = ""
        try:
            self.conferir()
            if self.perguntar(f"Bring {self.janela.app} to the front?") != "Allow":
                raise Parar("Sem a sua permissão, não mexi em nada.")
            for feitos, (passo, ponto) in enumerate(plano):
                numero = str(feitos + 1)
                self.um_clique(numero, " ".join(passo.replace('"', "'").split())[:60], ponto)
            feitos = len(plano)
        except Parar as motivo:
            if numero:
                resultado = {"id": numero, "ok": False, "error": str(motivo)}
                self.contar("computer.command.results", results=[resultado])
            self.contar("response.done", status="cancelled")
            print(f"\nParei: {motivo}", flush=True)
        else:
            self.contar("response.done", status="completed")
        finally:
            self.setas.hide()
        print(f"\nResultado: {feitos} de {len(plano)} cliques feitos.", flush=True)
        return feitos == len(plano)

    def um_clique(self, numero: str, nome: str, ponto: Point) -> None:
        self.contar("computer.commands", commands=[{"id": numero, "label": f"Click {nome}"}])
        self.trazer()
        self.conferir(ponto)
        antes = self.foto(self.janela)
        self.setas.show_point(ponto.x, ponto.y, nome)
        esperar(500)
        escolha = self.perguntar(f'Click "{nome}" in {self.janela.app}?')
        if escolha != "Allow":
            raise Parar("Você negou." if escolha else "Ninguém respondeu, então vale como não.")
        # Responder ao cartão tira a frente da Calculadora, então ela volta e tudo é conferido.
        self.trazer()
        self.conferir(ponto)
        agora = self.foto(self.janela)
        if not igual_em_volta(antes, agora, ponto):
            raise Parar("O botão mudou depois da sua resposta.")
        with self.permissao.command():
            self.permissao.grant()
            self.maos.click(ponto.x, ponto.y)
        esperar(500)
        if not mudou(agora, self.foto(self.janela)):
            raise Parar("Cliquei, mas não vi nada mudar na janela.")
        self.contar("computer.command.results", results=[{"id": numero, "ok": True}])
        print(f"   {numero}. cliquei em {nome}", flush=True)


def pode_clicar() -> bool:
    import Quartz
    from ApplicationServices import AXIsProcessTrusted

    if Quartz.CGPreflightPostEventAccess() and AXIsProcessTrusted():
        return True
    Quartz.CGRequestPostEventAccess()  # abre o pedido do próprio macOS
    return False


def main() -> None:
    app, pedido = ler_argumentos("Cliques de verdade na Calculadora, com permissão um a um.")
    if app != APP:
        raise SystemExit("Por enquanto, este teste só clica na Calculadora.")
    print("CLIQUES DE VERDADE, só na Calculadora. Você permite um por um.")
    print(f"Pedido: {pedido}")
    input(f"\nAbra a {APP}, deixe zerada e à vista, e aperte Enter aqui: ")
    if not pode_clicar():
        raise SystemExit(
            "\nFalta a permissão de Acessibilidade do macOS. Nada foi feito.\n"
            "Se você quiser liberar: Ajustes do Sistema > Privacidade e Segurança >\n"
            "Acessibilidade, para o programa que abriu este Terminal. Depois rode de novo."
        )
    janela, foto = preparar(app)
    planos: list[list[tuple[str, Point]]] = []

    def trabalho(ia, pasta: Path, pausa) -> bool:
        plano = planejar(ia, foto, pedido, pasta, pausa)
        planos.append(plano)
        return bool(plano) and all(ponto.found for _, ponto in plano)

    if not rodar(MODELOS, trabalho):
        raise SystemExit("\nO plano ficou incompleto, então não cliquei em nada.")
    os.environ.pop("GEMINI_API_KEY", None)  # o Gemini não é mais usado daqui em diante

    from ydev_pilot.actions.input import PynputActuator
    from ydev_pilot.perception.windows import make_windows

    qt = QApplication(sys.argv[:1])
    qt.setQuitOnLastWindowClosed(False)
    janelas = make_windows()
    print("\nOlhe para a Calculadora. O cartão aparece no canto de cima, à direita.", flush=True)
    cliques = Cliques(janela, janelas, PynputActuator(cursor_speed=0.35))
    certo = cliques.fazer(pedido, planos[-1])
    if achar(janelas.windows(), app) is not None:
        fotografar(janela).image.save(PASTA / "cliques-final.png")
        print(f"Foto do final: {PASTA / 'cliques-final.png'}")
    print("Feche a linha do tempo no X para terminar.", flush=True)
    fim = time.monotonic() + 180
    while cliques.painel.isVisible() and time.monotonic() < fim:
        esperar(200)
    raise SystemExit(0 if certo else 1)


if __name__ == "__main__":
    main()
