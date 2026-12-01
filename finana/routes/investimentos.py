from flask import Blueprint, flash, redirect, render_template, request, url_for

from finana.db import conectar
from finana.services import indices
from finana.services import investimentos as svc
from finana.utils import (
    ErroNegocio,
    agora,
    data_valida,
    dinheiro,
    quantidade_opcional,
    taxa_opcional,
    texto_obrigatorio,
)

bp = Blueprint('investimentos', __name__)


def _data(valor):
    return (data_valida(valor) or agora()).strftime('%Y-%m-%d')


@bp.route('/investimentos', methods=['GET', 'POST'])
def index():
    if request.method == 'POST':
        f = request.form
        try:
            vencimento = data_valida(f.get('maturity_date'))
            with conectar() as conn:
                svc.criar(
                    conn,
                    texto_obrigatorio(f.get('name'), 'o nome do investimento'),
                    texto_obrigatorio(f.get('institution'), 'a instituição'),
                    f.get('kind'),
                    dinheiro(f.get('amount'), 'Valor'),
                    _data(f.get('date')),
                    f.get('liquidity'),
                    vencimento.strftime('%Y-%m-%d') if vencimento else None,
                    f.get('index_kind') or 'manual',
                    taxa_opcional(f.get('index_rate')),
                    f.get('bond_type'),
                    quantidade_opcional(f.get('bond_quantity')),
                )
            indices.atualizar_em_segundo_plano()
        except ErroNegocio as e:
            flash(str(e), 'erro')
        return redirect(url_for('investimentos.index'))

    indices.atualizar_em_segundo_plano()
    with conectar() as conn:
        grupos = svc.listar(conn)
        totais = svc.totais(conn)
    return render_template(
        'investimentos.html',
        grupos=grupos,
        totais=totais,
        tipos=svc.TIPOS,
        liquidez=svc.LIQUIDEZ,
        indices=svc.INDICES,
        titulos=svc.TITULOS_TESOURO,
        hoje=agora().strftime('%Y-%m-%d'),
    )


@bp.route('/investimentos/<int:id>/valor', methods=['POST'])
def atualizar(id):
    try:
        with conectar() as conn:
            svc.atualizar_valor(
                conn, id, dinheiro(request.form.get('amount'), 'Valor'), _data(request.form.get('date'))
            )
    except ErroNegocio as e:
        flash(str(e), 'erro')
    return redirect(url_for('investimentos.index'))


@bp.route('/investimentos/<int:id>/indice', methods=['POST'])
def indice(id):
    try:
        with conectar() as conn:
            f = request.form
            svc.definir_indice(
                conn,
                id,
                f.get('index_kind') or 'manual',
                taxa_opcional(f.get('index_rate')),
                f.get('bond_type'),
                quantidade_opcional(f.get('bond_quantity')),
            )
        indices.atualizar_em_segundo_plano()
    except ErroNegocio as e:
        flash(str(e), 'erro')
    return redirect(url_for('investimentos.index'))


@bp.route('/investimentos/<int:id>/encerrar', methods=['POST'])
def encerrar(id):
    with conectar() as conn:
        svc.encerrar(conn, id)
    return redirect(url_for('investimentos.index'))
