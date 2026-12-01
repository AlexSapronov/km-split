"""New workflow signs the report before releasing printable labels."""
import base64
import pytest
from pathlib import Path
from uuid import uuid4
from fastapi.testclient import TestClient
from main import create_app
from km_split.config import Settings
from tests.test_internal_automation import CODE


@pytest.mark.parametrize('parts',[[99],[30,20,10]])
def test_report_before_print_waits_for_registry_and_final_confirmation(tmp_path,parts):
    settings=Settings(Path(tmp_path),'demo','warehouse','password',
        [dict(inn='7700000000',name='Демо',template_id=36)],
        signer_token='signer',signer_thumbprint='A'*40,internal_token='internal',warehouse_automation_enabled=True)
    app=create_app(settings)
    gateway=app.state.service.gateway
    original_info=gateway.info
    lag={'enabled':False}
    async def info(raw,inn=None):
        result=await original_info(raw,inn)
        if lag['enabled'] and raw!=CODE:
            result['status']='EMITTED'
        return result
    gateway.info=info
    with TestClient(app) as client:
        internal={'Authorization':'Bearer internal'}
        signer={'Authorization':'Bearer signer'}
        def sign_next():
            lease=client.post('/api/signer/next',headers=signer).json()
            assert lease and lease.get('id'),lease
            response=client.post('/api/signer/result',headers=signer,json={
                'id':lease['id'],'lease':lease['lease'],'sha256':lease['sha256'],
                'thumbprint':'A'*40,'signature':base64.b64encode(b'x'*80).decode()})
            assert response.status_code==200,response.text
        response=client.post('/api/internal/splits',headers=internal,json=dict(
            code=CODE,parts=parts,request_id=str(uuid4()),report_before_print=True))
        assert response.status_code==200,response.text
        batch=response.json(); url='/api/internal/splits/'+batch['id']
        assert batch['state']=='ordering' and batch['labels_url'] is None
        assert client.get(url+'/labels.pdf',headers=internal).status_code==409
        for _ in parts:
            sign_next() # one order per new code
        pending=client.get(url,headers=internal).json()
        assert pending['state']=='reporting',pending
        assert sorted(x['quantity'] for x in pending['expected_codes'])==sorted(parts+[100-sum(parts)])
        assert pending['labels_url'] is None
        assert client.post(url+'/confirm',headers=internal,json={
            'scanned_cis':[x['cis'] for x in pending['expected_codes']]}).status_code==409
        lag['enabled']=True
        sign_next() # report, without scanning or opening KM Split
        waiting=client.get(url,headers=internal).json()
        assert waiting['state']=='introducing',waiting
        assert client.get(url+'/labels.pdf',headers=internal).status_code==409
        lag['enabled']=False
        ready=client.get(url,headers=internal).json()
        assert ready['state']=='ready_to_rescan' and ready['labels_url'],ready
        pdf=client.get(url+'/labels.pdf',headers=internal)
        assert pdf.status_code==200 and pdf.content.startswith(b'%PDF')
        confirmed=client.post(url+'/confirm',headers=internal,json={
            'scanned_cis':[x['cis'] for x in ready['expected_codes']]})
        assert confirmed.status_code==200 and confirmed.json()['state']=='done',confirmed.text
        assert client.post('/api/signer/next',headers=signer).status_code==204
        assert client.get('/api/state?history=true').json()['operations']==[]
