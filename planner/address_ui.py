"""명시적으로 검색한 주소 후보를 고른다. 좌표 적용은 호출 화면이 담당한다."""
import hashlib
import streamlit as st
from planner.address_search import AddressSearchClient, AddressSearchError


def render_address_search(scope, *, rest_key='', proximity=None):
    identity = hashlib.sha256(rest_key.encode()).hexdigest()
    if st.session_state.get('_address_client_identity') != identity:
        st.session_state['_address_client'] = AddressSearchClient(rest_key=rest_key)
        st.session_state['_address_client_identity'] = identity
    client = st.session_state['_address_client']
    query_key = 'address_query_' + scope
    results_key = '_address_ui_results_' + scope
    message_key = '_address_ui_message_' + scope
    choice_key = 'address_result_' + scope
    with st.form('address_form_' + scope, border=False):
        st.text_input('주소·장소 이름', key=query_key, max_chars=100,
                      placeholder='예: 관악구청, 관악로 145', persist_state='session')
        submitted = st.form_submit_button('주소 검색', key='address_search_' + scope,
                                          icon=':material/search:', width='stretch')
    query = st.session_state.get(query_key, '').strip()
    fingerprint = (query, proximity, identity)
    if submitted:
        st.session_state.pop(results_key, None)
        st.session_state.pop(message_key, None)
        st.session_state.pop(choice_key, None)
        if not query:
            st.session_state[message_key] = (fingerprint, 'warning', '주소나 장소 이름을 입력해 주세요.')
        else:
            try:
                with st.spinner('주소를 찾고 있습니다.'):
                    items = client.search(query, proximity=proximity)
                st.session_state[results_key] = (fingerprint, items)
                if not items:
                    st.session_state[message_key] = (fingerprint, 'info',
                        '주소를 찾지 못했습니다. 도로명·건물명으로 다시 검색하거나 지도에서 선택해 주세요.')
            except AddressSearchError as exc:
                st.session_state[message_key] = (fingerprint, 'warning', str(exc))
    message = st.session_state.get(message_key)
    if message and message[0] == fingerprint:
        (st.warning if message[1] == 'warning' else st.info)(message[2])
    saved = st.session_state.get(results_key)
    selected = None
    if saved and saved[0] == fingerprint and saved[1]:
        by_id = {item.id: item for item in saved[1]}
        choice = st.selectbox('검색 결과 · 주소를 확인해 선택하세요', list(by_id),
            index=None, placeholder='검색 결과 선택', key=choice_key,
            format_func=lambda key: by_id[key].label + ' · ' + by_id[key].address)
        if choice in by_id:
            st.caption(by_id[choice].address)
        if st.button('이 주소 사용', key='address_use_' + scope, width='stretch',
                     disabled=choice not in by_id, icon=':material/location_on:'):
            selected = by_id[choice]
    if client.source.startswith('Photon'):
        st.caption('주소 검색: Photon · [© OpenStreetMap](https://www.openstreetmap.org/copyright). '
                   '검색 후보가 정확한 장소인지 확인해 주세요.')
    else:
        st.caption('주소 검색: 카카오 로컬 · 검색 결과의 주소를 확인해 주세요.')
    return selected
