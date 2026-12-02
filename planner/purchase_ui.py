"""지도와 매장별 구매 체크·표·CSV 출력을 담당한다. 추천 금액은 변경하지 않는다."""
import csv
import hashlib
import io

import streamlit as st

from planner import journey_ui, map_component, purchase_panel
from planner.app_state import save_purchase_state
from planner.map_interactions import map_revision, next_map_stamp, validated_map_event
from planner.purchase_panel import apply_purchase_event, store_summaries
from planner.view_models import short_name, purchase_rows, grouped_purchase_rows
from legacy_v211.core.security.csv_cells import csv_cell


def interactive_purchase_map(points,paths,payload,state,context):
    """지도 선택을 현재 구매안에 연결하고 이미 처리한 입력의 재적용을 막는다."""
    context=payload['plan_id']+context+hashlib.sha256(repr(paths).encode()).hexdigest()
    stamp=next_map_stamp(map_revision(points,nonce=context),st.session_state.get('_purchase_map_stamp'))
    st.session_state['_purchase_map_stamp']=stamp
    revision=map_revision(points,nonce=context+str(stamp['generation']))
    js_key,_=journey_ui.map_keys()
    result=map_component.render_detailed_map(points,paths,js_key=js_key,key='purchase-detailed-map',height=480,
        revision=revision,selected_key=state['selected_store'],store_summaries=store_summaries(payload))
    processed=dict(st.session_state.get('_purchase_map_processed',{}))
    seen=[value.removeprefix('map:') for value in state['seen_events'] if value.startswith('map:')]
    seen.append(processed.get(revision,''))
    event=validated_map_event(getattr(result,'map_event',None),revision,points,seen=seen)
    if event and event['type']=='select_store':
        processed.pop(revision,None);processed[revision]=event['event_id']
        while len(processed)>16:processed.pop(next(iter(processed)))
        st.session_state['_purchase_map_processed']=processed
        next_state=apply_purchase_event(payload,dict(event_id='map:'+event['event_id'],plan_id=payload['plan_id'],
            type='select_store',store_id=event['key']),state)
        if next_state!=state:
            save_purchase_state(payload,next_state)
            st.rerun()
    st.session_state['last_detailed_map_provider']='카카오 지도' if js_key else 'OpenStreetMap'



def render_purchase_checklist(payload, state):
    """체크는 세션 메모로만 저장한다. 실제 구매·재고 차감 요청은 보내지 않는다."""
    # 함수는 매번 모듈에서 찾으므로 검사 대역과 현재 컴포넌트를 함께 반영한다.
    checklist = purchase_panel.render_purchase_panel(payload, state)
    next_state = apply_purchase_event(payload, getattr(checklist, 'purchase_event', None), state)
    if next_state != state:
        save_purchase_state(payload, next_state)
        st.rerun()
    st.caption('구매 체크는 이 세션의 메모입니다. 추천 금액·수량·재고를 바꾸지 않으며, 다른 구매안의 체크와 분리됩니다.')


def render_purchase_tables(plan, store_byid, product_byid, data_mode):
    """구매 행을 한 번만 만들고 같은 값을 매장 표와 CSV에 재사용한다."""
    rows = purchase_rows(plan, store_byid, product_byid)
    by_store = grouped_purchase_rows(rows, plan.lines)
    with st.expander('구매 목록을 표로 보기'):
        for i, sid in enumerate(plan.route, 1):
            store_rows = by_store.get(sid, [])
            with st.container(border=True):
                st.markdown(f'**{i}. {store_byid[sid].name}** · {sum(r["결제액 (원)"] for r in store_rows):,}원')
                st.dataframe([{'상품':short_name(r['상품']),'규격':r['규격'],'수량':r['받을 수량'],'행사':r['적용 행사'],'결제액 (원)':r['결제액 (원)']} for r in store_rows],hide_index=True,width='stretch')
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    # CSV 셀이 수식으로 해석되지 않도록 기존 이스케이프 규칙을 유지한다.
    writer.writerows({k:csv_cell(v) for k,v in row.items()} for row in rows)
    st.download_button('구매 목록 저장',stream.getvalue().encode('utf-8-sig'),f'구매계획_{data_mode}.csv','text/csv',icon=':material/download:')
