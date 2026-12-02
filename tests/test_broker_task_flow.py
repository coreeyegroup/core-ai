"""Disposable PostgreSQL broker tests using only a simulated provider."""
import base64
import json
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException

from core_ai import db, external_connections as broker


@pytest.fixture
def simulated_broker(monkeypatch):
    database = os.getenv('CORE_AI_TEST_BROKER_DB')
    if not database:
        pytest.skip('Requires a disposable PostgreSQL database')
    monkeypatch.setenv('CORE_AI_DATABASE_URL', database)
    monkeypatch.setenv(broker.key_storage.ENV_KEY, base64.b64encode(os.urandom(32)).decode())
    monkeypatch.delenv('CORE_AI_UPSTOX_LIVE_POLICY', raising=False)
    db.migrate()
    user, reviewer = ({'id': uuid4(), 'role': 'ADMIN'} for _ in range(2))
    project, lead, specialist = uuid4(), uuid4(), uuid4()
    with db.connect() as conn:
        for actor in (user, reviewer):
            conn.execute('INSERT INTO users(id,username,password_hash) VALUES (%s,%s,%s)', (actor['id'],str(actor['id']),'fixture'))
        conn.execute("INSERT INTO projects(id,name) VALUES (%s,'fixture')", (project,))
        for agent in (lead, specialist):
            conn.execute("INSERT INTO agents(id,name,instructions,owner_id) VALUES (%s,'fixture','fixture',%s)", (agent,user['id']))
    profile = broker.ExternalConnection(name='Broker fixture', provider='upstox', auth='bearer',
        endpoint='https://api.upstox.com/v2/user/profile', upstox_app_key='sample-app-id',
        upstox_app_secret='sample-app-secret', secret='sample-session-token')
    ident = broker.create_external(profile,user)['id']
    keys = ['NSE_EQ|INE000000001','NSE_EQ|INE000000002']
    state = {'orders': [], 'book': [], 'quote_age': 0, 'account': 'fixture-account'}
    def transport(url, method, headers, credential, payload):
        if url.path.endswith('/quotes'):
            requested = url.params['instrument_key'].split(',')
            assert set(requested) <= set(keys)
            now = datetime.now(timezone.utc)
            return 200, {'data':{key:{'last_price':123, 'instrument_token':key, 'timestamp':now.isoformat(),
                                     'last_trade_time':str(int((now.timestamp()-state['quote_age'])*1000))}
                                  for key in requested}}
        if url.path.endswith('/retrieve-all'):
            return 200, {'data':state['book']}
        if url.path.endswith('/profile'):
            return 200, {'data':{'user_id':state['account']}}
        assert url.host == 'api-hft.upstox.com' and method == 'POST'
        state['orders'].append(json.loads(payload))
        raise broker.UpstreamError('timeout')
    monkeypatch.setattr(broker,'send',transport)

    task = broker.start_analysis(ident,broker.AnalysisTask(project_id=project,agent_id=lead,
        instruments=keys,goal='Review coverage',specialist_ids=[specialist]),user)['id']
    ticket = broker.LiveLimitOrder(run_id=task,instrument=keys[0],account_id='fixture-account',
                                    price=123,quantity=1,side='BUY',product='D',confirmed=True)
    def finish():
        with db.connect() as conn:
            conn.execute("UPDATE runs SET status='SUCCEEDED',output='fixture analysis' WHERE project_id=%s", (project,))
    finish()
    assert broker.review_analysis(ident,task,user)['status']=='Master review queued'
    finish()
    assert broker.review_analysis(ident,task,user)['status']=='SUCCEEDED'

    def set_policy(**updates):
        config = {'account_id':'fixture-account', 'instruments':keys, 'max_quantity':2, 'max_order_notional':1000,
                  'max_daily_notional':2000, 'max_price_deviation_bps':100, 'max_quote_age_seconds':20,
                  'max_analysis_age_seconds':300, 'require_independent_approval':True, **updates}
        monkeypatch.setenv('CORE_AI_UPSTOX_LIVE_POLICY', json.dumps({str(ident):config}))
    return ident, user, reviewer, ticket, state, set_policy


def test_read_only_by_default_and_risk_checks(simulated_broker):
    ident, user, _, ticket, state, set_policy = simulated_broker
    with pytest.raises(HTTPException, match='disabled'):
        broker.submit_live_limit(ident,ticket,user)
    set_policy(require_independent_approval=False)
    for update, message in [
        ({'account_id':'other-account'}, 'approved account'),
        ({'quantity':3}, 'quantity'),
        ({'price':2000}, 'notional'),
        ({'price':150}, 'price'),
    ]:
        with pytest.raises(HTTPException, match=message):
            broker.submit_live_limit(ident,ticket.model_copy(update=update),user)
    state['quote_age'] = 120
    with pytest.raises(HTTPException, match='stale'):
        broker.submit_live_limit(ident,ticket,user)
    assert not state['orders']


def test_alternate_admin_approves_exact_intent_and_reconciliation_survives_rotation(simulated_broker):
    ident, user, reviewer, ticket, state, set_policy = simulated_broker
    set_policy()
    pending = broker.submit_live_limit(ident,ticket,user)
    assert pending['status']=='AWAITING_APPROVAL'
    assert not state['orders']
    request = broker.OrderApproval(run_id=ticket.run_id,instrument=ticket.instrument,
                                   intent_hash=pending['intent_hash'],confirmed=True)
    with pytest.raises(HTTPException, match='separate'):
        broker.approve_limit(ident,request,user)
    with pytest.raises(HTTPException, match='changed'):
        broker.approve_limit(ident,request.model_copy(update={'intent_hash':'0'*64}),reviewer)
    assert broker.approve_limit(ident,request,reviewer)['status']=='APPROVED'
    assert not state['orders']
    with pytest.raises(HTTPException, match='different'):
        broker.submit_live_limit(ident,ticket.model_copy(update={'quantity':2}),user)
    for _ in range(2):
        assert broker.submit_live_limit(ident,ticket,user)['status']=='PENDING_RECONCILIATION'
    assert len(state['orders'])==1
    lookup = broker.OrderLookup(run_id=ticket.run_id,instrument=ticket.instrument)
    assert broker.lookup_limit(ident,lookup,user)['status']=='PENDING_RECONCILIATION'

    # Simulate a replacement broker session before the acknowledgement becomes visible.
    db.query('UPDATE external_api_connections SET version=version+1 WHERE id=%s', (ident,))
    state['book'] = [{'order_id':'fixture-order','instrument_token':ticket.instrument,
                      'tag':state['orders'][0]['tag'],'status':'complete','filled_quantity':1,'average_price':123}]
    state['account']='other-account'
    assert broker.lookup_limit(ident,lookup,user)['status']=='PENDING_RECONCILIATION'
    state['account']=ticket.account_id
    observed = broker.lookup_limit(ident,lookup,user)
    assert observed['status']=='complete' and observed['filled_quantity']==1
    assert observed['order_id']=='fixture-order'

    db.query('UPDATE external_api_connections SET paused=true WHERE id=%s', (ident,))
    state['book'].clear()
    assert broker.lookup_limit(ident,lookup,user)==observed
    assert db.query('SELECT status,broker_order_id FROM broker_order_submissions WHERE run_id=%s',
                    (ticket.run_id,),one=True)=={'status':'FILLED','broker_order_id':'fixture-order'}
    assert len(state['orders'])==1
