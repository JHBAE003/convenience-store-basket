"""확정된 구매안의 표시와 사용자의 구매 체크 메모를 분리한다."""
from collections.abc import Mapping
from functools import lru_cache
import hashlib
import json
from pathlib import Path


def _integer(value, minimum=0):
    return type(value) is int and value >= minimum


def _text(value, limit=300):
    if not isinstance(value, str):
        raise ValueError('구매 목록의 이름과 규격을 확인해 주세요.')
    return value[:limit]


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _indexed(values):
    values = tuple(values.values()) if isinstance(values, Mapping) else tuple(values)
    result = {value.id: value for value in values}
    if len(result) != len(values):
        raise ValueError('구매 목록의 상품·매장 식별자가 중복됩니다.')
    return result


def build_purchase_payload(plan, products, stores):
    """엔진의 금액을 그대로 사용한다. 행사 금액을 수량×단가로 재계산하지 않는다.

    plan_id는 실제 구매 내용과 방문 순서에 묶인다. 새 수량·가격·배분에서 옛
    체크를 재사용하지 않으며, 같은 구매안의 거리/수신 시각 변화는 무관하다.
    """
    product_by_id, store_by_id = _indexed(products), _indexed(stores)
    route = tuple(plan.route)
    if (len(route) > 24 or len(set(route)) != len(route)
            or any(not isinstance(sid, str) or sid not in store_by_id for sid in route)
            or not _integer(plan.total)):
        raise ValueError('구매 목록의 방문 매장과 합계를 확인해 주세요.')
    groups = {sid: [] for sid in route}
    seen = set()
    for line in plan.lines:
        identity = (line.store_id, line.product_id)
        if (identity in seen or line.store_id not in groups or line.product_id not in product_by_id
                or not _integer(line.quantity, 1) or not _integer(line.unit_price, 1)
                or not _integer(line.amount)):
            raise ValueError('확인된 상품·수량·금액만 구매 목록에 표시할 수 있습니다.')
        seen.add(identity)
        product = product_by_id[line.product_id]
        item = {'product_id': _text(line.product_id, 200), 'name': _text(product.name),
                'spec': _text(product.spec), 'quantity': line.quantity, 'amount': line.amount,
                'promotion': _text(line.promotion, 100)}
        item['id'] = 'item:' + _digest([line.store_id, item, line.unit_price])[:32]
        groups[line.store_id].append(item)
    if len(seen) > 144 or any(not items for items in groups.values()):
        raise ValueError('구매 목록의 항목 수와 매장별 상품을 확인해 주세요.')
    result = []
    for index, sid in enumerate(route, 1):
        store = store_by_id[sid]
        items = sorted(groups[sid], key=lambda item: item['product_id'])
        result.append({'id': _text(sid, 200), 'name': _text(store.name),
                       'brand': _text(store.brand, 80), 'visit_order': index,
                       'total': sum(item['amount'] for item in items), 'items': items})
    if sum(store['total'] for store in result) != plan.total:
        raise ValueError('구매 목록과 추천 구매안의 결제액이 일치하지 않습니다.')
    material = {'stores': result, 'total': plan.total}
    return {'plan_id': 'purchase:' + _digest(material), **material,
            'item_count': len(seen), 'quantity': sum(item['quantity'] for store in result for item in store['items'])}


def store_summaries(payload):
    """지도 팝업도 구매 체크목록과 동일한 상품·수량·금액을 표시한다."""
    return {store['id']: {'total': store['total'],
            'items': [{field: item[field] for field in ('name', 'quantity', 'amount')}
                      for item in store['items']]} for store in payload['stores']}


def _event_id(value):
    return isinstance(value, str) and 0 < len(value) <= 160


def _normalize_state(payload, current):
    ids = [item['id'] for store in payload['stores'] for item in store['items']]
    stores = {store['id'] for store in payload['stores']}
    current = current if isinstance(current, dict) and current.get('plan_id') == payload['plan_id'] else {}
    checked = current.get('checked', [])
    checked = checked if isinstance(checked, (list, tuple)) else []
    selected = current.get('selected_store', '')
    seen = current.get('seen_events', [])
    seen = [value for value in seen if _event_id(value)][-64:] if isinstance(seen, list) else []
    sequences = current.get('client_sequences', {})
    sequences = {key: value for key, value in sequences.items() if _event_id(key) and _integer(value)} if isinstance(sequences, dict) else {}
    return {'plan_id': payload['plan_id'], 'checked': [key for key in ids if key in checked],
            'selected_store': selected if isinstance(selected, str) and selected in stores else '',
            'seen_events': list(dict.fromkeys(seen))[-64:],
            'last_event': current.get('last_event') if _event_id(current.get('last_event')) else '',
            'selection_event': current.get('selection_event') if _event_id(current.get('selection_event')) else '',
            'selection_client': current.get('selection_client') if _event_id(current.get('selection_client')) else '',
            'selection_seq': current.get('selection_seq') if _integer(current.get('selection_seq')) else 0,
            'selection_revision': current.get('selection_revision') if _integer(current.get('selection_revision')) else 0,
            'client_sequences': dict(list(sequences.items())[-8:])}


def apply_purchase_event(payload, event, current_state):
    """브라우저는 메모용 식별자와 체크 값만 변경한다. 구매 사실은 서버가 정한다.

    모든 브라우저 동작은 checked_ids 누적 스냅샷을 전달할 수 있다. 앞선
    매장 선택이 합쳐졌다면 selection_intent를 전달한다. 수동 체크의 오래된
    선택 스냅샷은 그 뒤에 처리된 지도 선택을 덮지 않는다. 서버 지도 이벤트는
    기존처럼 식별자만 보내도 된다. 반환 dict는 입력 dict를 변경하지 않는다.
    """
    state = _normalize_state(payload, current_state)
    if (not isinstance(event, dict) or event.get('plan_id') != payload['plan_id']
            or not _event_id(event.get('event_id')) or event['event_id'] in state['seen_events']):
        return state
    client, sequence = event.get('client_id'), event.get('seq')
    if client is not None or sequence is not None:
        if (not _event_id(client) or not _integer(sequence, 1)
                or sequence <= state['client_sequences'].get(client, 0)):
            return state
    items = {item['id'] for store in payload['stores'] for item in store['items']}
    stores = {store['id'] for store in payload['stores']}
    kind = event.get('type')
    if kind not in ('check', 'select_store', 'clear'):
        return state
    values = event.get('checked_ids')
    if 'checked_ids' in event:
        if (not isinstance(values, list) or len(values) > len(items)
                or any(not isinstance(value, str) or value not in items for value in values)
                or len(set(values)) != len(values)):
            return state
    intent = event.get('selection_intent')
    if intent is not None:
        if (not isinstance(intent, dict) or client is None
                or not isinstance(intent.get('store_id'), str) or intent['store_id'] not in stores
                or not _integer(intent.get('seq'), 1) or intent['seq'] > sequence
                or intent.get('event_id') != client + ':' + str(intent['seq'])
                or not isinstance(intent.get('base_event'), str)
                or intent['base_event'] != '' and not _event_id(intent['base_event'])
                or not _integer(intent.get('base_revision'))):
            return state
    if kind == 'check':
        item_id, checked = event.get('item_id'), event.get('checked')
        if not isinstance(item_id, str) or item_id not in items or type(checked) is not bool:
            return state
        if 'checked_ids' in event:
            if (item_id in values) != checked:
                return state
    elif kind == 'select_store':
        selected = event.get('store_id')
        if not isinstance(selected, str) or selected not in stores:
            return state
        if intent and (intent['store_id'] != selected or intent['event_id'] != event['event_id'] or intent['seq'] != sequence):
            return state
    elif values:
        return state
    if 'checked_ids' in event:
        next_checked = set(values)
    elif kind == 'clear':
        next_checked = set()
    else:
        next_checked = set(state['checked'])
        if kind == 'check':
            next_checked.add(item_id) if checked else next_checked.discard(item_id)
    state['checked'] = [item['id'] for store in payload['stores'] for item in store['items'] if item['id'] in next_checked]
    selection = None
    if kind == 'select_store' and not intent:
        selection = selected, event['event_id'], client or '', sequence or 0
    elif intent and intent['event_id'] != state['selection_event']:
        unchanged_base = (state['selection_event'] == intent['base_event']
                          and state['selection_revision'] == intent['base_revision'])
        own_prior_selection = state['selection_client'] == client and state['selection_seq'] <= intent['seq']
        if unchanged_base or own_prior_selection:
            selection = intent['store_id'], intent['event_id'], client, intent['seq']
    if selection:
        state['selected_store'], state['selection_event'], state['selection_client'], state['selection_seq'] = selection
        state['selection_revision'] += 1
    if client is not None:
        state['client_sequences'].pop(client, None)
        state['client_sequences'][client] = sequence
        state['client_sequences'] = dict(list(state['client_sequences'].items())[-8:])
    state['seen_events'] = (state['seen_events'] + [event['event_id']])[-64:]
    state['last_event'] = event['event_id']
    return state


@lru_cache(maxsize=1)
def _renderer():
    import streamlit as st
    assets = Path(__file__).resolve().parents[1] / 'assets'
    return st.components.v2.component('basket_purchase_panel_v420',
        html='<section class="basket-purchase-panel" aria-label="매장별 구매 체크목록"></section>',
        css=(assets / 'purchase_panel.css').read_text(encoding='utf-8'),
        js=(assets / 'purchase_panel.js').read_text(encoding='utf-8'), isolate_styles=True)


def render_purchase_panel(payload, state, *, key='purchase-checklist'):
    """result.purchase_event를 apply_purchase_event로 검증한 뒤 세션에 보관한다."""
    return _renderer()(data={'payload': payload, 'state': _normalize_state(payload, state)},
                       key=key, width='stretch', height='content', on_purchase_event_change=lambda: None)
