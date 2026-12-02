"""편의점 장바구니 최종본 배포용의 실행 화면."""
import time
import hashlib
from pathlib import Path
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo
import streamlit as st

from planner.engine import MODES, Settings, cost, promotion_state, rank
from planner.presentation import comparison_text
from planner.product_art import icon_path
from planner.brand_summary import brand_offer_rows,observation_rows
from planner.walk_map import ORIGIN, get_network, walking_svg, route_gpx
from planner.recommendation import CRITERIA, normal_winners, journey_winners
from planner.journey_ui import (NORMAL, JOURNEY, initialize_recommendation, legacy_changed,
    render_recommendation_controls, path_payload, map_keys, walking_map_date)
from planner.map_service import KakaoWalkingClient
from planner.online_routes import verify_online
from planner.address_ui import render_address_search
from planner.map_interactions import comparison_paths
from planner.purchase_panel import build_purchase_payload
from planner.providers import BRANDS, TestProvider, Snapshot, korean_today, calculation_scope

from planner.app_state import (context_for, switch_data_mode, apply_quantity, clear_cart,
    open_comparison, open_cart, reset_plan_choice, remove_product, purchase_state_for)
from planner.catalog_ui import render_catalog
from planner.catalog_data import store_source_rows, product_provenance
from planner.view_models import short_name, item_spec, describe, purchase_rows
from planner.purchase_ui import interactive_purchase_map, render_purchase_checklist, render_purchase_tables
from planner.calculation_cache import compare_plans, compare_journey
from planner.map_profile import LOCAL_VERSION, startup_map_choice

st.set_page_config(page_title='편의점 장바구니 최종본 · 배포용',page_icon=':material/shopping_basket:',layout='wide')


# 1. 세션별 상품·수량·위치를 복원한다. 다른 사용자의 상태를 전역에 저장하지 않는다.
st.session_state.setdefault('data_mode','TEST')
if st.session_state.get('dataset_revision')!='real-catalogue-v322':switch_data_mode()
initialize_recommendation()
data_mode=st.session_state['data_mode']
if st.session_state.get('search_ui_revision')!='brand-cards-v1':
    st.session_state.update(search_result=None,search_ui_revision='brand-cards-v1',confirm_link=False)
    if data_mode=='TEST':st.session_state['_provider']=TestProvider()
st.session_state.setdefault('workspace_view','상품 찾기')
provider=st.session_state['_provider']
# 지도 설정만 분리한다. 기존 세션 초기화 후 호출해 시작 키가 지워지지 않게 한다.
startup_map_choice()
st.html(Path(__file__).parent/'assets/app.css')

# 2. 비교 조건과 화면 이동을 먼저 표시한다. LIVE 관련 분기는 기존대로 보존한다.
with st.sidebar:
    st.header('비교 조건')
    st.radio('데이터 모드',('TEST','LIVE'),key='data_mode',on_change=switch_data_mode,horizontal=True,
             help='TEST는 가상 데이터입니다. 모드를 바꾸면 장바구니와 조회 결과를 초기화합니다.')
    st.multiselect('비교 브랜드',BRANDS,key='brands')
    with st.expander('출발지 주소 검색'):
        _, address_rest_key=map_keys()
        selected_origin=render_address_search('normal',rest_key=address_rest_key,
            proximity=(st.session_state['origin_lat'],st.session_state['origin_lng']))
        if selected_origin:
            st.session_state.update(origin_lat=selected_origin.lat,origin_lng=selected_origin.lng,
                                    origin_label=selected_origin.label,snapshot=None,
                                    _origin_address_coordinate=(selected_origin.lat,selected_origin.lng))
            reset_plan_choice()
        current_origin=(st.session_state['origin_lat'],st.session_state['origin_lng'])
        if st.session_state.get('_origin_address_coordinate')==current_origin:
            st.caption('출발지: '+st.session_state['origin_label'])
    with st.expander('기존 추가 추천'):
        st.selectbox('기존 추천 기준',MODES,key='mode',on_change=legacy_changed,
                     disabled=st.session_state['recommendation_kind']==JOURNEY,
                     help='기존 균형·한 곳·예산 추천도 유지합니다. 기본 세 기준은 추천 화면에서 선택하세요.')
    st.number_input('예산 (원)',min_value=0,max_value=1000000,step=100,key='budget')
    st.slider('최대 방문 매장 수',1,3,key='max_stores')
    with st.expander('이동·세부 조건'):
        st.checkbox('예산 엄격하게 적용',key='strict_budget',help='예산 내 구매는 항상 예산 상한을 적용합니다.')
        st.number_input('출발지에서 각 매장까지 반경 (km)',min_value=0.0,max_value=30.0,step=0.1,key='radius_km')
        st.radio('거리 계산',('도보 경로','직선 거리 (참고)'),key='distance_basis',
                 disabled=st.session_state.get('use_online_walk',False),
                 help='도보 지도는 서울대입구역 주변을 포함합니다. 점포 진입 구간은 추정 거리입니다.')
        st.number_input('전체 이동거리 상한 (km)',min_value=0.0,max_value=100.0,step=0.1,key='route_limit_km')
        st.checkbox('출발지로 돌아오기',key='return_home')
        st.number_input('출발 위도',min_value=-90.0,max_value=90.0,format='%.5f',key='origin_lat')
        st.number_input('출발 경도',min_value=-180.0,max_value=180.0,format='%.5f',key='origin_lng',
                        help='LIVE 검색·조회 시 이 출발 좌표를 사용합니다.')
        st.number_input('거리 부담값 (원/km)',min_value=0,max_value=100000,step=100,key='distance_weight',
                        help='균형 추천의 비교용 값이며 교통비가 아닙니다.')
        st.number_input('추가 방문 부담값 (원/곳)',min_value=0,max_value=100000,step=100,key='visit_weight')
    if data_mode=='TEST':
        with st.expander('브랜드별 TEST 데이터와 출처'):
            locations=store_source_rows(provider.dataset);source_rows=[]
            for brand in BRANDS:
                points=[r for r in locations if r['brand']==brand]
                source_rows.append({'브랜드':brand,'포함 점포 수':len(points),'TEST 상품 수':300,
                    '점포 위치 출처':', '.join(sorted({r['source_kind'] for r in points})),
                    '확인일':', '.join(sorted({r['checked_at'][:10] for r in points})),
                    '대표 출처 링크':points[0]['source_url'] if points else ''})
            st.dataframe(source_rows,hide_index=True,width='stretch')
            st.caption('상품명·표기 규격·행사 표시는 공개 자료 기반입니다. 점포별 판매 여부·판매가·재고와 미확인 조건은 TEST 가정입니다.')
            st.caption('CU·세븐일레븐·이마트24는 공식 목록, GS25는 제3자 목록을 참고했습니다. 실제 재고를 조회하지 않습니다.')
            st.caption('그림은 구분용이며 실제 포장 사진이 아닙니다. TEST 기준일: '+provider.metadata['fixed_date'])
    st.caption('컴퓨팅 실습 기말 과제 · 최종본 (배포용)')

with st.container(key='app_header',horizontal=True,horizontal_alignment='distribute',vertical_alignment='center'):
    st.title('편의점 장바구니')
    st.badge('TEST · 실제 상품 / 가상 재고' if data_mode=='TEST' else 'LIVE · 확인 범위 비교',
             color='orange' if data_mode=='TEST' else 'green')
with st.container(key='workspace_nav'):
    view=st.segmented_control('작업 화면',('상품 찾기','장바구니','추천·경로'),key='workspace_view',required=True,
                              label_visibility='collapsed',width='stretch')

products=st.session_state['products'];links=st.session_state['links']
if data_mode=='LIVE':
    from planner.public_data_ui import render_public_data
    render_public_data((st.session_state['origin_lat'],st.session_state['origin_lng']),
                       st.session_state['brands'], products)
with st.container(key='view-'+{'상품 찾기':'search','장바구니':'cart','추천·경로':'recommendations'}[view]):
    if view!='장바구니':
        with st.container(border=True,key='mobile_cart_bar'):
            selected_count=sum(st.session_state.get('qty_'+p.id,0)>0 for p in products)
            st.markdown(f'**장바구니 {selected_count}종**')
            with st.container(horizontal=True,gap='small'):
                st.button('장바구니 보기',key='mobile_cart_view',on_click=open_cart,width='stretch',icon=':material/shopping_basket:')
                st.button('구매안 비교',key='mobile_lookup_button',on_click=open_comparison,type='primary',width='stretch',
                          disabled=not selected_count or not st.session_state['brands'])
    with st.container(key='shopping_workspace'):
        workspace,cart_column=st.columns([2,1],gap='large')
with cart_column:
    with st.container(border=True,key='cart_panel'):
        st.subheader('내 장바구니')
        st.caption(f'{len(products)}종 / 최대 6종')
        cart_summary=st.empty()
        st.button('구매안 비교',key='lookup_button',on_click=open_comparison,type='primary',width='stretch',
                  disabled=not any(st.session_state.get('qty_'+p.id,0)>0 for p in products) or not st.session_state['brands'])
        if not products:st.caption('마음에 드는 상품을 담아 주세요.')
        else:
            for p in products:
                with st.container(horizontal=True,wrap=False,gap='small',key='cart-item-'+p.id):
                    with st.container(width=44):
                        st.image(str(icon_path(p.id)),alt=p.name+' 구분용 그림',width=44)
                    with st.container(width='stretch'):
                        st.markdown('**'+short_name(p.name)+'**')
                        st.caption(item_spec(p.spec,p.id))
                        with st.container(horizontal=True,wrap=False,gap='small',vertical_alignment='center'):
                            st.number_input(f'{p.name} 받을 수량',min_value=0,max_value=12,step=1,key='qty_'+p.id,
                                            label_visibility='collapsed',width=112,help='증정분을 포함해 받을 개수입니다. 0개는 비교에서 제외합니다.')
                            st.button('삭제',key='remove_'+p.id,on_click=remove_product,args=(p.id,),width=52)
            st.button('모두 비우기',key='clear_cart',on_click=clear_cart,type='tertiary')
        with st.popover('조회 옵션',icon=':material/tune:',width='stretch'):
            st.checkbox('저장 결과를 건너뛰고 다시 요청',key='force_refresh')
            st.caption('앱 캐시만 건너뜁니다. 외부 서비스의 원본 갱신을 보장하지 않습니다.')

with workspace:
    if view=='추천·경로':
        render_recommendation_controls(tuple(st.session_state.get('snapshot').stores) if st.session_state.get('snapshot') else ())

# 3. 현재 장바구니와 조회 조건을 고정한 뒤 유효한 자료만 계산에 전달한다.
origin=(st.session_state['origin_lat'],st.session_state['origin_lng']);brands=st.session_state['brands']
cart={p.id:st.session_state.get('qty_'+p.id,0) for p in products if st.session_state.get('qty_'+p.id,0)>0}
active_products=tuple(p for p in products if p.id in cart)
active_links={pid:cs for pid,cs in links.items() if pid in cart}
product_byid={p.id:p for p in products};context=context_for(active_products,active_links)
mode=st.session_state['mode']
settings=Settings(origin=origin,brands=tuple(brands),max_stores=st.session_state['max_stores'],
    radius_km=st.session_state['radius_km'],route_limit_km=st.session_state['route_limit_km'],
    return_home=st.session_state['return_home'],budget=st.session_state['budget'],
    strict_budget=st.session_state['strict_budget'] or (mode==MODES[4] and
        st.session_state['legacy_recommendation'] and st.session_state['recommendation_kind']==NORMAL),
    distance_weight=st.session_state['distance_weight'],visit_weight=st.session_state['visit_weight'],
    as_of=provider.metadata['fixed_date'] if data_mode=='TEST' else korean_today())
snapshot=st.session_state.get('snapshot')
if st.session_state.pop('compare_requested',False):
    with workspace:
        with st.spinner('가격·재고와 구매안을 확인하고 있습니다.'):
            snapshot=provider.lookup(active_products,active_links,origin,brands,context,force=st.session_state['force_refresh'])
            st.session_state['snapshot']=snapshot
received_snapshot=snapshot;issues=[]
if snapshot and not snapshot.usable(context):
    issues.append('조건이 바뀌었거나 확인 자료가 만료됐습니다. 구매안 비교를 다시 눌러 주세요.')
    snapshot=Snapshot(context=context)
elif snapshot is None:snapshot=Snapshot(context=context)
store_byid={s.id:s for s in snapshot.stores}
calculation_stores,calculation_offers,scope_issue=calculation_scope(snapshot,settings)
if scope_issue:issues.append(scope_issue)
walking=st.session_state['distance_basis']=='도보 경로' or st.session_state.get('use_online_walk',False)
distance_label='도보 이동' if walking else '직선 이동'
network=None;distance_matrix=None
st.session_state.pop('last_route_legs',None)
if walking:
    distance_matrix=()
    if calculation_stores and cart:
        try:
            points=((ORIGIN,settings.origin),)+tuple((s.id,(s.lat,s.lng)) for s in calculation_stores)
            network=get_network(tuple(sorted(points)));distance_matrix=network.matrix()
            if network.issues:
                issues.append('지도 연결 불가: '+' / '.join(('출발지' if k==ORIGIN else store_byid[k].name)+': '+v for k,v in network.issues.items()))
            unreachable=[s.name for s in calculation_stores if network.distance(ORIGIN,s.id)==float('inf') and s.id not in network.issues]
            if unreachable:issues.append('도보 경로를 찾지 못한 매장: '+', '.join(unreachable))
        except (OSError,ValueError,KeyError):
            issues.append('도보 지도를 사용할 수 없습니다. 지도 파일을 확인하거나 이동·세부 조건에서 직선 참고를 선택해 주세요.')
# 4. 기존 추천 엔진을 호출한다. 캐시는 상품·수량·설정·거리 조건 전체로 구분한다.
result=compare_plans(active_products,calculation_stores,calculation_offers,cart,settings,distance_matrix)
journey_result=None;journey_network=None
journey=st.session_state.get('applied_journey')
journey_mode=st.session_state['recommendation_kind']==JOURNEY and journey is not None
criterion=st.session_state['recommendation_criterion']
new_winners=normal_winners(result)
if journey_mode:
    # TEST 제공 자료 전체 중 선택 브랜드를 사용한다. 원점 반경으로 업무 경로상의 점포를 자르지 않는다.
    journey_stores=tuple(s for s in snapshot.stores if s.brand in settings.brands)
    if len(journey_stores)>24:
        issues.append('경로상 후보가 24곳을 넘습니다. 브랜드를 줄여 주세요.')
        journey_stores=()
    if journey_stores and cart:
        try:
            points=tuple((p.key,p.coordinate) for p in journey.points)+tuple((s.id,(s.lat,s.lng)) for s in journey_stores)
            journey_network=get_network(tuple(sorted(points)))
            journey_result=compare_journey(active_products,journey_stores,snapshot.offers,cart,settings,journey,journey_network.matrix())
            new_winners={key:(p.purchase if p else None) for key,p in journey_winners(journey_result).items()}
            st.session_state['last_journey_baseline_km']=journey_result.baseline_km
            st.session_state['last_journey_plan_count']=len(journey_result.plans)
        except ValueError as exc:
            issues.append(str(exc));new_winners=dict.fromkeys(CRITERIA)
    else:
        new_winners=dict.fromkeys(CRITERIA)
        st.session_state['last_journey_plan_count']=0
# 카카오 온라인 경로는 명시적 확인 동작만 유지한다. REST 키는 서버에서만 사용한다.
online_verification=None
if LOCAL_VERSION and st.session_state.get('use_online_walk'):
    js_key,rest_key=map_keys()
    inputs=(context,tuple(active_products),tuple(sorted(cart.items())),settings,
            journey if journey_mode else None,journey_mode,st.session_state['distance_basis'],
            tuple(snapshot.stores),tuple(snapshot.offers),snapshot.loaded_at)
    fingerprint=hashlib.sha256(repr(inputs).encode('utf-8')).hexdigest()
    if st.session_state.pop('_online_requested',False) and js_key and rest_key:
        coordinates={s.id:(s.lat,s.lng) for s in snapshot.stores}
        coordinates.update({p.key:p.coordinate for p in journey.points} if journey_mode else {ORIGIN:origin})
        candidates=journey_result.plans if journey_mode and journey_result else (() if journey_mode else result.plans)
        with workspace,st.spinner('보행 경로를 확인하고 있습니다.'):
            verification=verify_online(candidates,coordinates,settings,KakaoWalkingClient(rest_key,max_calls=30),
                                       journey=journey if journey_mode else None,max_candidates=12)
        st.session_state['_online_result']=(fingerprint,time.monotonic(),verification)
    saved=st.session_state.get('_online_result')
    if saved and saved[0]==fingerprint and 0<=time.monotonic()-saved[1]<60 and js_key and rest_key:
        online_verification=saved[2]
        if journey_mode and journey_result:
            journey_result=replace(journey_result,plans=online_verification.plans,
                baseline_km=online_verification.baseline_km if online_verification.baseline_km is not None else float('inf'),
                reasons=online_verification.failures)
            new_winners={key:(p.purchase if p else None) for key,p in journey_winners(journey_result).items()}
            st.session_state['last_journey_baseline_km']=online_verification.baseline_km
            st.session_state['last_journey_plan_count']=len(journey_result.plans)
        elif not journey_mode:
            verified=online_verification.plans
            old_winners={m:min((p for p in verified if (m!=MODES[1] or p.count==1) and (m!=MODES[4] or p.total<=settings.budget)),
                              key=lambda p:rank(p,m),default=None) for m in MODES}
            result=replace(result,plans=verified,winners=old_winners,partial=None,reasons=online_verification.failures)
            new_winners=normal_winners(result)
    else:
        st.session_state.pop('_online_result',None)
        issues.append('온라인 경로 확인이 필요합니다. 지도·경로 설정에서 확인 버튼을 눌러 주세요.')
        new_winners=dict.fromkeys(CRITERIA)
        if journey_mode and journey_result:journey_result=replace(journey_result,plans=())
        elif not journey_mode:result=replace(result,plans=(),winners=dict.fromkeys(MODES),partial=None)
else:
    st.session_state.pop('_online_result',None)
if online_verification:distance_label='카카오 도보 이동'
elif journey_mode:distance_label='전체 도보 여정'
st.session_state['last_distance_basis']=('카카오 도보 경로' if online_verification else
    '온라인 보행 확인 대기' if st.session_state.get('use_online_walk') else
    '도보 경로' if journey_mode else st.session_state['distance_basis'])
st.session_state['last_summary']={m:({'total':p.total,'route':p.route,'distance':p.distance_km} if p else None) for m,p in result.winners.items()}
st.session_state['last_plan_count']=len(result.plans)
chosen=result.winners[mode] if st.session_state['legacy_recommendation'] and not journey_mode else new_winners[criterion]
st.session_state['active_criterion']=mode if st.session_state['legacy_recommendation'] and not journey_mode else criterion
st.session_state['last_active_signature']=chosen.signature if chosen else None
st.session_state.pop('last_journey_extra_km',None)
st.session_state.pop('last_journey_path',None)
if journey_mode:
    st.session_state['last_plan_count']=len(journey_result.plans) if journey_result else 0
with cart_summary.container():
    if chosen:
        st.markdown(f'선택 기준 결제액 **{chosen.total:,}원**')
        st.caption(f'{sum(cart.values())}개 · {chosen.count}곳 방문')
    elif cart:st.caption('상품을 담거나 조건을 바꿨다면 구매안을 다시 비교하세요.')


# 5. 추천 사실을 바꾸지 않고 검색·지도·구매 체크 화면에 전달한다.
with workspace:
    message=st.session_state.pop('add_message',None)
    if message:
        if message.startswith(('장바구니에 반영','이미 담은')):st.toast('장바구니에 반영했습니다.')
        else:st.warning(message)
    for issue in issues:st.warning(issue)
    if view=='상품 찾기':
        render_catalog(provider,origin,brands,products,links,cart,data_mode)
    elif view=='추천·경로':
        st.subheader('구매안과 방문 경로')
        if online_verification:
            st.caption(f'카카오 도보 경로로 입력 후보 {online_verification.total_candidates}개 중 {online_verification.compared_count}개 확인 · 확인한 후보 중 추천')
            for reason in online_verification.failures:st.caption(reason)
        pool=tuple(p.purchase for p in journey_result.plans) if journey_result else (() if journey_mode else result.plans)
        visible_winners=dict(new_winners)
        if st.session_state['legacy_recommendation'] and not journey_mode:
            visible_winners[mode]=chosen
        representatives={}
        for label,plan in visible_winners.items():
            if plan:representatives.setdefault(plan.signature,[plan,[]])[1].append(label)
        for n in (2,3):
            plan=min((p for p in pool if p.count==n),key=lambda p:rank(p,MODES[0]),default=None)
            if plan:representatives.setdefault(plan.signature,[plan,[]])[1].append(f'{n}곳 최저 결제액')
        entries=list(representatives.values());active=None
        if chosen is None and entries:
            st.warning(f'「{st.session_state["active_criterion"]}」 조건을 만족하는 구매안이 없습니다. 아래에서 다른 구매안을 확인할 수 있습니다.')
        if entries:
            options=[p.signature for p,_ in entries];default=options.index(chosen.signature) if chosen else 0
            if st.session_state.pop('_reset_plan_choice',False) or st.session_state.get('plan_choice') not in options:
                st.session_state['plan_choice']=options[default]
            selected=st.selectbox('구매안',options,index=default,key='plan_choice',
                format_func=lambda sig:next(f'{p.total:,}원 · {p.count}곳 · {p.distance_km*1000:.0f}m / '+' · '.join(labels) for p,labels in entries if p.signature==sig),persist_state='session')
            active,labels=next((p,labels) for p,labels in entries if p.signature==selected)
            st.session_state['last_active_signature']=active.signature
            with cart_summary.container():
                st.markdown(f'선택 기준 결제액 **{active.total:,}원**')
                st.caption(f'{sum(cart.values())}개 · {active.count}곳 방문')
            active_journey=next((p for p in journey_result.plans if p.purchase.signature==active.signature),None) if journey_result else None
            with st.container(border=True,key='recommendation_summary'):
                st.caption(' · '.join(labels))
                with st.container(horizontal=True,gap='medium',horizontal_alignment='distribute'):
                    st.metric('상품 결제액',f'{active.total:,}원',width='content')
                    st.metric('추가 도보 이동' if active_journey else distance_label,
                              f'{(active_journey.extra_km if active_journey else active.distance_km)*1000:,.0f}m',width='content',
                              help='원래 여정에 구매 방문을 추가하면서 늘어난 거리입니다.' if active_journey else ('카카오 도보 경로 응답의 거리입니다.' if online_verification else '도보 거리는 점포 위치와 보행로 사이의 추정 연결을 포함합니다.' if walking else '좌표 사이의 직선 거리입니다.'))
                    st.metric('방문 매장',f'{active.count}곳',width='content')
                balance=settings.budget-active.total
                st.caption(f'{active.count}곳 방문 · {sum(cart.values())}개 구매 · '+(f'예산 잔액 {balance:,}원' if balance>=0 else f'예산 초과 {-balance:,}원'))
                if active_journey:
                    st.caption(f'원래 여정 {active_journey.baseline_km*1000:,.0f}m → 구매 포함 {active.distance_km*1000:,.0f}m')
                    st.session_state['last_journey_extra_km']=active_journey.extra_km
                    st.session_state['last_journey_path']=active_journey.path
                assumed_speed_kmh=4.0
                walking_minutes=(active_journey.extra_km if active_journey else active.distance_km)/assumed_speed_kmh*60
                st.caption(f'추정 {"추가 " if active_journey else ""}보행 약 {walking_minutes:.1f}분 · 시속 {assumed_speed_kmh:g}km 가정 · 매장 탐색·계산대 대기 제외')
                cheapest=new_winners[CRITERIA[0]]
                if cheapest and cheapest.signature!=active.signature:
                    st.caption('최저 결제액 안과 비교: '+comparison_text(active,cheapest,distance_label).removeprefix('비교안 대비 '))
            with st.expander('다른 구매안 비교'):
                st.dataframe([{'추천 기준':' · '.join(labels),'결제액 (원)':p.total,distance_label+' (m)':round(p.distance_km*1000),'방문 수':p.count} for p,labels in entries],hide_index=True,width='stretch')
                other=next((p for p,_ in entries if p.signature!=active.signature),None)
                if other:st.caption(comparison_text(active,other,distance_label))
        else:
            st.warning('조건을 만족하는 전체 구매안이 없습니다.')
            for reason in (journey_result.reasons if journey_result else result.reasons):st.caption(reason)
            if data_mode=='LIVE':st.caption('가격·재고 미확인은 품절이나 재고 0을 뜻하지 않습니다.')
            for pid,missing in result.shortages.items():
                if missing:st.caption(f'{short_name(product_byid[pid].name)}: 확인된 구매 가능 수량이 {missing}개 부족합니다.')
        if active:
            purchase_payload=build_purchase_payload(active,active_products,snapshot.stores)
            purchase_state=purchase_state_for(purchase_payload)
            st.subheader('방문 경로')
            display_network=journey_network if active_journey else network
            if active_journey:
                order=active_journey.path
                point_labels={p.key:p.label for p in journey.points}
                point_labels.update({s.id:s.name for s in snapshot.stores})
                st.caption(' → '.join(point_labels[k] for k in order))
            else:
                order=(ORIGIN,)+active.route+((ORIGIN,) if settings.return_home else ())
                point_labels={ORIGIN:'출발지',**{s.id:s.name for s in snapshot.stores}}
                st.caption('출발지 → '+describe(active,store_byid)+(' → 출발지' if settings.return_home else ''))
            alternatives=[(plan,names) for plan,names in entries if plan.signature!=active.signature]
            compare_plan=None;compare_journey_plan=None
            st.session_state['last_comparison_path_count']=0
            st.session_state['last_comparison_order']=()
            if alternatives:
                with st.expander('지도에서 다른 구매안 비교',expanded=False):
                    enabled=st.checkbox('다른 구매안의 경로 함께 보기',key='compare_routes_enabled')
                    signatures=[plan.signature for plan,_ in alternatives]
                    if st.session_state.get('map_compare_signature') not in signatures:
                        st.session_state['map_compare_signature']=signatures[0]
                    compare_signature=st.selectbox('겹쳐 볼 구매안',signatures,key='map_compare_signature',disabled=not enabled,
                        format_func=lambda sig:next(f'{p.total:,}원 · {p.count}곳 · {p.distance_km*1000:.0f}m / '+ ' · '.join(names) for p,names in alternatives if p.signature==sig))
                    if enabled:
                        compare_plan=next(p for p,_ in alternatives if p.signature==compare_signature)
                        compare_journey_plan=next((p for p in journey_result.plans if p.purchase.signature==compare_signature),None) if journey_result else None
                        st.caption('비교안 방문: '+describe(compare_plan,store_byid))
            if display_network and (walking or active_journey):
                st.caption('각 매장까지의 개별 거리가 아니라 방문 순서대로 합산한 총 도보 거리입니다.')
                legs=tuple(online_verification.legs[a,b] if online_verification else display_network.leg(a,b) for a,b in zip(order,order[1:]));cumulative=0;leg_rows=[]
                for a,b,leg in zip(order,order[1:],legs):
                    cumulative+=leg.distance_km
                    label=lambda sid:point_labels[sid]
                    leg_rows.append({'이동 구간':label(a)+' → '+label(b),'구간 거리 (m)':round(leg.distance_km*1000),'누적 거리 (m)':round(cumulative*1000)})
                st.dataframe(leg_rows,hide_index=True,width='stretch',alt='방문 순서에 따른 구간별 도보 거리와 누적 거리')
                st.session_state['last_route_legs']=leg_rows
                if online_verification:
                    paths=[dict(points=list(leg.points),kind='shopping') for leg in legs]
                    if active_journey:
                        anchors=tuple(p.key for p in journey.points)
                        paths=[dict(points=list(online_verification.legs[a,b].points),kind='baseline') for a,b in zip(anchors,anchors[1:])]+paths
                else:
                    paths=path_payload(display_network,order,'shopping')
                    if active_journey:
                        paths=path_payload(display_network,tuple(p.key for p in journey.points),'baseline')+paths
                map_points=[dict(key=k,label=point_labels[k],lat=display_network.points[k][0],lng=display_network.points[k][1],
                    kind='store' if k in active.route else 'anchor') for k in order]
                js_key,rest_key=map_keys()
                if compare_plan:
                    compare_order=compare_journey_plan.path if compare_journey_plan else (ORIGIN,)+compare_plan.route+((ORIGIN,) if settings.return_home else ())
                    try:
                        extra_paths=comparison_paths(compare_order,display_network,
                            online_legs=online_verification.legs if online_verification else None)
                        paths+=extra_paths
                        for i,sid in enumerate(compare_plan.route,1):
                            if sid not in active.route:
                                lat,lng=display_network.points[sid]
                                map_points.append(dict(key=sid,label=f'비교 {i}. {store_byid[sid].name}',lat=lat,lng=lng,kind='comparison_store'))
                        st.session_state['last_comparison_path_count']=len(extra_paths)
                        st.session_state['last_comparison_order']=compare_order
                    except (KeyError,ValueError):
                        st.info('이 비교안은 같은 기준의 경로를 확인하지 못해 지도에 겹치지 않았습니다.')
                interactive_purchase_map(map_points,paths,purchase_payload,purchase_state,'online' if online_verification else 'walking')
                st.caption('확대·이동 가능한 상세 지도 · 카카오 도보 응답 기준' if online_verification else
                           f'확대·이동 가능한 상세 지도 · 도보망 {walking_map_date(display_network)} · 점선 진입 구간은 추정입니다.')
                st.caption('[© OpenStreetMap contributors](https://www.openstreetmap.org/copyright) · 파랑: 선택 구매안 / 주황: 비교안 / 회색: 원래 여정 · 점선 진입 구간은 추정입니다.')
                st.caption('매장 마커를 누르면 해당 매장의 상품·수량·금액이 열리고 아래 구매 목록에서 강조됩니다.')
                with st.expander('지도 정보·저장'):
                    downloaded=datetime.fromisoformat(display_network.base.metadata['downloaded_at']).astimezone(ZoneInfo('Asia/Seoul')).strftime('%Y-%m-%d %H:%M')
                    if online_verification:
                        received=max(leg.received_at for leg in legs)
                        st.caption('앱 수신 시각: '+received+' · 원본 자료 시각: 미제공 · 보관 결과는 새 수신 시각으로 바꾸지 않습니다.')
                    else:st.caption('내려받은 시각: '+downloaded+' (한국 시간) · 원본 갱신 시각: 미제공 · ODbL 1.0')
                    if LOCAL_VERSION:
                        st.caption('카카오 온라인 도보 경로는 API 키 설정 후 별도로 확인할 수 있습니다.' if not rest_key else '카카오 도보 API 설정이 있습니다. 온라인 경로를 선택하면 외부 경로 서비스를 호출합니다.')
                    if not active_journey and not online_verification:
                        svg=walking_svg(network,active.route,settings.return_home)
                        left,right=st.columns(2)
                        left.download_button('지도 SVG',svg.encode('utf-8'),'도보경로.svg','image/svg+xml')
                        right.download_button('도로 GPX',route_gpx(network,active.route,settings.return_home).encode('utf-8'),'도보경로.gpx','application/gpx+xml',help='추정 진입 연결을 제외한 도로 구간만 저장합니다.')
            else:
                coordinates={ORIGIN:settings.origin,**{s.id:(s.lat,s.lng) for s in snapshot.stores}}
                map_points=[dict(key=k,label=point_labels[k],lat=coordinates[k][0],lng=coordinates[k][1],kind='store' if k in active.route else 'anchor') for k in order]
                paths=[dict(points=[coordinates[a],coordinates[b]],kind='shopping') for a,b in zip(order,order[1:])]
                if compare_plan:
                    compare_order=(ORIGIN,)+compare_plan.route+((ORIGIN,) if settings.return_home else ())
                    extra_paths=[dict(points=[coordinates[a],coordinates[b]],kind='comparison') for a,b in zip(compare_order,compare_order[1:])]
                    paths+=extra_paths
                    for i,sid in enumerate(compare_plan.route,1):
                        if sid not in active.route:
                            lat,lng=coordinates[sid]
                            map_points.append(dict(key=sid,label=f'비교 {i}. {store_byid[sid].name}',lat=lat,lng=lng,kind='comparison_store'))
                    st.session_state['last_comparison_path_count']=len(extra_paths)
                    st.session_state['last_comparison_order']=compare_order
                interactive_purchase_map(map_points,paths,purchase_payload,purchase_state,'straight-reference')
                st.caption('지도 위 선은 실제 도로와 다른 직선 참고입니다. 도보 경로로 사용하지 마세요.')
            st.subheader('매장별 구매 목록')
            render_purchase_checklist(purchase_payload,purchase_state)
            render_purchase_tables(active,store_byid,product_byid,data_mode)
        elif result.partial and not journey_mode:
            st.subheader('일부 수량 구매 참고안')
            st.caption('전체 수량을 충족하지 못합니다. 일부 구매 예시이며 최대 확보 수량을 보장하지 않습니다.')
            st.dataframe(purchase_rows(result.partial,store_byid,product_byid),hide_index=True,width='stretch')
            delivered={k:sum(x.quantity for x in result.partial.lines if x.product_id==k) for k in cart}
            st.caption(' · '.join(f'{short_name(product_byid[k].name)} {delivered[k]}/{q}개' for k,q in cart.items()))
        with st.expander('상품별 가격·행사·재고 비교'):
            st.dataframe(brand_offer_rows(calculation_stores,calculation_offers,active_products,cart,settings),hide_index=True,width='stretch')
            st.caption('브랜드별 범위입니다. 가격·행사·재고는 점포마다 다를 수 있습니다.')
        with st.expander('증정 수량 제안'):
            suggestions={}
            for o in snapshot.offers:
                if o.product_id not in cart or store_byid[o.store_id].brand not in brands:continue
                promo,_=promotion_state(o,settings.as_of)
                if not promo:continue
                qty=cart[o.product_id];bundle=int(promo[0])+1;more=((qty+bundle-1)//bundle)*bundle
                if more==qty or more>12 or o.stock is None or o.stock<more or not o.price:continue
                a,b=cost(o,qty,settings.as_of),cost(o,more,settings.as_of)
                key=(o.product_id,more);candidate=(b-a,b,o.store_id,o,a)
                if key not in suggestions or candidate[:3]<suggestions[key][:3]:suggestions[key]=candidate
            for (pid,more),(extra,amount,sid,o,before) in sorted(suggestions.items()):
                st.markdown('**'+short_name(product_byid[pid].name)+f' · {cart[pid]} → {more}개**')
                st.caption(f'{store_byid[sid].name} 기준 {before:,} → {amount:,}원 ({extra:+,}원)')
                st.button(f'{more}개로 적용',key=f'extra_{sid}_{pid}',on_click=apply_quantity,args=(pid,more))
            if not suggestions:st.caption('추가로 적용할 증정 수량이 없습니다.')
        if received_snapshot and received_snapshot.observations:
            with st.expander('받은 자료와 확인 시각',expanded=False):
                st.dataframe(observation_rows(received_snapshot.observations,received_snapshot.stores),hide_index=True,width='stretch')
                if data_mode=='LIVE':
                    for notice in received_snapshot.messages:st.caption(notice)
        if data_mode=='TEST' and active_products:
            with st.expander('상품·행사 참고 자료',expanded=False):
                facts=product_provenance(provider.dataset,[p.id for p in active_products])
                rows=[{'상품':f['name'],'브랜드':f['brand'],'공개 참고가':f.get('reference_price'),
                       '공개 행사 표시':f.get('promotion') or '미확인','원본 시작일':f.get('start') or '미제공',
                       '원본 종료일':f.get('end') or '미제공','회원·카드·교차 조건':f.get('conditions') or '미확인',
                       '자료 확인 시각':f.get('retrieved_at') or '미제공','출처':f.get('source_page_url',f['source_url'])} for f in facts]
                st.dataframe(rows,hide_index=True,width='stretch',column_config={'출처':st.column_config.LinkColumn('출처',display_text='원문 보기')},alt='장바구니 실제 상품명과 행사 표시를 참고한 공개 자료')
                st.caption('참고가는 특정 매장의 확정 판매가가 아닙니다. 재고·점포별 취급과 판매가, 미확인 행사 기간·동일상품 증정 조건은 TEST 가정입니다. 실제 조건은 원본에서 미확인으로 보존합니다.')
        if data_mode=='LIVE':
            unlinked=[short_name(p.name)+': '+', '.join(b for b in brands if b not in {c.brand for c in active_links.get(p.id,())}) for p in active_products if any(b not in {c.brand for c in active_links.get(p.id,())} for b in brands)]
            if unlinked:st.caption('같은 상품 연결 미확인 — '+' / '.join(unlinked))
            st.caption('가격·정확한 재고·위치가 확인된 범위의 추천입니다. 방문 시 달라질 수 있습니다.')
            if not received_snapshot or not received_snapshot.observations:
                for notice in snapshot.messages:st.caption(notice)
