# =============================================================
# services/despesas_fixas.py - cadastrar, pagar, desfazer e excluir despesas fixas
# Mensais: têm dia de vencimento, recebem baixa e entram nas obrigações do mês.
# Não mensais (is_monthly = 0): só registro, com o valor aproximado de cada compra e a frequência
# (ex: "a cada 6 meses"). Não têm vencimento nem baixa e não entram nas obrigações: a compra é lançada à mão.
# =============================================================

from finana.services.pagamentos import desfazer, pagar_via
from finana.utils import ErroNegocio


def criar(conn, descricao, valor, mensal, dia_vencimento, categoria_id, frequencia=None):
    """Cadastra a despesa. Não mensal ignora o dia de vencimento (fica 0). Retorna o id."""
    if valor <= 0:
        raise ErroNegocio('Informe um valor maior que zero.')
    frequencia = (frequencia or '').strip()[:60] or None
    if mensal:
        dia, frequencia = dia_vencimento, None
    else:
        dia = 0
    return conn.execute(
        'INSERT INTO fixed_expenses (description, amount, due_day, category_id, is_monthly, frequency) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        (descricao, round(valor, 2), dia, categoria_id, 1 if mensal else 0, frequencia),
    ).lastrowid


def atualizar_nao_mensal(conn, despesa_id, valor, frequencia):
    """Novo valor aproximado e frequência de uma despesa não mensal."""
    if valor <= 0:
        raise ErroNegocio('Informe um valor maior que zero.')
    feito = conn.execute(
        'UPDATE fixed_expenses SET amount = ?, frequency = ? WHERE id = ? AND is_monthly = 0',
        (round(valor, 2), (frequencia or '').strip()[:60] or None, despesa_id),
    ).rowcount
    if not feito:
        raise ErroNegocio('Despesa não encontrada.')


def pagamento_do_mes(conn, despesa_id, mes):
    return conn.execute(
        'SELECT * FROM fixed_expense_payments WHERE fixed_expense_id = ? AND competence_month = ?', (despesa_id, mes)
    ).fetchone()


def pagar(conn, despesa_id, mes, data_pagamento, via, conta_id=None, cartao_id=None):
    """Dá baixa na despesa do mês pela conta ou pelo cartão. data_pagamento é um datetime."""
    despesa = conn.execute('SELECT * FROM fixed_expenses WHERE id = ?', (despesa_id,)).fetchone()
    if not despesa:
        raise ErroNegocio('Despesa não encontrada.')
    if not despesa['is_monthly']:
        raise ErroNegocio('Despesa não mensal não recebe baixa: lance a compra em Lançamentos ou no cartão.')
    if pagamento_do_mes(conn, despesa_id, mes):
        raise ErroNegocio(f'{despesa["description"]} já está paga neste mês.')

    descricao = (
        f'{despesa["description"]} (Mês: {mes})'
        if via == 'conta'
        else f'Despesa Fixa: {despesa["description"]} (Mês: {mes})'
    )
    transacao_id, compra_id = pagar_via(
        conn,
        descricao,
        despesa['amount'],
        data_pagamento,
        via,
        conta_id,
        cartao_id,
        despesa['category_id'],
        mes_referencia=mes,
    )
    conn.execute(
        """
        INSERT INTO fixed_expense_payments (fixed_expense_id, competence_month, paid_date, amount, transaction_id, purchase_id)
        VALUES (?, ?, ?, ?, ?, ?)
    """,
        (despesa_id, mes, data_pagamento.strftime('%Y-%m-%d'), despesa['amount'], transacao_id, compra_id),
    )


def estornar(conn, despesa_id, mes):
    """Desfaz o pagamento do mês. Retorna False se a compra já estava numa fatura paga
    (aí ela fica no cartão, só o pagamento é desmarcado)."""
    pagamento = pagamento_do_mes(conn, despesa_id, mes)
    if not pagamento:
        return True
    tudo_revertido = desfazer(conn, pagamento['transaction_id'], pagamento['purchase_id'])
    conn.execute('DELETE FROM fixed_expense_payments WHERE id = ?', (pagamento['id'],))
    return tudo_revertido


def excluir(conn, despesa_id):
    """Remove a despesa fixa. Lançamentos e compras já feitos continuam (o dinheiro saiu de verdade)."""
    conn.execute('DELETE FROM fixed_expense_payments WHERE fixed_expense_id = ?', (despesa_id,))
    conn.execute('DELETE FROM fixed_expenses WHERE id = ?', (despesa_id,))
