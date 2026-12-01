import base64
import json
import tempfile
from threading import Event
import unittest
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from main import create_app
from km_split.config import Settings

CODE = '0104640638345218215DEMO000000000000000\x1d93dGVz'


class InternalAutomationTests(unittest.TestCase):
    def test_internal_cycle_uses_signer_and_never_appears_in_public_lists(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = Settings(Path(directory), 'demo', 'warehouse', 'password',
                [dict(inn='7700000000',name='Демо',template_id=36)],
                signer_token='signer',signer_thumbprint='A'*40,internal_token='internal',warehouse_automation_enabled=True)
            app = create_app(settings)
            advanced = Event()
            original_poll = app.state.service.poll_order
            async def tracked_poll(op_id):
                result = await original_poll(op_id)
                advanced.set()
                return result
            app.state.service.poll_order = tracked_poll
            with TestClient(app) as client:
                internal = {'Authorization':'Bearer internal'}
                signer = {'Authorization':'Bearer signer'}
                body = dict(code=CODE,parts=[30],request_id=str(uuid4()))
                response = client.post('/api/internal/splits',json=body,headers=internal)
                self.assertEqual(response.status_code,200,response.text)
                batch = response.json()
                repeat = client.post('/api/internal/splits',json=body,headers=internal)
                self.assertEqual(repeat.json()['id'],batch['id'])
                competing = client.post('/api/internal/splits',json={**body,'request_id':str(uuid4())},headers=internal)
                self.assertEqual(competing.status_code,409)
                state=client.get('/api/state').json()
                self.assertEqual(state['operations'],[])
                self.assertEqual(state['jobs'],[])
                def sign_next():
                    lease=client.post('/api/signer/next',headers=signer).json()
                    response=client.post('/api/signer/result',headers=signer,json={
                        'id':lease['id'],'lease':lease['lease'],'sha256':lease['sha256'],
                        'thumbprint':'A'*40,'signature':base64.b64encode(b'x'*80).decode()})
                    self.assertEqual(response.status_code,200,response.text)
                sign_next()
                self.assertTrue(advanced.wait(6), 'Background worker did not poll the order')
                url='/api/internal/splits/'+batch['id']
                ready=client.get(url,headers=internal).json()
                self.assertEqual(ready['state'],'ready_to_rescan',ready)
                response=client.post(url+'/confirm',headers=internal,json={
                    'scanned_cis':[x['cis'] for x in ready['expected_codes']]})
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(client.get('/api/state').json()['jobs'],[])
                sign_next()
                done=client.get(url,headers=internal).json()
                self.assertEqual(done['state'],'done',done)
                self.assertEqual(client.get('/api/state?history=true').json()['operations'],[])
                next_batch=client.post('/api/internal/splits',headers=internal,
                    json=dict(code=CODE,parts=[20],request_id=str(uuid4()))).json()
                sign_next()
                next_ready=client.get('/api/internal/splits/'+next_batch['id'],headers=internal).json()
                self.assertEqual(next_ready['state'],'ready_to_rescan',next_ready)
                self.assertEqual(next_ready['expected_codes'][-1]['quantity'],50)
                settings.mode='live'
                rejected=client.post('/api/jobs/'+str(uuid4())+'/submit',json={'signature':'demo'},
                    headers={'X-Requested-With':'km-split','X-Split-Mode':'live'})
                self.assertEqual(rejected.status_code,409)
                self.assertIn('Windows',rejected.text)

if __name__ == '__main__': unittest.main()
