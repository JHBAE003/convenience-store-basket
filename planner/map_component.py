"""확대 가능한 상세 지도. 표시 도구와 경로 계산 자료는 별개다."""
from functools import lru_cache
from math import isfinite
from pathlib import Path
import re
from urllib.parse import urlparse


TILE_URL = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'


def _point(value):
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not isfinite(v) for v in value)
            or not -90 <= value[0] <= 90 or not -180 <= value[1] <= 180):
        raise ValueError('지도에 표시할 좌표를 확인해 주세요.')
    return [float(value[0]), float(value[1])]


def _identifier(value, limit, label):
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 for c in value):
        raise ValueError(label + ' 값을 확인해 주세요.')
    return value


def _summaries(values, store_keys):
    if values is None:
        return {}
    if not isinstance(values, dict) or len(values) > 100:
        raise ValueError('매장 구매 요약을 확인해 주세요.')
    clean = {}
    for key, value in values.items():
        if key not in store_keys or not isinstance(value, dict):
            raise ValueError('지도에 없는 매장의 구매 요약입니다.')
        total, items = value.get('total'), value.get('items')
        if type(total) is not int or total < 0 or not isinstance(items, (list, tuple)) or len(items) > 6:
            raise ValueError('매장 구매 수량과 금액을 확인해 주세요.')
        rows = []
        for item in items:
            if not isinstance(item, dict):
                raise ValueError('매장 구매 상품을 확인해 주세요.')
            name, quantity, amount = item.get('name'), item.get('quantity'), item.get('amount')
            if (not isinstance(name, str) or not name.strip() or len(name) > 300
                    or type(quantity) is not int or not 1 <= quantity <= 12
                    or type(amount) is not int or amount < 0):
                raise ValueError('매장 구매 상품의 수량과 금액을 확인해 주세요.')
            rows.append({'name': name, 'quantity': quantity, 'amount': amount})
        if sum(item['amount'] for item in rows) != total:
            raise ValueError('매장 상품 금액과 합계가 일치하지 않습니다.')
        clean[key] = {'total': total, 'items': rows}
    return clean


def map_payload(points, paths, js_key='', height=460, selectable=False, tile_url=TILE_URL,
                *, revision='', active_target='', editable_keys=(), selected_key='', store_summaries=None):
    """서버의 인증정보나 불필요한 자료를 지도 브라우저로 넘기지 않는다."""
    if not isinstance(js_key, str) or js_key and not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', js_key):
        raise ValueError('지도 JavaScript 키의 형식을 확인해 주세요.')
    if type(height) is not int or not 240 <= height <= 1000:
        raise ValueError('지도 높이는 240~1,000 범위로 지정해 주세요.')
    parsed = urlparse(tile_url)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
            or not all(token in tile_url for token in ('{z}', '{x}', '{y}'))):
        raise ValueError('HTTPS 상세 지도 타일 주소를 확인해 주세요.')
    if len(points) > 100 or len(paths) > 100:
        raise ValueError('지도에 표시할 지점이나 경로가 너무 많습니다.')
    clean_points = []
    for point in points:
        coordinate = _point((point['lat'], point['lng']))
        clean_points.append({'key': str(point.get('key', ''))[:120],
                             'label': str(point.get('label', '지점'))[:200],
                             'lat': coordinate[0], 'lng': coordinate[1],
                             'kind': str(point.get('kind', 'anchor'))[:32]})
    clean_paths = []
    total = 0
    for path in paths:
        values = [_point(point) for point in path['points']]
        total += len(values)
        if total > 50000:
            raise ValueError('지도 경로 좌표가 처리 범위를 넘었습니다.')
        if values:
            kind = path.get('kind', 'shopping')
            clean_paths.append({'kind': kind if kind in ('baseline', 'shopping', 'approach', 'comparison') else 'shopping',
                                'points': values})
    revision = _identifier(revision, 160, '지도 변경 기준')
    active_target = _identifier(active_target, 120, '편집 대상')
    selected_key = _identifier(selected_key, 120, '선택 지점')
    if not isinstance(editable_keys, (list, tuple)) or len(editable_keys) > 100:
        raise ValueError('지도 편집 대상을 확인해 주세요.')
    editable = list(dict.fromkeys(_identifier(key, 120, '편집 대상') for key in editable_keys))
    by_key = {point['key']: point for point in clean_points}
    if any(key not in by_key or by_key[key]['kind'] in ('store', 'comparison_store') for key in editable):
        raise ValueError('출발지·목적지·경유지만 지도에서 움직일 수 있습니다.')
    if active_target and active_target not in editable:
        raise ValueError('지도에서 위치를 지정할 대상을 확인해 주세요.')
    if selected_key and selected_key not in by_key:
        raise ValueError('지도에 없는 지점을 선택했습니다.')
    summaries = _summaries(store_summaries, {p['key'] for p in clean_points if p['kind'] == 'store'})
    return {'points': clean_points, 'paths': clean_paths, 'height': height,
            'selectable': bool(selectable), 'js_key': js_key,
            'provider': 'kakao' if js_key else 'openstreetmap', 'tile_url': tile_url,
            'revision': revision, 'active_target': active_target, 'editable_keys': editable,
            'selected_key': selected_key, 'store_summaries': summaries}


@lru_cache(maxsize=1)
def _renderer():
    import streamlit as st
    assets = Path(__file__).resolve().parents[1] / 'assets'
    return st.components.v2.component(
        'basket_detailed_map_v430',
        html='<div class="basket-map-root"><div class="basket-map-status" role="status"></div><div class="basket-map-tools-host"></div><div class="basket-map-canvas" aria-label="편의점과 보행 경로 상세 지도"></div><div class="basket-map-detail" aria-live="polite"></div></div>',
        css=(assets / 'map_component.css').read_text(encoding='utf-8'),
        # 지도 도구를 별도 파일로 관리하되 하나의 지도 컴포넌트에서 실행한다.
        # 브라우저에는 허용된 표시 자료와 JavaScript 키만 넘긴다.
        js=(assets / 'map_component.js').read_text(encoding='utf-8'),
        # 카카오 도형 SDK는 document에서 경로 노드를 다시 찾으므로
        # Shadow DOM에 격리하지 않는다. 지도 전용 클래스가 스타일 범위를 구분한다.
        isolate_styles=False,
    )


def render_detailed_map(points, paths, js_key='', key='detailed-map', height=460,
                        selectable=False, tile_url=TILE_URL, *, revision='', active_target='',
                        editable_keys=(), selected_key='', store_summaries=None):
    """result.selected_point는 {lat,lng,selection_id}, map_status는 표시 상태다.

    선택 값은 사용자 브라우저 입력이므로 호출자는 적용 전에 좌표 범위를
    다시 확인해야 한다. 같은 selection_id를 재적용하지 않는다.
    """
    # 공개 앱은 호출 인수와 관계없이 OSM 자료만 컴포넌트에 전달한다.
    payload = map_payload(points, paths, '', height, selectable, tile_url,
                          revision=revision, active_target=active_target, editable_keys=editable_keys,
                          selected_key=selected_key, store_summaries=store_summaries)
    return _renderer()(data=payload, key=key, height='content', width='stretch',
                       on_selected_point_change=lambda: None,
                       on_map_event_change=lambda: None,
                       on_map_status_change=lambda: None)
