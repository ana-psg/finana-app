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
        assert investimentos.totais(conn) == {'total': 0, 'liquido': 0, 'rendeu': 0}


def test_vencimento_antes_da_data_e_recusado(c):  # noqa: F811
    r = _novo(c, maturity_date='2026-01-01')
    assert 'vencimento' in r.get_data(as_text=True)
    assert um('SELECT COUNT(*) FROM investments') == 0


def test_visao_geral_mostra_investimentos(c):  # noqa: F811
    _novo(c)
    html = c.get('/').get_data(as_text=True)
    assert 'Investimentos' in html and 'R$ 1.500,50' in html


# ---------------------------------------------------------------- rendimento pelo índice

from datetime import date


def _indices(serie, linhas):
    with conectar() as conn:
        conn.executemany(
            'INSERT INTO index_rates (series, date, value) VALUES (?, ?, ?)', [(serie, d, v) for d, v in linhas]
        )


def _valor(hoje):
    with conectar() as conn:
        return investimentos.totais(conn, hoje)


def test_cdi_rende_pelos_dias_uteis_publicados(c):  # noqa: F811
    _novo(c, amount='1.000', date='2026-11-30', index_kind='cdi', index_rate='100')
    _indices('cdi', [('2026-11-30', 0.05), ('2026-12-01', 0.05), ('2026-12-02', 0.05)])
    # 30/11, 01/12 e 02/12 rendem; 03/12 (hoje) ainda não
    assert _valor(date(2026, 12, 3))['total'] == round(1000 * 1.0005**3, 2)


def test_porcentagem_do_cdi_e_dias_sem_publicacao_repetem_a_ultima_taxa(c):  # noqa: F811
    _novo(c, amount='1.000', date='2026-11-30', index_kind='cdi', index_rate='110')
    _indices('cdi', [('2026-11-30', 0.05)])
    # 01/12 a 04/12 (dias de semana) usam a última taxa; sábado e domingo não rendem
    assert _valor(date(2026, 12, 7))['total'] == round(1000 * (1 + 0.0005 * 1.1) ** 5, 2)


def test_sem_indice_baixado_mostra_o_valor_digitado(c):  # noqa: F811
    r = _novo(c, amount='1.000', date='2026-11-30', index_kind='cdi', index_rate='100')
    assert 'índices ainda não baixados' in r.get_data(as_text=True)
    assert _valor(date(2026, 12, 7))['total'] == 1000


def test_prefixado_e_ipca(c):  # noqa: F811
    _novo(c, name='Pre', amount='1.000', date='2026-11-02', index_kind='prefixado', index_rate='12')
    _novo(c, name='IPCA', amount='1.000', date='2026-11-01', index_kind='ipca', index_rate='6', liquidity='vencimento')
    _indices('ipca', [('2026-10-01', 0.3)])
    with conectar() as conn:
        lista = {i['name']: i for g in investimentos.listar(conn, date(2026, 12, 1)) for i in g['itens']}
    # 02/11 a 30/11: 21 dias de semana
    assert lista['Pre']['valor'] == round(1000 * 1.12 ** (21 / 252), 2)
    # novembro inteiro, IPCA de novembro ainda não saiu: usa o de outubro
    assert lista['IPCA']['valor'] == round(1000 * 1.003 * 1.06 ** (21 / 252), 2)
    assert lista['IPCA']['indice_texto'] == 'IPCA + 6% a.a.'


def test_para_de_render_no_vencimento(c):  # noqa: F811
    _novo(c, amount='1.000', date='2026-11-02', index_kind='prefixado', index_rate='12', maturity_date='2026-11-09')
    assert _valor(date(2026, 12, 1))['total'] == round(1000 * 1.12 ** (5 / 252), 2)


def test_trocar_indice_leva_o_rendimento_para_a_base(c):  # noqa: F811
    _novo(c, amount='1.000', date='2026-11-30', index_kind='cdi', index_rate='100')
    _indices('cdi', [('2026-11-30', 0.05)])
    iid = um('SELECT id FROM investments')
    with conectar() as conn:
        investimentos.definir_indice(conn, iid, 'manual', None)
    assert um('SELECT index_kind FROM investments') == 'manual'
    assert um('SELECT amount FROM investments') > 1000


def test_taxa_invalida_e_recusada(c):  # noqa: F811
    r = _novo(c, index_kind='cdi', index_rate='')
    assert 'Informe a taxa' in r.get_data(as_text=True)
    r = _novo(c, index_kind='cdi', index_rate='abc')
    assert 'Taxa inválida' in r.get_data(as_text=True)
    assert um('SELECT COUNT(*) FROM investments') == 0


def test_baixar_indices_guarda_no_banco_e_tolera_falha(c):  # noqa: F811
    from finana.services import indices

    def baixar(codigo, de, ate):
        if codigo == 433:
            raise OSError('sem internet')
        return [('2026-11-30', 0.05)]

    assert indices.atualizar_cache(baixar, hoje=date(2026, 12, 1)) is False
    assert um("SELECT COUNT(*) FROM index_rates WHERE series IN ('cdi', 'selic')") == 2
    assert um("SELECT COUNT(*) FROM settings WHERE key = 'indices_baixados_em'") == 0


def test_selic_mais_taxa(c):  # noqa: F811
    _novo(c, kind='tesouro', amount='1.000', date='2026-11-30', index_kind='selic_mais', index_rate='0,085')
    _indices('selic', [('2026-11-30', 0.05), ('2026-12-01', 0.05)])
    with conectar() as conn:
        item = investimentos.listar(conn, date(2026, 12, 2))[0]['itens'][0]
    assert item['valor'] == round(1000 * 1.0005**2 * 1.00085 ** (2 / 252), 2)
    assert item['indice_texto'] == 'Selic + 0,085% a.a.'


# ---------------------------------------------------------------- Tesouro a preço de mercado


def _tesouro(c, **extra):  # noqa: F811
    dados = dict(
        kind='tesouro',
        name='Pre',
        amount='500',
        date='2026-11-30',
        maturity_date='2031-01-01',
        index_kind='tesouro_mercado',
        bond_type='Tesouro Prefixado',
        bond_quantity='0,5',
    )
    dados.update(extra)
    return _novo(c, **dados)


def _precos(linhas):
    with conectar() as conn:
        conn.executemany('INSERT INTO bond_prices VALUES (?, ?, ?, ?)', linhas)


def test_tesouro_mercado_usa_quantidade_vezes_ultimo_preco(c):  # noqa: F811
    r = _tesouro(c)
    assert 'preço do Tesouro ainda não baixado' in r.get_data(as_text=True)
    _precos(
        [
            ('Tesouro Prefixado', '2031-01-01', '2026-11-30', 1000.0),
            ('Tesouro Prefixado', '2031-01-01', '2026-12-01', 990.0),
            ('Tesouro Prefixado', '2027-01-01', '2026-12-01', 5.0),  # outro vencimento: não conta
        ]
    )
    with conectar() as conn:
        item = investimentos.listar(conn, date(2026, 12, 2))[0]['itens'][0]
    assert item['valor'] == 495.0 and item['rendeu'] == -5.0 and item['mercado'] == '2026-12-01'
    assert item['indice_texto'] == '0,5 título a preço de mercado'
    html = c.get('/investimentos').get_data(as_text=True)
    assert 'preço do Tesouro de' in html and 'mercado' in html


def test_tesouro_mercado_preco_mais_velho_que_o_valor_digitado_fica_o_digitado(c):  # noqa: F811
    _tesouro(c, date='2026-12-02')
    _precos([('Tesouro Prefixado', '2031-01-01', '2026-12-01', 990.0)])
    with conectar() as conn:
        assert investimentos.totais(conn, date(2026, 12, 2))['total'] == 500


def test_tesouro_mercado_exige_titulo_quantidade_e_vencimento(c):  # noqa: F811
    assert 'quantidade de títulos' in _tesouro(c, bond_quantity='').get_data(as_text=True)
    assert 'Quantidade inválida' in _tesouro(c, bond_quantity='abc').get_data(as_text=True)
    assert 'Escolha o título' in _tesouro(c, bond_type='Tesouro Inventado').get_data(as_text=True)
    assert 'precisa do vencimento' in _tesouro(c, maturity_date='').get_data(as_text=True)
    assert um('SELECT COUNT(*) FROM investments') == 0


def test_trocar_para_tesouro_mercado_pede_novo_download(c):  # noqa: F811
    _novo(c, kind='tesouro', maturity_date='2031-01-01')
    iid = um('SELECT id FROM investments')
    with conectar() as conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('indices_baixados_em', '2026-12-01')")
    c.post(
        f'/investimentos/{iid}/indice',
        data=dict(index_kind='tesouro_mercado', bond_type='Tesouro Prefixado', bond_quantity='0,42'),
    )
    assert um('SELECT bond_quantity FROM investments') == 0.42
    assert um("SELECT value FROM settings WHERE key = 'indices_baixados_em'") == ''


def test_baixar_precos_guarda_so_os_titulos_cadastrados(c):  # noqa: F811
    from finana.services import indices

    _tesouro(c)
    pedidos = []

    def baixar_tesouro(titulos, desde):
        pedidos.append(titulos)
        return [('Tesouro Prefixado', '2031-01-01', '2026-11-30', 585.6)]

    indices.atualizar_cache(lambda *a: [], hoje=date(2026, 12, 1), baixar_tesouro=baixar_tesouro)
    assert pedidos == [{('Tesouro Prefixado', '2031-01-01')}]
    assert um('SELECT price FROM bond_prices') == 585.6


def test_ler_csv_do_tesouro(c, monkeypatch):  # noqa: F811
    import io

    from finana.services import indices

    csv = (
        b'Tipo Titulo;Data Vencimento;Data Base;Taxa Compra Manha;Taxa Venda Manha;PU Compra Manha;PU Venda Manha;PU Base Manha\n'
        b'Tesouro Prefixado;01/01/2031;30/11/2026;13,97;14,09;588,41;585,60;585,60\n'
        b'Tesouro Selic;01/03/2029;30/11/2026;0,06;0,07;20380,47;20365,46;20.365,46\n'
        b'Tesouro Prefixado;01/01/2031;01/01/2020;10;10;300;300;300\n'
        b'Tesouro IPCA+;15/05/2035;30/11/2026;7,44;7,56;2617,47;2592,00;2592,00\n'
    )
    monkeypatch.setattr(indices.urllib.request, 'urlopen', lambda *a, **k: io.BytesIO(csv))
    linhas = indices.baixar_precos_tesouro(
        {('Tesouro Prefixado', '2031-01-01'), ('Tesouro Selic', '2029-03-01')}, date(2026, 11, 1)
    )
    assert linhas == [
        ('Tesouro Prefixado', '2031-01-01', '2026-11-30', 585.6),
        ('Tesouro Selic', '2029-03-01', '2026-11-30', 20365.46),
    ]


def test_api_do_banco_central_sem_dado_novo_nao_e_falha(c, monkeypatch):  # noqa: F811
    import urllib.error

    from finana.services import indices

    def sem_dado(*a, **k):
        raise urllib.error.HTTPError('url', 404, 'Not Found', {}, None)

    monkeypatch.setattr(indices.urllib.request, 'urlopen', sem_dado)
    assert indices.baixar_serie(12, date(2026, 12, 1), date(2026, 12, 1)) == []
