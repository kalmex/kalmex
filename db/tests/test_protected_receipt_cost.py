"""Protected expense replay, refusal and rounding at the retained database writer."""
import uuid
from decimal import Decimal

import psycopg
import pytest
from psycopg.types.json import Jsonb


def seed(conn, workspace, cost):
    job, operation = uuid.uuid4(), uuid.uuid4()
    conn.execute("insert into kalmex_jobs (id,user_id,kind,request,status) values "
                 "(%s,%s,'specialist_assignment','Receipt test','completed')", (job, workspace))
    receipt = None if cost is None else Jsonb({
        'operation_id': str(operation), 'receipt_id': str(uuid.uuid4()), 'category': 'text',
        'model': 'sample', 'usage': {}, 'estimated_cost_usd': cost,
    })
    conn.execute("insert into kalmex_work_spend (id,user_id,work_id,job_id,period,provider,estimate,measured,"
                 "settlement_receipt) values (%s,%s,%s,%s,date_trunc('month',now())::date,'openai',1,%s,%s)",
                 (operation, workspace, uuid.uuid4(), job, cost, receipt))
    return operation


def record(conn, workspace, operation):
    return conn.execute('select kalmex_private.record_kalmex_work_receipt_expense(%s,%s)',
                        (workspace, operation)).fetchone()[0]


@pytest.mark.parametrize('cost,expected', [('0.00000050', '0.000001'), ('0.00000250', '0.000003'),
                                           ('0.00000249', '0.000002')])
def test_receipt_is_rounded_once_and_replayed(app_stack, cost, expected):
    _, ws = app_stack.owner_with_workspace('Receipt rounding')
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        op = seed(conn, ws, cost)
        assert record(conn, ws, op) == {'outcome': 'recorded', 'replay': False}
        assert record(conn, ws, op) == {'outcome': 'recorded', 'replay': True}
        assert conn.execute('select amount_usd from expenses where id=%s', (op,)).fetchall() == [(Decimal(expected),)]
        conn.execute('update expenses set amount_usd=7 where id=%s', (op,))
        assert record(conn, ws, op)['outcome'] == 'expense_conflict'
        assert conn.execute('select amount_usd from expenses where id=%s', (op,)).fetchall() == [(Decimal(7),)]


def test_pending_and_invalid_costs_never_write_an_expense(app_stack):
    _, ws = app_stack.owner_with_workspace('Receipt refused')
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        op = seed(conn, ws, None)
        assert record(conn, ws, op)['outcome'] == 'pending'
        for cost in ('NaN', 'Infinity', '-1'):
            with pytest.raises(psycopg.DataError if cost == 'Infinity' else psycopg.IntegrityError), conn.transaction():
                seed(conn, ws, cost)
        assert conn.execute('select amount_usd from expenses where user_id=%s', (ws,)).fetchall() == []


def test_writer_failure_cannot_create_a_fallback_expense(app_stack):
    _, ws = app_stack.owner_with_workspace('Unavailable receipt writer')
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as conn:
        op = seed(conn, ws, '0.25')
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction), conn.transaction():
            conn.execute('set transaction read only')
            record(conn, ws, op)
        assert conn.execute('select id from expenses where user_id=%s', (ws,)).fetchall() == []
        assert record(conn, ws, op) == {'outcome': 'recorded', 'replay': False}
