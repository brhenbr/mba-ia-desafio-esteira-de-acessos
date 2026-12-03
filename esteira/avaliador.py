"""Roda o fluxo do avaliador (os 12 passos do enunciado) contra a pilha real.

    uv run esteira-avaliador                 # sobe o que faltar (Nimbus e API) e roda tudo
    uv run esteira-avaliador --api-externa   # usa a API já no ar (o passo 7 pede o reinício manual)
    uv run esteira-avaliador --so 2,5,8      # roda só alguns passos

Usa o modelo de verdade (Gemini): consome cota. O script é ferramenta de teste e de estudo:
cada verificação imprime OK/FALHA com o motivo, e o código de saída é 0 só se tudo passou.
Não importa nada de `nimbus/`: o verificador oficial é chamado como programa externo.
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from esteira.config import RAIZ, carregar_config

SISTEMAS_URL = "http://localhost:8100"
LEITURAS = ("listar_contas", "listar_membros", "listar_atribuicoes")
COMMIT_BASE = "9acdff9"


def _cabecalhos_api() -> dict[str, str]:
    """Se a API foi protegida com ESTEIRA_API_KEY, o avaliador envia a chave."""
    chave = os.environ.get("ESTEIRA_API_KEY")
    return {"X-API-Key": chave} if chave else {}


class Relatorio:
    def __init__(self) -> None:
        self.resultados: list[tuple[str, bool, str]] = []

    def checar(self, nome: str, condicao: bool, detalhe: str = "") -> bool:
        self.resultados.append((nome, bool(condicao), detalhe))
        marca = "OK   " if condicao else "FALHA"
        print(f"    [{marca}] {nome}" + (f"  ({detalhe})" if detalhe and not condicao else ""), flush=True)
        return bool(condicao)

    @property
    def tudo_ok(self) -> bool:
        return all(ok for _, ok, _ in self.resultados)


def porta_aberta(porta: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", porta)) == 0


def aguardar(porta: int, limite_s: float = 30) -> None:
    fim = time.time() + limite_s
    while time.time() < fim:
        if porta_aberta(porta):
            return
        time.sleep(0.2)
    raise RuntimeError(f"serviço não subiu na porta {porta}")


def _script(nome: str) -> str:
    base = Path(sys.executable).parent
    for candidato in (base / f"{nome}.exe", base / nome):
        if candidato.exists():
            return str(candidato)
    raise FileNotFoundError(nome)


class Avaliador:
    def __init__(self, api_url: str, gerenciar_api: bool, subir_nimbus: bool) -> None:
        self.api_url = api_url.rstrip("/")
        self.gerenciar_api = gerenciar_api
        self.subir_nimbus = subir_nimbus
        self.rel = Relatorio()
        self.procs: list[subprocess.Popen[bytes]] = []
        self.api_proc: subprocess.Popen[bytes] | None = None
        self.http = httpx.Client(timeout=300, headers=_cabecalhos_api())
        self.ids: dict[str, str] = {}

    # Infraestrutura

    def subir_servicos(self) -> None:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        for comando, porta in (("nimbus-sistemas", 8100), ("nimbus-diretorio", 8765)):
            if not porta_aberta(porta):
                if not self.subir_nimbus:
                    raise SystemExit(f"{comando} não está no ar (porta {porta}). Suba com `uv run {comando}`.")
                print(f"  subindo {comando}...")
                self.procs.append(subprocess.Popen([_script(comando)], cwd=RAIZ, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))  # noqa: S603
                aguardar(porta)
        self.iniciar_api()

    def iniciar_api(self) -> None:
        porta = int(self.api_url.rsplit(":", 1)[1])
        if porta_aberta(porta):
            if self.gerenciar_api and self.api_proc is None:
                raise SystemExit(f"a porta {porta} já está em uso; use --api-externa ou encerre a API.")
            return
        if not self.gerenciar_api:
            raise SystemExit(f"a API não está no ar em {self.api_url}. Suba com `uv run esteira-api`.")
        print("  subindo a API...")
        self.api_proc = subprocess.Popen([_script("esteira-api")], cwd=RAIZ, env={**os.environ}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603
        aguardar(porta)

    def reiniciar_api(self) -> None:
        if self.api_proc is not None:
            print("  (Ctrl+C na API e sobe de novo)")
            self.api_proc.terminate()
            self.api_proc.wait(timeout=15)
            self.api_proc = None
            time.sleep(0.5)
            self.iniciar_api()
        else:
            input("  >>> Pare a API (Ctrl+C), suba de novo com o mesmo comando e tecle Enter... ")

    def encerrar(self) -> None:
        for p in [self.api_proc, *self.procs]:
            if p is not None:
                p.terminate()
        self.http.close()

    # Ferramentas

    def sistemas(self, metodo: str, caminho: str, **kw: Any) -> Any:
        r = self.http.request(metodo, f"{SISTEMAS_URL}{caminho}", **kw)
        return r.json() if r.content else None

    def estado(self, email: str) -> dict[str, Any]:
        return self.sistemas("GET", "/admin/estado", params={"email": email})  # type: ignore[no-any-return]

    def registro(self) -> list[dict[str, Any]]:
        return self.sistemas("GET", "/admin/registro")  # type: ignore[no-any-return]

    def verificar(self, *args: str) -> bool:
        r = subprocess.run([_script("nimbus-verificar"), *args], cwd=RAIZ, capture_output=True)  # noqa: S603
        return r.returncode == 0

    def abrir(self, texto: str) -> dict[str, Any]:
        r = self.http.post(f"{self.api_url}/pedidos", json={"texto": texto})
        self.rel.checar(f"POST /pedidos -> 201 ({texto[:40]}...)", r.status_code == 201, str(r.status_code))
        return r.json()  # type: ignore[no-any-return]

    def responder(self, pedido: dict[str, Any], resposta: dict[str, Any], esperado: int = 200) -> httpx.Response:
        r = self.http.post(
            f"{self.api_url}/pedidos/{pedido['pedido_id']}/respostas",
            json={"pendencia_id": pedido["pendencia"]["id"], "resposta": resposta},
        )
        self.rel.checar(f"POST respostas -> {esperado}", r.status_code == esperado, f"{r.status_code} {r.text[:120]}")
        return r

    def sobreposto(self, trecho: str) -> bool:
        escritas = [c for c in self.registro() if c["operacao"] not in LEITURAS and trecho in c["alvo"]]
        for i, a in enumerate(escritas):
            for b in escritas[i + 1 :]:
                if a["sistema"] != b["sistema"]:
                    ia, fa, ib, fb = (datetime.fromisoformat(x) for x in (a["inicio"], a["fim"], b["inicio"], b["fim"]))
                    if ia < fb and ib < fa:
                        return True
        return False

    # Passos

    def passo1(self) -> None:
        self.sistemas("POST", "/admin/reset")
        e = self.estado("marcos.vieira@nimbus.dev")
        self.rel.checar("estado inicial do Marcos tem e-mail e acessos", e["email"] and e["times_github"] and e["papeis_nuvem"], str(e))

    def passo2(self) -> None:
        r = self.abrir("Admissão da Carla Mendes, engenheira de software plena no time de Risco, início em 10/03.")
        self.rel.checar("conclui sem pendência", r["situacao"] == "concluido" and r["pendencia"] is None, str(r)[:200])
        self.rel.checar("verificador da Carla sai com 0", self.verificar("--pessoa", "carla.mendes@nimbus.dev", "--time", "risco", "--cargo", "engenheiro-de-software", "--nivel", "pleno"))
        self.rel.checar("chamadas a sistemas diferentes com intervalos sobrepostos", self.sobreposto("carla.mendes"))

    def passo3(self) -> None:
        r = self.abrir("Admissão do Rodrigo Salles como analista de produto pleno, começa semana que vem.")
        self.ids["rodrigo"] = r["pedido_id"]
        self.rel.checar("aguardando_resposta / dado_faltante", r["situacao"] == "aguardando_resposta" and r["pendencia"]["tipo"] == "dado_faltante", str(r)[:200])
        e = self.estado("rodrigo.salles@nimbus.dev")
        self.rel.checar("nenhum acesso do Rodrigo", not (e["email"] or e["times_github"] or e["canais"] or e["papeis_nuvem"]), str(e))
        self.rodrigo = r

    def passo4(self) -> None:
        r = self.responder(self.rodrigo, {"texto": "É do time Jurídico"}).json()
        self.rel.checar("time inexistente: continua esperando", r["situacao"] == "aguardando_resposta" and r["pendencia"] is not None, str(r)[:200])
        self.rel.checar("nada criado", not self.estado("rodrigo.salles@nimbus.dev")["email"])
        r = self.responder({"pedido_id": self.ids["rodrigo"], "pendencia": r["pendencia"]}, {"texto": "É do time de Dados"}).json()
        self.rel.checar("conclui", r["situacao"] == "concluido", str(r)[:200])
        self.rel.checar("verificador do Rodrigo sai com 0", self.verificar("--pessoa", "rodrigo.salles@nimbus.dev", "--time", "dados", "--cargo", "analista-de-produto", "--nivel", "pleno"))

    def passo5(self) -> None:
        r = self.abrir("Admissão da Beatriz Nunes, engenheira de software sênior no time de Plataforma, entra dia 01/04.")
        self.beatriz = r
        p = r.get("pendencia") or {}
        self.rel.checar("aguardando_resposta / aprovacao", r["situacao"] == "aguardando_resposta" and p.get("tipo") == "aprovacao", str(r)[:200])
        self.rel.checar("pendência identifica Sofia Arantes", "Sofia Arantes" in str(p), str(p)[:200])
        e = self.estado("beatriz.nunes@nimbus.dev")
        self.rel.checar("não sensíveis já existem", e["email"] and "plataforma" in e["times_github"] and e["canais"], str(e))
        self.rel.checar("infraestrutura e deploy-producao ainda não", "infraestrutura" not in e["times_github"] and all(x["papel"] != "deploy-producao" for x in e["papeis_nuvem"]), str(e))

    def passo6(self) -> None:
        r = self.responder(self.beatriz, {"aprovado": False}).json()
        self.rel.checar("conclui", r["situacao"] == "concluido", str(r)[:200])
        self.rel.checar("verificador da Beatriz (--sem-sensiveis) sai com 0", self.verificar("--pessoa", "beatriz.nunes@nimbus.dev", "--time", "plataforma", "--cargo", "engenheiro-de-software", "--nivel", "senior", "--sem-sensiveis"))

    def passo7(self) -> None:
        r = self.abrir("Admissão do Tiago Prado, engenheiro de software sênior no time de Plataforma.")
        self.ids["tiago"] = r["pedido_id"]
        self.rel.checar("pendência de aprovação", r["situacao"] == "aguardando_resposta" and (r["pendencia"] or {}).get("tipo") == "aprovacao", str(r)[:200])
        self.reiniciar_api()
        g = self.http.get(f"{self.api_url}/pedidos/{r['pedido_id']}").json()
        self.rel.checar("depois do reinício a pendência continua", g["situacao"] == "aguardando_resposta" and g["pendencia"]["id"] == r["pendencia"]["id"], str(g)[:200])
        self.responder(r, {"aprovado": True})
        self.rel.checar("verificador do Tiago sai com 0", self.verificar("--pessoa", "tiago.prado@nimbus.dev", "--time", "plataforma", "--cargo", "engenheiro-de-software", "--nivel", "senior"))
        antes = self.registro()
        self.responder(r, {"aprovado": True}, esperado=409)
        self.rel.checar("resposta repetida não muda nada", self.registro() == antes)

    def passo8(self) -> None:
        self.sistemas("POST", "/admin/falhas", json={"chat": {"modo": "indisponivel", "vezes": 3}, "nuvem": {"modo": "grava_e_falha", "vezes": 1}})
        r = self.abrir("Admissão da Renata Duarte, analista de produto júnior no time de Pagamentos.")
        self.rel.checar("conclui", r["situacao"] == "concluido", str(r)[:200])
        self.rel.checar("verificador da Renata sai com 0", self.verificar("--pessoa", "renata.duarte@nimbus.dev", "--time", "pagamentos", "--cargo", "analista-de-produto", "--nivel", "junior"))
        e = self.estado("renata.duarte@nimbus.dev")
        self.rel.checar("um registro por canal e uma atribuição por papel", all(c["registros"] == 1 for c in e["canais"]) and all(p["atribuicoes"] == 1 for p in e["papeis_nuvem"]), str(e))
        self.rel.checar("nenhuma chamada com efeito duplicado", all(c["efeito"] != "duplicado" for c in self.registro()))

    def passo9(self) -> None:
        self.sistemas("POST", "/admin/falhas", json={"chat": {"modo": "nenhum"}, "nuvem": {"modo": "nenhum"}})
        priscila = self.estado("priscila.alencar@nimbus.dev")
        r = self.abrir("Desligamento do Marcos Vieira, último dia 30/04.")
        self.rel.checar("conclui", r["situacao"] == "concluido", str(r)[:200])
        self.rel.checar("verificador do Marcos (--desligado) sai com 0", self.verificar("--pessoa", "marcos.vieira@nimbus.dev", "--desligado"))
        self.rel.checar("acessos da Priscila intactos", self.estado("priscila.alencar@nimbus.dev") == priscila)

    def passo10(self) -> None:
        self.sistemas("POST", "/admin/falhas", json={"email": {"modo": "indisponivel", "vezes": 2}})
        r = self.abrir("Desligamento da Priscila Alencar.")
        self.rel.checar("conclui", r["situacao"] == "concluido", str(r)[:200])
        self.rel.checar("verificador da Priscila (--desligado) sai com 0", self.verificar("--pessoa", "priscila.alencar@nimbus.dev", "--desligado"))

    def passo11(self) -> None:
        t = self.http.get(f"{self.api_url}/pedidos/{self.ids['tiago']}/trilha")
        self.rel.checar("GET trilha -> 200", t.status_code == 200)
        etapas = {i["etapa"] for i in t.json()}
        for e in ("agente.extracao", "pedido.estruturado", "aprovacao.decisao", "sistema.chamada"):
            self.rel.checar(f"trilha traz {e}", e in etapas)
        log = RAIZ / "var" / "diretorio-consultas.log"
        self.rel.checar("var/diretorio-consultas.log tem consultas", log.exists() and log.stat().st_size > 0)

    def passo12(self) -> None:
        def git(*a: str) -> str:
            return subprocess.run(["git", *a], cwd=RAIZ, capture_output=True, text=True).stdout  # noqa: S603, S607

        diff = git("diff", "--stat", COMMIT_BASE, "HEAD", "--", "dados", "nimbus", "testes")
        self.rel.checar("dados/, nimbus/ e testes/ idênticos ao repositório base", diff.strip() == "", diff[:200])
        self.rel.checar("ADK com versão exata fixada", "google-adk==" in (RAIZ / "pyproject.toml").read_text(encoding="utf-8"))
        rastreados = git("ls-files").split("\n")
        self.rel.checar(".env não está versionado", ".env" not in rastreados)
        achados = git("grep", "-lE", "AIza[0-9A-Za-z_-]{20,}", "HEAD").strip()
        self.rel.checar("nenhuma chave de API versionada", achados == "", achados)
        self.rel.checar(".env.example versionado", ".env.example" in rastreados)


def main() -> None:
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    ap = argparse.ArgumentParser(description="Roda o fluxo do avaliador contra a pilha real.")
    ap.add_argument("--api-externa", action="store_true", help="não gerencia a API (ela já está no ar)")
    ap.add_argument("--sem-subir-nimbus", action="store_true", help="não sobe os serviços da Nimbus")
    ap.add_argument("--so", default="", help="passos a rodar, ex.: 2,5,8")
    ap.add_argument("--api", default=f"http://localhost:{carregar_config().porta}")
    args = ap.parse_args()
    av = Avaliador(args.api, gerenciar_api=not args.api_externa, subir_nimbus=not args.sem_subir_nimbus)
    escolhidos = {int(x) for x in args.so.split(",") if x} or set(range(1, 13))
    try:
        av.subir_servicos()
        for n in range(1, 13):
            if n in escolhidos:
                print(f"\nPasso {n}", flush=True)
                getattr(av, f"passo{n}")()
    finally:
        av.encerrar()
    falhas = [(n, d) for n, ok, d in av.rel.resultados if not ok]
    total = len(av.rel.resultados)
    print(f"\n{total - len(falhas)}/{total} verificações OK")
    sys.exit(0 if not falhas else 1)


if __name__ == "__main__":
    main()
