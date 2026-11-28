from pathlib import Path
import json


def authenticated_client(app, username='mentor'):
    client = app.test_client()
    settings = app.extensions['access_settings']
    response = client.post('/api/login', json={'username': username, 'password': settings['accounts'][username]})
    assert response.status_code == 200, response.get_json()
    return client


def browser_login(page, app, base):
    response = page.request.post(base + '/api/login', data={'username':'mentor', 'password':app.extensions['access_settings']['accounts']['mentor']})
    assert response.ok, response.text()
