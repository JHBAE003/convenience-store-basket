"""공개 실행본의 지도는 OpenStreetMap으로 고정한다."""
import streamlit as st

LOCAL_VERSION = False


def map_keys():
    """웹 지도와 주소 검색에 카카오 키를 전달하지 않는다."""
    return '', ''


def startup_map_choice():
    """이전 세션에서 남아 있을 수 있는 온라인 경로 선택을 초기화한다."""
    st.session_state['use_online_walk'] = False
    for key in ('_online_requested', '_online_result', '_map_key_conflict',
                '_runtime_kakao_js_key', '_runtime_kakao_key_input',
                '_runtime_map_key_source', '_runtime_map_provider_choice'):
        st.session_state.pop(key, None)
