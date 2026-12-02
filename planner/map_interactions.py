"""지도 이벤트의 적용 범위와 표시만 다룬다. 추천 계산과 공급자는 호출하지 않는다."""
import hashlib
import json
from math import isfinite


def map_revision(points, *, nonce='', active_target=''):
    values = [(p['key'], p['lat'], p['lng'], p.get('label', ''), p.get('kind', 'anchor')) for p in points]
    material = json.dumps((values, nonce, active_target), ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(material.encode()).hexdigest()[:32]


def next_map_stamp(fingerprint, previous=None):
    previous=previous if isinstance(previous,dict) else {}
    generation=previous.get('generation',0)
    if type(generation) is not int or generation<0:generation=0
    if previous.get('fingerprint')!=fingerprint:generation+=1
    return {'fingerprint':fingerprint,'generation':generation}


def _coordinate(lat, lng):
    return (type(lat) in (int, float) and type(lng) in (int, float) and
            isfinite(lat) and isfinite(lng) and -90 <= lat <= 90 and -180 <= lng <= 180)


def validated_map_event(event, revision, points, *, editable_keys=(), seen=()):
    if not isinstance(event, dict) or not revision or event.get('revision') != revision:
        return None
    event_id = event.get('event_id')
    if not isinstance(event_id, str) or not 1 <= len(event_id) <= 160 or event_id in seen:
        return None
    by_key = {p['key']: p for p in points}
    key = event.get('key')
    if not isinstance(key, str) or key not in by_key:
        return None
    kind = event.get('type')
    if kind == 'select_store' and by_key[key].get('kind') == 'store':
        # 점포 위치·금액은 브라우저 입력을 채택하지 않고 서버의 계획을 참조한다.
        return {'event_id': event_id, 'type': kind, 'key': key}
    if kind == 'move' and key in editable_keys and by_key[key].get('kind') != 'store':
        lat, lng = event.get('lat'), event.get('lng')
        if _coordinate(lat, lng):
            return {'event_id': event_id, 'type': kind, 'key': key, 'lat': float(lat), 'lng': float(lng)}
    return None


def picked_place(event, role_label):
    lat, lng = event['lat'], event['lng']
    if not _coordinate(lat, lng):
        raise ValueError('지도에서 고른 위치를 확인해 주세요.')
    role_label = str(role_label)[:40]
    identity = json.dumps((float(lat), float(lng), role_label), ensure_ascii=False)
    key = 'picked:' + hashlib.sha256(identity.encode()).hexdigest()[:24]
    return key, (role_label + ' · 지도 선택', float(lat), float(lng))


def comparison_paths(order, network, *, online_legs=None):
    paths = []
    for a, b in zip(order, order[1:]):
        if online_legs is None:
            leg = network.leg(a, b)
        else:
            if (a, b) not in online_legs:
                raise ValueError('같은 기준으로 확인한 비교 경로가 없습니다.')
            leg = online_legs[a, b]
        if len(leg.points) > 1:
            paths.append({'points': list(leg.points), 'kind': 'comparison'})
        for approach in getattr(leg, 'approaches', ()):
            if approach[0] != approach[1]:
                paths.append({'points': list(approach), 'kind': 'approach'})
    return paths


def separate_map_keys(js_key, rest_key):
    """형식으로 키 종류를 판별할 수는 없다. 확인 가능한 동일 값 오입력은 차단한다."""
    js, rest = str(js_key).strip(), str(rest_key).strip()
    conflict = bool(js and rest and js == rest)
    return ('' if conflict else js), rest, conflict
