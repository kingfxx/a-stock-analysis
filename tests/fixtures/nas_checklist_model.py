"""Mounted as sitecustomize only for the local NAS Docker smoke test."""
import json

import requests

from stock_analysis.domains.research.ai.ai_provider import AUTH, RESOURCE
from stock_analysis.domains.research.assessment import business_judgment as business
from stock_analysis.domains.research.assessment.checklist_validation import ITEMS, OUTPUT_VERSION


def respond(payload, *, stream=False):
    response = requests.Response()
    response.status_code = 200
    response._content = (('data: ' if stream else '') + json.dumps(payload) + ('\n\n' if stream else '')).encode()
    response._content_consumed = True
    return response


def get(session, url, **kwargs):
    assert url == RESOURCE + '/models'
    assert kwargs['headers']['Authorization'] == 'Bearer renewed-access'
    return respond({'models': [{'slug': 'test-mini', 'display_name': 'Test', 'visibility': 'list'}]})


def complete(text, *, calls=(), response_id='mock-response'):
    return respond({'type': 'response.completed', 'response': {'status': 'completed', 'id': response_id,
                    'model': 'test-mini', 'output': [*calls, {'type': 'message', 'content': [
                        {'type': 'output_text', 'text': text}]}]}}, stream=True)


def business_result(data):
    evidence = ['web.1']
    observation = {'status': 'limited', 'evidence_ids': evidence}
    categories = {**business.FRAMEWORKS, 'capabilities': ('护城河', '运营能力', '客户关系', '区域布局', '资本配置')}
    return {'schema_version': business.OUTPUT_VERSION, 'code': data['instrument']['code'], 'as_of': data['as_of'],
            'summary': '经营受行业周期影响，证据仍有限。',
            'frameworks': {group: [{'category': category, 'judgment': '存在影响', 'analysis': '公开材料显示存在行业周期。',
                                   'impact': '经营表现仍取决于行业供需。', 'risk_verification': '关注后续数据披露。',
                                   **observation} for category in names] for group, names in categories.items()},
            'industry_position': {'markets': [{'market': '核心市场', 'selection_reason': '主要业务', 'scope': '国内',
                'period': data['as_of'], 'measure': '市场份额', 'company_entity': data['instrument']['code'],
                'company_rank': None, 'company_share_pct': None, 'competitors': [], 'cr3_pct': None, 'cr5_pct': None,
                'basis': '本次资料未披露份额。', 'limitations': '缺少可比统计。', **observation, 'status': 'missing'}]},
            'rows': [{'question': f'经营问题 #{i}', 'judgment': '证据有限', 'reasoning': '公开资料表明周期波动。',
                      'impact': '仍需观察经营数据。', 'framework_refs': [{'framework': 'five_forces', 'row_index': 4}],
                      **observation} for i in range(5)],
            'change_conditions': [{'condition': label, 'impact': '复核经营判断。', 'evidence_ids': evidence}
                                  for label in ('需求持续下行', '经营现金流持续变化')],
            'unknowns': ['市场份额缺少数据。'],
            'sources': [{'id': f'web.{i}', 'excerpt': '资料披露了经营情况。'} for i in range(1, 4)]}


def post(session, url, **kwargs):
    if url == AUTH + '/api/accounts/oauth/token':
        assert kwargs['data']['grant_type'] == 'refresh_token'
        assert kwargs['data']['refresh_token'] == 'first-refresh'
        return respond({'access_token': 'renewed-access', 'refresh_token': 'renewed-refresh', 'expires_in': 3600})
    assert url == RESOURCE + '/responses'
    assert kwargs['headers']['Authorization'] == 'Bearer renewed-access'
    payload = kwargs['json']
    data = json.loads(payload['input'][0]['content'])
    if payload.get('tools'):
        assert payload['tools'] == [{'type': 'web_search'}] and 'text' not in payload
        sources = [{'url': f'https://example.com/{i}', 'title': f'经营来源 {i}'} for i in range(1, 4)]
        calls = [{'type': 'web_search_call', 'status': 'completed', 'action': {'type': 'search', 'sources': sources}}]
        return complete('检索备忘录：https://example.com/1', calls=calls, response_id='mock-search')
    if data['schema_version'] == 'business_judgment_input_v1':
        assert payload['text']['format']['strict'] and '[web.1]' in data['research_notes']
        return complete(json.dumps(business_result(data)), response_id='mock-structured')
    result = {'schema_version': OUTPUT_VERSION, 'code': data['instrument']['code'], 'items': [
        {'id': key, 'conclusion': '资料不足，待补充。', 'status': 'limited', 'evidence_ids': ['context.data_quality'],
         **({'tables': []} if key in ('products', 'market') else {})} for key, _ in ITEMS]}
    return complete(json.dumps(result))


requests.Session.get = get
requests.Session.post = post
