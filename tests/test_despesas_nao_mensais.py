"""Despesas não mensais: só registro (valor aproximado e frequência), sem vencimento, baixa nem obrigação."""

from finana.db import conectar
from finana.services.relatorio import visao_geral

from .test_etapa1 import c, um  # noqa: F401  (fixture e helper)


def _nova(c, **extra):  # noqa: F811
    dados = dict(description='Luz', amount='100', due_day='10', category_id='')
    dados.update(extra)
    return c.post('/despesas_fixas', data=dados, follow_redirects=True)


def _nao_mensal(c, **extra):  # noqa: F811
    dados = dict(
        description='Filtro de água', amount='90', recorrencia='nao_mensal', frequency='a cada 6 meses', due_day=''
    )
    dados.update(extra)
    return _nova(c, **dados)


def test_mensais_em_cima_e_nao_mensais_embaixo(c):  # noqa: F811
    _nova(c)
    html = _nao_mensal(c).get_data(as_text=True)
    assert html.index('Mensais:') < html.index('Luz') < html.index('Não mensais:') < html.index('Filtro de água')
    assert '~R$ 90,00' in html and 'a cada 6 meses' in html
    assert um("SELECT due_day FROM fixed_expenses WHERE description = 'Filtro de água'") == 0
    assert um("SELECT is_monthly FROM fixed_expenses WHERE description = 'Luz'") == 1


def test_nao_mensal_nao_entra_nas_obrigacoes_nem_no_relatorio(c):  # noqa: F811
    _nova(c)
    _nao_mensal(c)
    with conectar() as conn:
        v = visao_geral(conn, '2026-12')
    assert v['despesas_fixas'] == 100
    html = c.get('/relatorio_mensal?mes=2026-12').get_data(as_text=True)
    assert 'Filtro de água' not in html


def test_nao_mensal_nao_recebe_baixa(c):  # noqa: F811
    _nao_mensal(c)
    fid = um('SELECT id FROM fixed_expenses')
    r = c.post(
        f'/pagar_despesa_fixa/{fid}',
        data=dict(competence_month='2026-12', pagamento_tipo='conta', conta_id='1', paid_date='2026-12-01'),
        follow_redirects=True,
    )
    assert 'não recebe baixa' in r.get_data(as_text=True)
    assert um('SELECT COUNT(*) FROM fixed_expense_payments') == 0
    assert um('SELECT balance FROM accounts WHERE id = 1') == 1000


def test_editar_valor_e_frequencia(c):  # noqa: F811
    _nao_mensal(c)
    fid = um('SELECT id FROM fixed_expenses')
    c.post(f'/despesa_nao_mensal/{fid}', data=dict(amount='185,50', frequency='a cada 2 meses'))
    assert um('SELECT amount FROM fixed_expenses') == 185.5
    assert um('SELECT frequency FROM fixed_expenses') == 'a cada 2 meses'


def test_mensal_ignora_frequencia_e_valor_zero_e_recusado(c):  # noqa: F811
    _nova(c, frequency='a cada 6 meses')
    assert um('SELECT frequency FROM fixed_expenses') is None
    r = _nao_mensal(c, amount='0')
    assert 'maior que zero' in r.get_data(as_text=True)
    assert um('SELECT COUNT(*) FROM fixed_expenses') == 1
