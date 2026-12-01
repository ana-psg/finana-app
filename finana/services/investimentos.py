# =============================================================
# services/investimentos.py - investimentos separados das contas (CDB, LCI, Tesouro...)
# O valor digitado (amount em balance_date) é a base. Se o investimento tem índice (CDI, Selic, IPCA +
# taxa, prefixado), o app estima quanto ele vale hoje com os índices do Banco Central (services/indices.py).
# A estimativa é bruta (antes de IR e taxas); atualizar o valor à mão corrige a base.
# Os de resgate imediato (liquidez diária) entram no "Disponível Real" da Visão Geral; os travados, não.
# =============================================================

from datetime import date

from finana.services import indices
from finana.utils import ErroNegocio, agora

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
INDICES = {
    'manual': 'Sem índice (atualizo à mão)',
    'cdi': '% do CDI',
    'selic': '% da Selic',
    'selic_mais': 'Selic + taxa ao ano',
    'ipca': 'IPCA + taxa ao ano',
    'prefixado': 'Prefixado (taxa ao ano)',
    'tesouro_mercado': 'Tesouro: preço de mercado',
}
# Nomes exatamente como na tabela de preços do Tesouro Transparente
TITULOS_TESOURO = (
    'Tesouro Selic',
    'Tesouro Prefixado',
    'Tesouro Prefixado com Juros Semestrais',
    'Tesouro IPCA+',
    'Tesouro IPCA+ com Juros Semestrais',
    'Tesouro Renda+ Aposentadoria Extra',
    'Tesouro Educa+',
    'Tesouro IGPM+ com Juros Semestrais',
)


def _num(valor):
    return f'{valor:g}'.replace('.', ',')


def descrever_indice(tipo, taxa, quantidade=None):
    """Texto curto: '100% do CDI', 'IPCA + 6,5% a.a.', '12% a.a.', '0,3 título a preço de mercado'."""
    if tipo == 'tesouro_mercado':
        if not quantidade:
            return ''
        plural = 's' if quantidade >= 2 else ''
        return f'{_num(quantidade)} título{plural} a preço de mercado'
    if tipo == 'manual' or taxa is None:
        return ''
    t = f'{taxa:g}'.replace('.', ',')
    return {
        'cdi': f'{t}% do CDI',
        'selic': f'{t}% da Selic',
        'selic_mais': f'Selic + {t}% a.a.',
        'ipca': f'IPCA + {t}% a.a.',
        'prefixado': f'{t}% a.a.',
    }.get(tipo, '')


def _validar(valor, data, liquidez, vencimento):
    if valor < 0:
        raise ErroNegocio('O valor não pode ser negativo.')
    if liquidez not in LIQUIDEZ:
        raise ErroNegocio('Escolha a liquidez.')
    if vencimento and vencimento < data:
        raise ErroNegocio('O vencimento não pode ser antes da data do valor.')


def _validar_titulo(titulo, quantidade, vencimento):
    if titulo not in TITULOS_TESOURO:
        raise ErroNegocio('Escolha o título do Tesouro.')
    if quantidade is None or not 0 < quantidade <= 100000:
        raise ErroNegocio('Informe a quantidade de títulos (ex: 0,3).')
    if not vencimento:
        raise ErroNegocio('Tesouro a preço de mercado precisa do vencimento do título.')


def _validar_indice(tipo, taxa):
    """Retorna (tipo, taxa) prontos para gravar."""
    if tipo not in INDICES:
        raise ErroNegocio('Escolha o índice.')
    if tipo in ('manual', 'tesouro_mercado'):
        return tipo, None
    if taxa is None:
        raise ErroNegocio('Informe a taxa do índice (ex: 100 para 100% do CDI).')
    if tipo in ('cdi', 'selic') and not 0 < taxa <= 300:
        raise ErroNegocio('A porcentagem do índice precisa estar entre 0 e 300 (100 = 100% do CDI).')
    if tipo in ('ipca', 'prefixado', 'selic_mais') and not -10 <= taxa <= 100:
        raise ErroNegocio('A taxa ao ano precisa estar entre -10 e 100.')
    return tipo, taxa


def criar(
    conn,
    nome,
    instituicao,
    tipo,
    valor,
    data,
    liquidez,
    vencimento=None,
    indice='manual',
    taxa=None,
    titulo=None,
    quantidade=None,
):
    """data e vencimento em 'AAAA-MM-DD' (vencimento opcional). Retorna o id.
    indice 'tesouro_mercado' pede titulo (de TITULOS_TESOURO), quantidade e vencimento."""
    tipo = tipo if tipo in TIPOS else 'outro'
    _validar(valor, data, liquidez, vencimento)
    indice, taxa = _validar_indice(indice, taxa)
    if indice == 'tesouro_mercado':
        _validar_titulo(titulo, quantidade, vencimento)
        indices.pedir_nova_atualizacao(conn)
    else:
        titulo = quantidade = None
    return conn.execute(
        """
        INSERT INTO investments (name, institution, kind, amount, balance_date, liquidity, maturity_date,
                                 index_kind, index_rate, bond_type, bond_quantity)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """,
        (
            nome,
            instituicao,
            tipo,
            round(valor, 2),
            data,
            liquidez,
            vencimento or None,
            indice,
            taxa,
            titulo,
            quantidade,
        ),
    ).lastrowid


def _existe(conn, investimento_id):
    if not conn.execute('SELECT 1 FROM investments WHERE id = ? AND is_active = 1', (investimento_id,)).fetchone():
        raise ErroNegocio('Investimento não encontrado.')


def atualizar_valor(conn, investimento_id, valor, data):
    """Novo valor real (visto no banco), com a data: vira a nova base da estimativa."""
    if valor < 0:
        raise ErroNegocio('O valor não pode ser negativo.')
    _existe(conn, investimento_id)
    conn.execute(
        'UPDATE investments SET amount = ?, balance_date = ? WHERE id = ?', (round(valor, 2), data, investimento_id)
    )


def definir_indice(conn, investimento_id, indice, taxa, titulo=None, quantidade=None):
    """Troca o índice. Leva junto o rendimento já estimado para a base, para o valor não pular."""
    _existe(conn, investimento_id)
    indice, taxa = _validar_indice(indice, taxa)
    item = conn.execute('SELECT * FROM investments WHERE id = ?', (investimento_id,)).fetchone()
    if indice == 'tesouro_mercado':
        _validar_titulo(titulo, quantidade, item['maturity_date'])
        indices.pedir_nova_atualizacao(conn)
    else:
        titulo = quantidade = None
    atual = valor_atual(conn, item)
    if atual['estimado']:
        conn.execute(
            'UPDATE investments SET amount = ?, balance_date = ? WHERE id = ?',
            (atual['valor'], atual['ate'].isoformat(), investimento_id),
        )
    conn.execute(
        'UPDATE investments SET index_kind = ?, index_rate = ?, bond_type = ?, bond_quantity = ? WHERE id = ?',
        (indice, taxa, titulo, quantidade, investimento_id),
    )


def encerrar(conn, investimento_id):
    """Resgatado por inteiro ou cadastrado errado: some da lista, mas não é apagado."""
    conn.execute('UPDATE investments SET is_active = 0 WHERE id = ?', (investimento_id,))


def valor_atual(conn, item, hoje=None):
    """{'valor', 'estimado', 'rendeu', 'ate', 'sem_indice', 'mercado'} do investimento hoje.

    estimado: o valor veio do índice (ou do preço do Tesouro). sem_indice: tem índice, mas os números ainda
    não foram baixados (mostra o valor digitado). Depois do vencimento para de render.
    mercado: 'AAAA-MM-DD' do preço do Tesouro usado (só no índice 'tesouro_mercado').
    """
    hoje = hoje or agora().date()
    base = item['amount']
    tipo = item['index_kind'] or 'manual'
    ate = hoje
    if item['maturity_date']:
        ate = min(ate, date.fromisoformat(item['maturity_date']))
    de = date.fromisoformat(item['balance_date'])
    resultado = {
        'valor': base,
        'estimado': False,
        'rendeu': 0.0,
        'ate': max(de, ate),
        'sem_indice': False,
        'mercado': None,
    }
    if tipo == 'tesouro_mercado':
        preco = indices.preco_tesouro(conn, item['bond_type'], item['maturity_date'], hoje)
        if preco is None:
            resultado['sem_indice'] = True
        elif preco[0] >= item['balance_date']:  # preço mais velho que o valor digitado: fica o digitado
            valor = round(item['bond_quantity'] * preco[1], 2)
            resultado.update(
                valor=valor,
                estimado=True,
                rendeu=round(valor - base, 2),
                ate=date.fromisoformat(preco[0]),
                mercado=preco[0],
            )
        return resultado
    if tipo == 'manual' or ate <= de:
        return resultado
    f = indices.fator(conn, tipo, item['index_rate'], de, ate)
    if f is None:
        resultado['sem_indice'] = True
        return resultado
    valor = round(base * f, 2)
    resultado.update(valor=valor, estimado=True, rendeu=round(valor - base, 2))
    return resultado


def _ativos(conn, hoje=None):
    itens = conn.execute('SELECT * FROM investments WHERE is_active = 1').fetchall()
    lista = []
    for i in itens:
        d = dict(i)
        d.update(valor_atual(conn, i, hoje))
        d['indice_texto'] = descrever_indice(d['index_kind'], d['index_rate'], d['bond_quantity'])
        lista.append(d)
    lista.sort(key=lambda d: (-d['valor'], d['name']))
    return lista


def listar(conn, hoje=None):
    """Investimentos ativos agrupados por tipo: [{'tipo', 'nome', 'total', 'itens'}], na ordem de TIPOS.
    Cada item traz 'valor' (estimado ou digitado), 'estimado', 'rendeu' e 'indice_texto'."""
    itens = _ativos(conn, hoje)
    grupos = []
    for tipo, nome in TIPOS.items():
        do_tipo = [i for i in itens if i['kind'] == tipo]
        if do_tipo:
            grupos.append(
                {'tipo': tipo, 'nome': nome, 'total': round(sum(i['valor'] for i in do_tipo), 2), 'itens': do_tipo}
            )
    return grupos


def totais(conn, hoje=None):
    """Total investido (com o rendimento estimado), quanto dele tem resgate imediato e quanto foi estimado."""
    itens = _ativos(conn, hoje)
    return {
        'total': round(sum(i['valor'] for i in itens), 2),
        'liquido': round(sum(i['valor'] for i in itens if i['liquidity'] == 'diaria'), 2),
        'rendeu': round(sum(i['rendeu'] for i in itens), 2),
    }
