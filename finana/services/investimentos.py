# =============================================================
# services/investimentos.py - investimentos separados das contas (CDB, LCI, Tesouro...)
# O valor é atualizado à mão (o app não calcula rendimento). Os de resgate imediato
# (liquidez diária) entram no "Disponível Real" da Visão Geral; os travados, não.
# =============================================================

from finana.utils import ErroNegocio

TIPOS = {
    'renda_fixa': 'Renda fixa',
    'tesouro': 'Tesouro Direto',
    'acoes': 'Ações / FIIs',
    'fundos': 'Fundos',
    'cripto': 'Cripto',
    'outro': 'Outro',
}
LIQUIDEZ = {
    'diaria': 'Resgate imediato',
    'vencimento': 'Só no vencimento',
    'outra': 'Outra / com carência',
}


def _validar(valor, data, liquidez, vencimento):
    if valor < 0:
        raise ErroNegocio('O valor não pode ser negativo.')
    if liquidez not in LIQUIDEZ:
        raise ErroNegocio('Escolha a liquidez.')
    if vencimento and vencimento < data:
        raise ErroNegocio('O vencimento não pode ser antes da data do valor.')


def criar(conn, nome, instituicao, tipo, valor, data, liquidez, vencimento=None):
    """data e vencimento em 'AAAA-MM-DD' (vencimento opcional). Retorna o id."""
    tipo = tipo if tipo in TIPOS else 'outro'
    _validar(valor, data, liquidez, vencimento)
    return conn.execute(
        """
        INSERT INTO investments (name, institution, kind, amount, balance_date, liquidity, maturity_date)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """,
        (nome, instituicao, tipo, round(valor, 2), data, liquidez, vencimento or None),
    ).lastrowid


def atualizar_valor(conn, investimento_id, valor, data):
    """Novo valor atual (rendimento, aporte ou resgate parcial), com a data em que foi visto."""
    if valor < 0:
        raise ErroNegocio('O valor não pode ser negativo.')
    if not conn.execute('SELECT 1 FROM investments WHERE id = ? AND is_active = 1', (investimento_id,)).fetchone():
        raise ErroNegocio('Investimento não encontrado.')
    conn.execute(
        'UPDATE investments SET amount = ?, balance_date = ? WHERE id = ?', (round(valor, 2), data, investimento_id)
    )


def encerrar(conn, investimento_id):
    """Resgatado por inteiro ou cadastrado errado: some da lista, mas não é apagado."""
    conn.execute('UPDATE investments SET is_active = 0 WHERE id = ?', (investimento_id,))


def listar(conn):
    """Investimentos ativos agrupados por tipo: [{'tipo', 'nome', 'total', 'itens'}], na ordem de TIPOS."""
    itens = conn.execute(
        """
        SELECT * FROM investments WHERE is_active = 1
        ORDER BY amount DESC, name
    """
    ).fetchall()
    grupos = []
    for tipo, nome in TIPOS.items():
        do_tipo = [i for i in itens if i['kind'] == tipo]
        if do_tipo:
            grupos.append(
                {'tipo': tipo, 'nome': nome, 'total': round(sum(i['amount'] for i in do_tipo), 2), 'itens': do_tipo}
            )
    return grupos


def totais(conn):
    """Total investido e quanto dele tem resgate imediato."""
    total, liquido = conn.execute(
        """
        SELECT COALESCE(ROUND(SUM(amount), 2), 0),
               COALESCE(ROUND(SUM(CASE WHEN liquidity = 'diaria' THEN amount ELSE 0 END), 2), 0)
        FROM investments WHERE is_active = 1
    """
    ).fetchone()
    return {'total': total, 'liquido': liquido}
