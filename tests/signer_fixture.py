"""Exercise the real Windows-signer HTTP contract with a fixture CMS signature."""
import base64
import hashlib

TOKEN = 'fixture-windows-signer-token'
THUMBPRINT = 'A' * 40
SIGNATURE = base64.b64encode(b'fixture-CMS-' * 20).decode()


def submit_next(client, expected_job=None, signatures=None):
    headers = {'Authorization': 'Bearer ' + TOKEN}
    lease_response = client.post('/api/signer/next', headers=headers)
    assert lease_response.status_code == 200, lease_response.text
    lease = lease_response.json()
    if expected_job is not None:
        assert lease['id'] == expected_job
    assert lease['thumbprint'] == THUMBPRINT
    assert hashlib.sha256(base64.b64decode(lease['payload_base64'])).hexdigest() == lease['sha256']
    if signatures is not None:
        signatures.append(lease)
    result = client.post('/api/signer/result', headers=headers, json={
        'id': lease['id'], 'lease': lease['lease'], 'sha256': lease['sha256'],
        'thumbprint': THUMBPRINT, 'signature': SIGNATURE})
    assert result.status_code == 200, result.text
    return result
