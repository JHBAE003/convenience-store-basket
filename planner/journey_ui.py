"""경로 설정의 임시 입력과 확정 여정을 분리한다. 재고 공급자를 호출하지 않는다."""
from math import isfinite
from uuid import uuid4

import streamlit as st

from planner.engine import MODES
from planner.journey import Journey, JourneyPoint
from planner.recommendation import CRITERIA
from planner.map_component import render_detailed_map
from planner.walk_map import get_network
from planner.address_ui import render_address_search
from planner.map_interactions import map_revision, next_map_stamp, validated_map_event, picked_place

from planner.map_profile import LOCAL_VERSION, map_keys

NORMAL = '최단거리 추천'
JOURNEY = '경로상 추천'




def initialize_recommendation():
    st.session_state.setdefault('recommendation_kind', NORMAL)
    st.session_state.setdefault('recommendation_criterion', CRITERIA[1])
    st.session_state.setdefault('legacy_recommendation', False)
    st.session_state.setdefault('applied_journey', None)
    st.session_state.setdefault('use_online_walk', False)


def reset_choice():
    st.session_state['_reset_plan_choice'] = True


def criterion_changed():
    criterion = st.session_state['recommendation_criterion']
    st.session_state['mode'] = MODES[0] if criterion != CRITERIA[1] else MODES[2]
    st.session_state['legacy_recommendation'] = False
    reset_choice()


def legacy_changed():
    st.session_state['legacy_recommendation'] = True
    reset_choice()


def normal_mode():
    st.session_state['recommendation_kind'] = NORMAL
    criterion_changed()


def _places(stores):
    places = {'origin': ('현재 출발지', st.session_state['origin_lat'], st.session_state['origin_lng'])}
    places.update(st.session_state.get('_journey_custom_places', {}))
    places.update({s.id: (s.name, s.lat, s.lng) for s in stores})
    return places


def prepare_journey(stores):
    # 취소한 지도 선택이 같은 picked:* ID의 확정 좌표를 덮어쓰지 않게 복원한다.
    st.session_state['_journey_custom_places'] = dict(st.session_state.get('applied_journey_places', {}))
    places = _places(stores)
    saved = st.session_state.get('applied_journey_ui')
    if saved:
        for key, value in saved.items():
            st.session_state[key] = value
    else:
        destination = next((s.id for s in stores if '관악구청' in s.name), None)
        destination = destination or next((key for key in places if key != 'origin'), 'origin')
        st.session_state.update(journey_origin_choice='origin', journey_destination_choice=destination,
            journey_waypoint_count=0, journey_return=False, journey_extra_m=500,
            journey_allowed_gaps=[0], journey_waypoint_0=destination,
            journey_waypoint_1=destination, journey_waypoint_2=destination)
    st.session_state.pop('_journey_draft_fingerprint', None)
    st.session_state['_journey_edit_session'] = uuid4().hex
    st.session_state['_journey_seen_events'] = []
    st.session_state.pop('_journey_map_stamp',None)
    st.session_state['_journey_open'] = True


def path_payload(network, order, kind):
    paths = []
    for a, b in zip(order, order[1:]):
        leg = network.leg(a, b)
        if len(leg.points) > 1:
            paths.append({'points': list(leg.points), 'kind': kind})
        for approach in leg.approaches:
            if approach[0] != approach[1]:
                paths.append({'points': list(approach), 'kind': 'approach'})
    return paths


def walking_map_date(network):
    return str(network.base.metadata.get('downloaded_at', '미확인'))[:10]


def _dismiss():
    st.session_state.pop('_journey_open', None)
    st.session_state.pop('_journey_pending_click', None)
    st.session_state.pop('_journey_edit_session', None)
    st.session_state['_journey_custom_places'] = dict(st.session_state.get('applied_journey_places', {}))


@st.dialog('경로 설정', width='large', on_dismiss=_dismiss)
def journey_dialog(stores):
    places = _places(stores)
    pending = st.session_state.pop('_journey_pending_click', None)
    if pending:
        target, key = pending
        st.session_state[target] = key
        places = _places(stores)
    st.caption('업무·외출·귀가 순서대로 장소를 지정하세요. 주소 검색이나 지도로 편의점 외의 장소도 선택할 수 있습니다.')
    targets = {'출발지': 'journey_origin_choice', '목적지': 'journey_destination_choice'}
    targets.update({f'경유지 {i+1}': f'journey_waypoint_{i}' for i in range(st.session_state.get('journey_waypoint_count', 0))})
    if st.session_state.get('journey_click_target') not in targets:
        st.session_state['journey_click_target'] = '출발지'
    target = st.selectbox('주소·지도에서 지정할 위치', list(targets), key='journey_click_target', persist_state='session')
    js_key, rest_key = map_keys()
    with st.expander('주소로 위치 찾기', expanded=True):
        address = render_address_search('journey', rest_key=rest_key,
            proximity=(st.session_state['origin_lat'], st.session_state['origin_lng']))
    if address:
        # 여러 슬롯이 같은 주소를 참조해도 다른 슬롯의 주소 교체에 따라 움직이지 않는다.
        key = address.id if address.id.startswith('address:') else 'address:' + address.id
        custom = dict(st.session_state.get('_journey_custom_places', {}))
        custom[key] = (address.label, address.lat, address.lng)
        st.session_state['_journey_custom_places'] = custom
        st.session_state[targets[target]] = key
        places = _places(stores)
    options = list(places)
    for key in ('journey_origin_choice', 'journey_destination_choice',
                'journey_waypoint_0', 'journey_waypoint_1', 'journey_waypoint_2'):
        if st.session_state.get(key) not in places:
            st.session_state[key] = options[0]
    left, right = st.columns(2)
    left.selectbox('출발지', options, key='journey_origin_choice', format_func=lambda key: places[key][0])
    right.selectbox('목적지', options, key='journey_destination_choice', format_func=lambda key: places[key][0])
    st.slider('중간 경유지 수', 0, 3, key='journey_waypoint_count')
    for i in range(st.session_state['journey_waypoint_count']):
        st.selectbox(f'경유지 {i+1}', options, key=f'journey_waypoint_{i}', format_func=lambda key: places[key][0])
    st.checkbox('목적지에서 출발지로 돌아오기', key='journey_return')
    selections = [st.session_state['journey_origin_choice']]
    selections += [st.session_state[f'journey_waypoint_{i}'] for i in range(st.session_state['journey_waypoint_count'])]
    selections.append(st.session_state['journey_destination_choice'])
    if st.session_state['journey_return']:
        selections.append(st.session_state['journey_origin_choice'])
    points = tuple(JourneyPoint(f'@journey:{i}', *places[key]) for i, key in enumerate(selections))
    fingerprint = tuple((p.key, p.label, p.lat, p.lng) for p in points)
    if st.session_state.get('_journey_draft_fingerprint') != fingerprint:
        previous = st.session_state.get('applied_journey')
        previous_fp = tuple((p.key, p.label, p.lat, p.lng) for p in previous.points) if previous else None
        st.session_state['journey_allowed_gaps'] = list(previous.allowed_gaps) if previous_fp == fingerprint else list(range(len(points)-1))
        st.session_state['_journey_draft_fingerprint'] = fingerprint
    st.multiselect('구매할 구간', list(range(len(points)-1)), key='journey_allowed_gaps',
        format_func=lambda i: f'{i+1}. {points[i].label} → {points[i+1].label}',
        help='돌아오는 길에만 사고 싶다면 마지막 구간을 선택하세요.')
    st.number_input('허용할 추가 이동거리 (m)', min_value=0, max_value=10000,
                    step=50, key='journey_extra_m')
    st.caption(' → '.join(p.label for p in points))
    network = None
    valid = False
    try:
        journey = Journey(points, tuple(st.session_state['journey_allowed_gaps']),
                          st.session_state['journey_extra_m']/1000)
        network = get_network(tuple((p.key, p.coordinate) for p in points))
        missing = [p.label for p in points if p.key in network.issues]
        baseline = sum(network.distance(a.key, b.key) for a, b in zip(points, points[1:]))
        if missing or not isfinite(baseline):
            raise ValueError('현재 보행 지도에서 경로를 연결할 수 없습니다. 서울대입구역 주변의 다른 위치를 선택해 주세요.')
        st.caption(f'구매 전 원래 여정: {baseline*1000:,.0f}m')
        valid = True
    except ValueError as exc:
        st.warning(str(exc))
    slots = ['journey_origin_choice'] + [f'journey_waypoint_{i}' for i in range(st.session_state['journey_waypoint_count'])] + ['journey_destination_choice']
    if st.session_state['journey_return']:
        slots.append('journey_origin_choice')
    point_slots = dict(zip((p.key for p in points), slots))
    # 왕복의 출발/귀환은 같은 위치다. 지도 마커는 한 개, 계산의 필수 방문 이벤트는 둘 다 보존한다.
    payload = [dict(key=p.key, label=p.label, lat=p.lat, lng=p.lng,
                    kind='destination' if point_slots[p.key]=='journey_destination_choice' else 'anchor')
               for i,p in enumerate(points) if not (st.session_state['journey_return'] and i==len(points)-1)]
    active_target = next(p['key'] for p in payload if point_slots[p['key']]==targets[target])
    editable_keys = tuple(p['key'] for p in payload)
    nonce=st.session_state.get('_journey_edit_session','')+str(st.session_state['journey_return'])
    fingerprint=map_revision(payload,nonce=nonce,active_target=active_target)
    stamp=next_map_stamp(fingerprint,st.session_state.get('_journey_map_stamp'))
    st.session_state['_journey_map_stamp']=stamp
    revision=map_revision(payload,nonce=nonce+str(stamp['generation']),active_target=active_target)
    paths = path_payload(network, tuple(p.key for p in points), 'baseline') if valid else []
    st.caption('지도를 누르면 지정한 위치가 바뀝니다. 출발·도착·경유 마커는 끌어서 옮길 수 있습니다. 확정하려면 적용을 누르세요.')
    selected = render_detailed_map(payload, paths, js_key=js_key, key='journey-settings-map', height=340,
        selectable=True,revision=revision,active_target=active_target,editable_keys=editable_keys,selected_key=active_target)
    event = validated_map_event(getattr(selected,'map_event',None),revision,payload,
        editable_keys=editable_keys,seen=st.session_state.get('_journey_seen_events',()))
    if event and event['type']=='move':
        widget = point_slots[event['key']]
        role = next(label for label,key in targets.items() if key==widget)
        key, place = picked_place(event,role)
        custom = dict(st.session_state.get('_journey_custom_places', {}));custom[key]=place
        st.session_state['_journey_custom_places']=custom
        st.session_state['_journey_pending_click']=(widget,key)
        st.session_state['_journey_seen_events']=(st.session_state.get('_journey_seen_events',[])+[event['event_id']])[-32:]
        st.rerun()
    date = walking_map_date(network) if network else '미확인'
    st.caption(f'상세 지도는 온라인으로 표시합니다. 도보 계산은 {date} 내려받은 지역 보행망이며 점포 진입 구간은 추정입니다.')
    cancel, apply = st.columns(2)
    if cancel.button('취소', key='journey_cancel', width='stretch'):
        _dismiss()
        st.rerun()
    if apply.button('적용하고 추천', key='journey_apply', type='primary', width='stretch', disabled=not valid):
        st.session_state['applied_journey'] = journey
        keys = ['journey_origin_choice', 'journey_destination_choice', 'journey_waypoint_count',
                'journey_return', 'journey_extra_m', 'journey_allowed_gaps'] + [f'journey_waypoint_{i}' for i in range(3)]
        st.session_state['applied_journey_ui'] = {key: st.session_state[key] for key in keys}
        st.session_state['applied_journey_places'] = dict(st.session_state.get('_journey_custom_places', {}))
        st.session_state['recommendation_kind'] = JOURNEY
        st.session_state['legacy_recommendation'] = False
        reset_choice()
        _dismiss()
        st.rerun()


def render_recommendation_controls(stores):
    normal, journey = st.columns(2)
    current = st.session_state['recommendation_kind']
    normal.button(NORMAL, key='normal_mode_button', on_click=normal_mode,
                  type='primary' if current == NORMAL else 'secondary', width='stretch', icon=':material/near_me:')
    journey.button(JOURNEY, key='journey_mode_button', on_click=prepare_journey, args=(stores,),
                   type='primary' if current == JOURNEY else 'secondary', width='stretch', icon=':material/route:')
    st.caption('현재 위치에서 장보기' if current == NORMAL else '설정한 여정에 들러 구매하기 · 버튼을 누르면 경로를 변경합니다.')
    st.segmented_control('추천 기준', CRITERIA, key='recommendation_criterion',
                         on_change=criterion_changed, required=True, width='stretch', persist_state='session')
    if LOCAL_VERSION:
        js_key, rest_key = map_keys()
        with st.expander('지도·경로 설정'):
            st.toggle('카카오 온라인 보행 경로로 확인', key='use_online_walk',
                      disabled=not (js_key and rest_key),
                      help='카카오 JavaScript 키와 서버 REST 키를 모두 설정하면 사용할 수 있습니다.')
            if st.session_state.get('_map_key_conflict'):
                st.warning('지도 키 설정을 확인해 주세요. JavaScript 키와 서버 REST 키에 같은 값이 입력되어 브라우저 전달을 차단했습니다.')
            elif js_key and not rest_key:
                st.caption('카카오 지도 키가 설정되어 있습니다. 온라인 도보 확인에는 서버 REST 키가 추가로 필요합니다.')
            elif not js_key:
                st.caption('현재는 OpenStreetMap 상세 지도를 사용합니다. 카카오 지도를 표시하려면 JavaScript 지도 키를 별도로 설정하세요.')
            if st.session_state['use_online_walk'] and js_key and rest_key:
                if st.button('온라인 경로 확인', key='online_verify', icon=':material/refresh:'):
                    st.session_state['_online_requested'] = True
                    reset_choice()
                st.caption('최대 12개 구매계획 후보·30회 구간 요청 안에서 확인합니다. 모든 온라인 경로의 최적해를 보장하지 않습니다.')
    if st.session_state.get('_journey_open', False):
        journey_dialog(stores)
