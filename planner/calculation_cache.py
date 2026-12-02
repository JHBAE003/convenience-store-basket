"""추천 엔진을 바꾸지 않고 동일한 입력의 계산 결과만 제한된 시간 동안 재사용한다."""
import streamlit as st
from planner.engine import solve
from planner.journey import solve_journey


@st.cache_data(show_spinner=False,ttl=300,max_entries=32)
def compare_plans(products,stores,offers,cart,settings,distance_matrix=None):
    """일반 추천: 상품·매장·행사·수량·설정·거리 자료가 같을 때만 재사용한다."""
    return solve(products,stores,offers,cart,settings,distance_matrix)



@st.cache_data(show_spinner=False,ttl=300,max_entries=24)
def compare_journey(products,stores,offers,cart,settings,journey,distance_matrix):
    """경로상 추천: 경유지와 거리표도 캐시 조건에 포함해 다른 경로와 섞지 않는다."""
    return solve_journey(products,stores,offers,cart,settings,journey,distance_matrix)

