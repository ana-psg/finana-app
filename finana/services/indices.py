# =============================================================
# services/indices.py - CDI, Selic e IPCA do Banco Central, para estimar quanto os investimentos renderam
# Os índices são públicos (API SGS do Banco Central): o app só baixa números, não envia nada seu.
# Ficam guardados na tabela index_rates; sem internet, a conta usa o que já foi baixado.
# Tesouro Direto a preço de mercado: tabela oficial de preços do Tesouro Transparente (tabela bond_prices).
# =============================================================

import json
import logging
import os
import threading
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta

from finana.db import conectar
from finana.services import config
from finana.utils import agora

log = logging.getLogger(__name__)

# série SGS: CDI e Selic em % ao dia (dias úteis); IPCA em % no mês (data = dia 1 do mês)
SERIES = {'cdi': 12, 'selic': 11, 'ipca': 433}
URL = 'https://api.bcb.gov.br/dados/serie/bcdata.sgs.{codigo}/dados?formato=json&dataInicial={de}&dataFinal={ate}'
DIAS_PADRAO = 400  # banco vazio: baixa pouco mais de um ano
CHAVE_ULTIMA = 'indices_baixados_em'

# Preços e taxas do Tesouro Direto (todo o histórico, ~15 MB): só as linhas dos títulos cadastrados são guardadas
URL_TESOURO = (
    'https://www.tesourotransparente.gov.br/ckan/dataset/df56aa42-484a-4a59-8184-7676580c81e3/resource/'
    '796d2059-14e9-44e3-80c9-2d9e30b405c1/download/PrecoTaxaTesouroDireto.csv'
)
DIAS_PRECOS = 30  # guarda só o último mês de preços

_trava = threading.Lock()


def baixar_serie(codigo, de, ate, timeout=20):
    """[(data 'AAAA-MM-DD', valor)] da série entre as datas (date). Erro de rede sobe como exceção."""
    url = URL.format(codigo=codigo, de=de.strftime('%d/%m/%Y'), ate=ate.strftime('%d/%m/%Y'))
    pedido = urllib.request.Request(url, headers={'Accept': 'application/json', 'User-Agent': 'AnaFins'})
    try:
        with urllib.request.urlopen(pedido, timeout=timeout) as resp:
            dados = json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        if e.code == 404:  # a API responde 404 quando ainda não há dado novo no período
            return []
        raise
    return [(datetime.strptime(d['data'], '%d/%m/%Y').strftime('%Y-%m-%d'), float(d['valor'])) for d in dados]


def _data_br(texto):
    return datetime.strptime(texto, '%d/%m/%Y').strftime('%Y-%m-%d')


def baixar_precos_tesouro(titulos, desde, timeout=120):
    """[(tipo, vencimento, data, PU base)] dos títulos pedidos ({(tipo, 'AAAA-MM-DD')}) a partir de `desde`.

    CSV: Tipo Titulo;Data Vencimento;Data Base;Taxa Compra;Taxa Venda;PU Compra;PU Venda;PU Base (vírgula decimal).
    """
    pedido = urllib.request.Request(URL_TESOURO, headers={'User-Agent': 'AnaFins'})
    linhas = []
    with urllib.request.urlopen(pedido, timeout=timeout) as resp:
        for bruta in resp:
            partes = bruta.decode('utf-8', errors='replace').strip().split(';')
            if len(partes) < 8 or partes[0] == 'Tipo Titulo':
                continue
            try:
                chave = (partes[0], _data_br(partes[1]))
                if chave not in titulos:
                    continue
                dia = _data_br(partes[2])
                preco = float(partes[7].replace('.', '').replace(',', '.'))
            except ValueError:
                continue
            if dia >= desde.isoformat() and preco > 0:
                linhas.append((*chave, dia, preco))
    return linhas


def _atualizar_precos_tesouro(baixar_tesouro, hoje):
    """Baixa os preços dos títulos a mercado cadastrados. Retorna False se falhou."""
    with conectar() as conn:
        titulos = {
            (t, v)
            for t, v in conn.execute(
                "SELECT bond_type, maturity_date FROM investments WHERE is_active = 1 AND index_kind = 'tesouro_mercado'"
            ).fetchall()
        }
    if not titulos:
        return True
    try:
        linhas = baixar_tesouro(titulos, hoje - timedelta(days=DIAS_PRECOS))
    except Exception as e:
        log.warning('Não consegui baixar os preços do Tesouro: %s', e)
        return False
    with conectar() as conn:
        conn.executemany(
            'INSERT OR REPLACE INTO bond_prices (bond_type, maturity_date, date, price) VALUES (?, ?, ?, ?)', linhas
        )
        conn.execute('DELETE FROM bond_prices WHERE date < ?', ((hoje - timedelta(days=DIAS_PRECOS)).isoformat(),))
    return True


def preco_tesouro(conn, tipo, vencimento, ate):
    """(data 'AAAA-MM-DD', PU) mais recente até `ate` (date), ou None."""
    return conn.execute(
        'SELECT date, price FROM bond_prices WHERE bond_type = ? AND maturity_date = ? AND date <= ? '
        'ORDER BY date DESC LIMIT 1',
        (tipo, vencimento, ate.isoformat()),
    ).fetchone()


def pedir_nova_atualizacao(conn):
    """Título novo cadastrado: na próxima tela, baixa de novo (mesmo que já tenha baixado hoje)."""
    config.definir(conn, CHAVE_ULTIMA, '')


def atualizar_cache(baixar=baixar_serie, hoje=None, baixar_tesouro=baixar_precos_tesouro):
    """Baixa o que falta de cada série desde a última data guardada e os preços do Tesouro.
    Retorna True se tudo veio."""
    hoje = hoje or agora().date()
    precos_ok = _atualizar_precos_tesouro(baixar_tesouro, hoje)
    with conectar() as conn:
        ultimas = dict(conn.execute('SELECT series, MAX(date) FROM index_rates GROUP BY series').fetchall())
        mais_antiga = conn.execute(
            "SELECT MIN(balance_date) FROM investments WHERE is_active = 1 AND index_kind != 'manual'"
        ).fetchone()[0]
    inicio_padrao = hoje - timedelta(days=DIAS_PADRAO)
    if mais_antiga:
        inicio_padrao = min(inicio_padrao, date.fromisoformat(mais_antiga) - timedelta(days=40))

    novos, tudo_certo = {}, True
    for serie, codigo in SERIES.items():
        de = date.fromisoformat(ultimas[serie]) + timedelta(days=1) if serie in ultimas else inicio_padrao
        if de > hoje:
            continue
        try:
            novos[serie] = baixar(codigo, de, hoje)  # rede fora da transação: não segura o banco
        except Exception as e:  # sem internet ou API fora do ar: tenta de novo em outra hora
            log.warning('Não consegui baixar o índice %s: %s', serie, e)
            tudo_certo = False

    with conectar() as conn:
        for serie, linhas in novos.items():
            conn.executemany(
                'INSERT OR REPLACE INTO index_rates (series, date, value) VALUES (?, ?, ?)',
                [(serie, d, v) for d, v in linhas],
            )
        tudo_certo = tudo_certo and precos_ok
        if tudo_certo:
            config.definir(conn, CHAVE_ULTIMA, hoje.isoformat())
    return tudo_certo


def atualizar_em_segundo_plano():
    """Uma vez por dia, baixa os índices numa thread (a tela não espera a internet)."""
    if os.environ.get('ANAFINS_SEM_INTERNET'):
        return
    with conectar() as conn:
        if config.obter(conn, CHAVE_ULTIMA) == agora().date().isoformat():
            return
    if not _trava.acquire(blocking=False):
        return  # já tem uma atualização rodando

    def rodar():
        try:
            atualizar_cache()
        except Exception:
            log.exception('Falha ao atualizar os índices')
        finally:
            _trava.release()

    threading.Thread(target=rodar, daemon=True).start()


# ---------------------------------------------------------------- cálculo


def _dias_uteis_estimados(de, ate):
    """Dias de semana entre de (inclusive) e ate (exclusive). Feriados não entram: é estimativa."""
    return sum(1 for i in range((ate - de).days) if (de + timedelta(days=i)).weekday() < 5)


def _diarias(conn, serie, de, ate):
    """Taxas diárias (% ao dia) de cada dia útil em [de, ate). Dias ainda não publicados repetem a última taxa."""
    linhas = conn.execute(
        'SELECT date, value FROM index_rates WHERE series = ? AND date >= ? AND date < ? ORDER BY date',
        (serie, de.isoformat(), ate.isoformat()),
    ).fetchall()
    ultima = conn.execute(
        'SELECT date, value FROM index_rates WHERE series = ? AND date < ? ORDER BY date DESC LIMIT 1',
        (serie, ate.isoformat()),
    ).fetchone()
    if not ultima:
        return None
    taxas = [v for _, v in linhas]
    depois = max(de, date.fromisoformat(ultima[0]) + timedelta(days=1))
    if depois < ate:
        taxas += [ultima[1]] * _dias_uteis_estimados(depois, ate)
    return taxas


def _dias_uteis(conn, de, ate):
    """Dias úteis em [de, ate): os do CDI publicado (já sem feriados) e, depois dele, dias de semana."""
    taxas = _diarias(conn, 'cdi', de, ate)
    return len(taxas) if taxas is not None else _dias_uteis_estimados(de, ate)


def _fator_ipca(conn, de, ate):
    """IPCA de cada mês distribuído pelos dias corridos. Mês ainda sem IPCA usa o último publicado."""
    meses = dict(conn.execute("SELECT substr(date, 1, 7), value FROM index_rates WHERE series = 'ipca'").fetchall())
    if not meses:
        return None
    fator, dia = 1.0, de
    while dia < ate:
        mes = dia.strftime('%Y-%m')
        proximo_mes = (dia.replace(day=28) + timedelta(days=4)).replace(day=1)
        dias_no_mes = (proximo_mes - dia.replace(day=1)).days
        fim = min(ate, proximo_mes)
        taxa = meses.get(mes)
        if taxa is None:
            anteriores = [m for m in meses if m < mes]
            taxa = meses[max(anteriores)] if anteriores else meses[min(meses)]
        fator *= (1 + taxa / 100) ** ((fim - dia).days / dias_no_mes)
        dia = fim
    return fator


def fator(conn, tipo, taxa, de, ate):
    """Quanto o valor de `de` cresce até `ate` (date). None se ainda não há índice baixado.

    cdi / selic: taxa = % do índice (100 = 100% do CDI)
    selic_mais:  taxa = % ao ano somado à Selic (Tesouro Selic: Selic + 0,085 -> 0,085)
    ipca:        taxa = % ao ano somado ao IPCA (IPCA + 6 -> 6)
    prefixado:   taxa = % ao ano
    """
    if ate <= de or taxa is None:
        return 1.0
    if tipo in ('cdi', 'selic'):
        diarias = _diarias(conn, tipo, de, ate)
        if diarias is None:
            return None
        resultado = 1.0
        for d in diarias:
            resultado *= 1 + d / 100 * taxa / 100
        return resultado
    if tipo == 'selic_mais':
        diarias = _diarias(conn, 'selic', de, ate)
        if diarias is None:
            return None
        resultado = (1 + taxa / 100) ** (len(diarias) / 252)
        for d in diarias:
            resultado *= 1 + d / 100
        return resultado
    if tipo == 'prefixado':
        return (1 + taxa / 100) ** (_dias_uteis(conn, de, ate) / 252)
    if tipo == 'ipca':
        ipca = _fator_ipca(conn, de, ate)
        if ipca is None:
            return None
        return ipca * (1 + taxa / 100) ** (_dias_uteis(conn, de, ate) / 252)
    return 1.0
