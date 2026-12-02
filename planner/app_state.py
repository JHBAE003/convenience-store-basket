"""F020: 화면 배치와 분리한 세션 상태 콜백. 사용자 상태를 전역에 저장하지 않는다."""
import streamlit as st

from planner import providers
from planner.engine import MODES, Product, Settings
from planner.providers import BRANDS, link_conflict, query_context
from planner.purchase_panel import apply_purchase_event



def context_for(products, links):
    """현재 세션의 조회 조건만 묶어 다른 사용자 상태와 섞이지 않게 한다."""
    return query_context(st.session_state['data_mode'], products, links,
                         (st.session_state['origin_lat'],st.session_state['origin_lng']),
                         st.session_state['brands'])


def initialize():
    """기존 모드별 초기화 순서를 유지하고 상태 소유권을 현재 세션에 한정한다."""
    st.session_state.update(search_keyword='',confirm_link=False,force_refresh=False,dataset_revision='real-catalogue-v322',search_ui_revision='brand-cards-v1')
    test=st.session_state['data_mode']=='TEST'
    provider=providers.TestProvider() if test else providers.LiveProvider()
    if test:
        products,links,origin=provider.defaults()
        defaults=Settings(origin=origin,radius_km=2.0)
    else:
        products,links=(),{}
        defaults=Settings()
    st.session_state['distance_basis']='도보 경로' if test else '직선 거리 (참고)'
    for key in ('budget','strict_budget','max_stores','radius_km','route_limit_km','return_home','distance_weight','visit_weight'):
        st.session_state[key]=getattr(defaults,key)
    st.session_state.update(products=list(products),links=links,_provider=provider,snapshot=None,search_result=None,
                            origin_lat=defaults.origin[0],origin_lng=defaults.origin[1],brands=list(BRANDS),mode=MODES[2] if test else MODES[0])
    if test:
        for p in products:st.session_state['qty_'+p.id]=1
        st.session_state['snapshot']=provider.lookup(products,links,defaults.origin,BRANDS,context_for(products,links))


def switch_data_mode():
    """기존 전환 정리 규칙을 한곳에 두어 이전 모드 상태가 남지 않게 한다."""
    # 전환 전의 상품·좌표·결과·클라이언트·임시 캐시를 다음 모드로 넘기지 않는다.
    for key in list(st.session_state):
        if key!='data_mode':del st.session_state[key]
    initialize()


def apply_quantity(pid,quantity):
    """위젯 콜백에서 선택한 상품 수량만 현재 세션에 반영한다."""
    st.session_state['qty_'+pid]=quantity


def reset_confirmation():
    """검색 후보가 바뀌면 동일 상품 확인을 다시 받도록 상태를 지운다."""
    st.session_state['confirm_link']=False


def reset_gallery_page():
    """분류 변경 시 존재하지 않는 목록 페이지를 남기지 않는다."""
    st.session_state['catalog_page']=1


def move_gallery_page(delta,pages):
    """목록 화면과 분리해 페이지 상태를 유효한 범위로 제한한다."""
    st.session_state['catalog_page']=min(pages,max(1,st.session_state.get('catalog_page',1)+delta))


def add_card_selection(callback,args,quantity_key):
    """카드와 장바구니 변경 사이에서 허용 수량을 먼저 확인한다."""
    quantity=st.session_state.get(quantity_key,1)
    if type(quantity) is not int or not 1<=quantity<=12:
        st.session_state['add_message']='담을 수량을 1~12개로 지정해 주세요.'
        return
    callback(*args,quantity=quantity)


def add_from_gallery(product,quantity=1):
    """목록 상품을 기존 검색·후보 연결 절차로 보내 동작을 유지한다."""
    origin=(st.session_state['origin_lat'],st.session_state['origin_lng'])
    brands=st.session_state['brands']
    result=st.session_state['_provider'].search(product['name'],origin,brands)
    candidate=next((c for c in result.candidates if c.seed_id==product['id']),None)
    if candidate is None:
        st.session_state['add_message']='비교할 브랜드를 선택한 뒤 다시 담아 주세요.';return
    st.session_state.update(search_result=result,search_context=(origin,tuple(brands),product['name']),
                            search_keyword=product['name'],confirm_link=False)
    add_candidate(candidate.id,quantity=quantity)


def add_candidate(candidate_id,target='__new__',quantity=1):
    """기존 동일 상품 확인·브랜드 충돌 규칙을 현재 세션 안에서 적용한다."""
    result=st.session_state.get('search_result')
    candidate=next((c for c in result.candidates if c.id==candidate_id),None) if result else None
    if candidate is None:return
    products=st.session_state['products'];links=st.session_state['links']
    existing_pid=next((pid for pid,cs in links.items() if any(c.id==candidate.id for c in cs)),None)
    if existing_pid:
        st.session_state['qty_'+existing_pid]=max(quantity,st.session_state.get('qty_'+existing_pid,0))
        st.session_state['add_message']='이미 담은 상품입니다. 장바구니에서 수량을 변경할 수 있습니다.'
        return
    if target!='__new__':
        if not st.session_state.get('confirm_link'):
            st.session_state['add_message']='용량·맛·포장 수가 같은 상품인지 확인한 뒤 체크해 주세요.';return
        if any(c.brand==candidate.brand for c in links.get(target,())):
            st.session_state['add_message']='한 상품에는 브랜드별 후보 하나만 연결합니다. 다른 후보는 새 상품으로 담아 주세요.';return
        if any(link_conflict(c,candidate) for c in links.get(target,())):
            st.session_state['add_message']='용량·맛·포장 정보가 충돌해 같은 상품으로 연결할 수 없습니다.';return
        links[target].append(candidate)
        st.session_state['qty_'+target]=max(quantity,st.session_state.get('qty_'+target,0))
    else:
        pid=candidate.seed_id or candidate.id
        if not any(p.id==pid for p in products):
            if len(products)>=6:
                st.session_state['add_message']='상품은 최대 6종입니다. 장바구니를 비운 뒤 다시 담아 주세요.';return
            products.append(Product(pid,candidate.name,candidate.spec));links[pid]=[]
        # 같은 합성 상품 ID를 제공하는 파일 데이터는 브랜드가 달라도 같은 규격임을 안다.
        # LIVE 후보는 이 ID가 없으므로 기존 사용자 확인 절차를 사용한다.
        matched=[c for c in result.candidates if c.seed_id==candidate.seed_id and c.spec==candidate.spec] if candidate.seed_id else [candidate]
        for c in matched:
            if not any(old.brand==c.brand for old in links[pid]):links[pid].append(c)
        st.session_state['qty_'+pid]=max(quantity,st.session_state.get('qty_'+pid,0))
    st.session_state['snapshot']=None
    st.session_state['add_message']='장바구니에 반영했습니다. 가격·재고 확인 버튼으로 조회해 주세요.'


def link_selected_candidate():
    """수동 연결 위젯의 선택값을 기존 후보 추가 절차로 전달한다."""
    add_candidate(st.session_state['manual_candidate_id'],st.session_state['manual_link_target'])


def clear_cart():
    """상품과 연결·조회 상태를 함께 비워 오래된 구매안을 남기지 않는다."""
    for p in st.session_state['products']:st.session_state.pop('qty_'+p.id,None)
    st.session_state.update(products=[],links={},snapshot=None)
    st.session_state.pop('manual_link_target',None)


def open_comparison():
    """화면 이동과 조회 요청을 함께 기록해 다음 실행에서 처리한다."""
    st.session_state['workspace_view']='추천·경로'
    st.session_state['compare_requested']=True


def open_cart():
    """버튼 콜백이 현재 세션의 작업 화면만 바꾸게 한다."""
    st.session_state['workspace_view']='장바구니'


def reset_plan_choice():
    """조건 변경 뒤 기존 구매안 선택을 다시 결정하도록 표시한다."""
    st.session_state['_reset_plan_choice']=True


def clear_search():
    """검색과 목록 필터 상태를 함께 초기화해 화면의 의미를 맞춘다."""
    st.session_state.update(search_keyword='',search_result=None,search_context=None,catalog_category='전체',catalog_page=1,confirm_link=False)


def remove_product(pid):
    """상품 삭제 시 연결·수량·조회 결과도 함께 정리한다."""
    st.session_state['products']=[p for p in st.session_state['products'] if p.id!=pid]
    st.session_state['links'].pop(pid,None)
    st.session_state.pop('qty_'+pid,None)
    st.session_state.pop('manual_link_target',None)
    st.session_state['snapshot']=None


def save_purchase_state(payload,state):
    """구매 체크를 세션별 구매안 8개까지만 보관해 공유 상태와 누적을 막는다."""
    states=dict(st.session_state.get('_purchase_states',{}))
    states.pop(payload['plan_id'],None)
    states[payload['plan_id']]=state
    while len(states)>8:states.pop(next(iter(states)))
    st.session_state['_purchase_states']=states
    st.session_state['last_purchase_payload']=payload
    st.session_state['last_purchase_checked']=state['checked']
    st.session_state['last_purchase_selected_store']=state['selected_store']


def purchase_state_for(payload):
    """선택 구매안에 맞는 체크만 복원해 다른 구매안의 상태와 분리한다."""
    previous=st.session_state.get('_purchase_states',{}).get(payload['plan_id'],{})
    state=apply_purchase_event(payload,None,previous)
    save_purchase_state(payload,state)
    return state
