"""Aba Investimentos: valores separados das contas; só os de resgate imediato entram no disponível."""

from finana.db import conectar
from finana.services import investimentos
from finana.services.relatorio import visao_geral

from .test_etapa1 import c, um  # noqa: F401  (fixture e helper)


def _novo(c, **extra):  # noqa: F811
    dados = dict(
        name='CDB', institution='Inter', kind='renda_fixa', amount='1.500,50', date='2026-11-30', liquidity='diaria'
    )
    dados.update(extra)
    return c.post('/investimentos', data=dados, follow_redirects=True)


def test_cadastrar_aparece_na_tela_e_nao_mexe_nas_contas(c):  # noqa: F811
    r = _novo(c)
    html = r.get_data(as_text=True)
    assert 'CDB' in html and 'R$ 1.500,50' in html
    assert um('SELECT balance FROM accounts WHERE id = 1') == 1000


def test_disponivel_soma_so_o_resgate_imediato(c):  # noqa: F811
    _novo(c)
    _novo(c, name='LCI', liquidity='vencimento', amount='800', maturity_date='2027-12-07')
    with conectar() as conn:
        v = visao_geral(conn, '2026-11')
    assert v['saldo'] == 1000
    assert v['investido'] == 2300.5
    assert v['investido_liquido'] == 1500.5
    assert v['disponivel'] == 2500.5


def test_atualizar_valor_e_encerrar(c):  # noqa: F811
    _novo(c)
    iid = um('SELECT id FROM investments')
    c.post(f'/investimentos/{iid}/valor', data=dict(amount='1.600', date='2026-12-15'))
    assert um('SELECT amount FROM investments WHERE id = ?', iid) == 1600
    assert um('SELECT balance_date FROM investments WHERE id = ?', iid) == '2026-12-15'
    c.post(f'/investimentos/{iid}/encerrar')
    assert um('SELECT is_active FROM investments WHERE id = ?', iid) == 0
    with conectar() as conn:
        assert investimentos.totais(conn) == {'total': 0, 'liquido': 0}


def test_vencimento_antes_da_data_e_recusado(c):  # noqa: F811
    r = _novo(c, maturity_date='2026-01-01')
    assert 'vencimento' in r.get_data(as_text=True)
    assert um('SELECT COUNT(*) FROM investments') == 0


def test_visao_geral_mostra_investimentos(c):  # noqa: F811
    _novo(c)
    html = c.get('/').get_data(as_text=True)
    assert 'Investimentos' in html and 'R$ 1.500,50' in html
