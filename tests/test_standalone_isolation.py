"""Independent manual KM Split must never resume warehouse work owned by GIS."""
import base64
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from main import create_app
from km_split.config import Settings
from km_split.clients import Gateway
from km_split.db import Store, now
from km_split.service import Service
from tests.test_internal_automation import CODE

OTHER=CODE[:18]+'5MANUAL0000000000000'+CODE[38:]


@pytest.mark.parametrize('stage',['prepared','order_pending','report_prepared','report_accepted'])
async def test_manual_cycle_survives_but_warehouse_jobs_are_frozen(tmp_path,stage):
    settings=Settings(tmp_path,'demo','','',[dict(inn='7700000000',name='Демо',template_id=36)],warehouse_automation_enabled=True)
    store=Store(tmp_path/'split.sqlite3');service=Service(settings,store,Gateway(settings,store))
    op=await service.create(CODE,30,str(uuid4()))
    order=store.one('SELECT * FROM jobs WHERE target=?',(op['id'],))
    report=None
    if stage!='prepared':await service.submit(order['id'],'demo')
    if stage.startswith('report'):
        await service.poll_order(op['id'])
        report=(await service.prepare_reports([op['id']],True))[0]
        if stage=='report_accepted':await service.submit(report['id'],'demo')
    with store.transaction() as db:
        db.execute('''INSERT INTO auto_split_batches
            (id,request_id,fingerprint,source_cis,source_code,parts,operation_ids,report_job_ids,state,created,updated)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)''',
            (str(uuid4()),str(uuid4()),'fingerprint',op['source'],CODE,'[30]',json.dumps([op['id']]),
             json.dumps([report['id']] if report else []),'reporting' if report else 'ordering',now(),now()))
    settings.warehouse_automation_enabled=False
    calls=[];oms=service.gateway.oms
    async def tracked(*args,**kwargs):calls.append(args[1]);return await oms(*args,**kwargs)
    service.gateway.oms=tracked
    await service.poll_order(op['id'])
    if report:await service.poll_report(report['id'])
    assert calls==[]
    with pytest.raises(ValueError,match='GIS'):await service.submit(order['id'],'demo')
    with pytest.raises(ValueError,match='GIS'):service.cancel(order['id'])
    with pytest.raises(ValueError,match='GIS'):await service.prepare_reports([op['id']],True)
    with pytest.raises(ValueError,match='GIS'):service.label(op['id'])
    with pytest.raises(ValueError,match='GIS'):await service.scan(CODE)
    with pytest.raises(ValueError,match='GIS'):await service.create(CODE,1,str(uuid4()))
    # A separate manual source still completes the ordinary independent workflow.
    manual=await service.create(OTHER,20,str(uuid4()))
    job=store.one('SELECT id FROM jobs WHERE target=?',(manual['id'],))
    await service.submit(job['id'],'demo');await service.poll_order(manual['id'])
    job=(await service.prepare_reports([manual['id']],True))[0]
    await service.submit(job['id'],'demo');await service.poll_report(job['id'])
    assert service.operation(manual['id'])['state']=='done'
    assert service.operation(op['id'])['state']!='done'
    assert service.state(True)['operations'][0]['id']==manual['id']


def test_old_signer_lease_cannot_submit_warehouse_order_after_cutover(tmp_path):
    settings=Settings(tmp_path,'demo','','',[dict(inn='7700000000',name='Демо',template_id=36)],
        signer_token='signer',signer_thumbprint='A'*40,internal_token='internal',warehouse_automation_enabled=True)
    app=create_app(settings)
    with TestClient(app) as client:
        signer={'Authorization':'Bearer signer'};internal={'Authorization':'Bearer internal'}
        batch=client.post('/api/internal/splits',headers=internal,json={'code':CODE,'parts':[30],'request_id':str(uuid4())})
        assert batch.status_code==200,batch.text
        lease=client.post('/api/signer/next',headers=signer).json()
        settings.warehouse_automation_enabled=False
        blocked=client.post('/api/signer/result',headers=signer,json={
            **{key:lease[key] for key in ('id','lease','sha256')},'thumbprint':'A'*40,
            'signature':base64.b64encode(b'x'*80).decode()})
        assert blocked.status_code==409 and 'GIS' in blocked.text
        assert client.post('/api/signer/next',headers=signer).status_code==204
        assert client.get('/api/internal/splits/'+batch.json()['id'],headers=internal).status_code==410
        response=client.post('/api/operations',headers={'X-Requested-With':'km-split'},
            json={'code':OTHER,'quantity':20,'request_id':str(uuid4())})
        assert response.status_code==200,response.text
        lease=client.post('/api/signer/next',headers=signer).json()
        assert lease['id'] and lease['kind']=='order'


def test_installed_service_defaults_to_independent_mode(tmp_path,monkeypatch):
    monkeypatch.delenv('SPLIT_WAREHOUSE_AUTOMATION_ENABLED',raising=False)
    assert not Settings.from_root(tmp_path,'demo').warehouse_automation_enabled


@pytest.mark.parametrize('manual_pending',[False,True])
def test_frozen_warehouse_history_does_not_block_independent_settings(tmp_path,manual_pending):
    from tests.test_setup import organization
    from km_split.codes import parse
    org=organization();settings=Settings(tmp_path,'live','','',[org])
    app=create_app(settings);store=app.state.service.store
    op_id=str(uuid4());job_id=str(uuid4());source=parse(CODE)
    with store.transaction() as db:
        db.execute('INSERT INTO sources VALUES(?,?,?,?,?,?)',(source.cis,CODE,source.gtin,org['inn'],'PN',100))
        db.execute('''INSERT INTO operations
            (id,request_id,fingerprint,source,inn,quantity,pn,state,created,updated)
            VALUES(?,?,?,?,?,?,?,'order_sending',?,?)''',
            (op_id,str(uuid4()),'fp',source.cis,org['inn'],30,'PN',now(),now()))
        db.execute("INSERT INTO jobs(id,kind,inn,target,body,state,created,updated) VALUES(?,'order',?,?,?,'sending',?,?)",
                   (job_id,org['inn'],op_id,'{}',now(),now()))
        if not manual_pending:
            db.execute('''INSERT INTO auto_split_batches
                (id,request_id,fingerprint,source_cis,source_code,parts,operation_ids,state,created,updated)
                VALUES(?,?,?,?,?,?,?,'ordering',?,?)''',
                (str(uuid4()),str(uuid4()),'fp',source.cis,CODE,'[30]',json.dumps([op_id]),now(),now()))
    client=TestClient(app,headers={'X-Requested-With':'km-split'})
    config=client.get('/api/settings').json()
    response=client.post('/api/settings',json={'mode':'live','organizations':[{**org,'name':'Новое название'}],
                                             'revision':config['revision']})
    assert response.status_code==(409 if manual_pending else 200),response.text
