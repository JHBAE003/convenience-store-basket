"""F020: 공개 TEST 파일 조회만 캐시한다. 공급자·사용자 상태·LIVE 결과는 저장하지 않는다."""
from pathlib import Path

import streamlit as st

from planner.test_data import TestDataset


def _dataset_key(dataset):
    """매번 파일 상태를 확인해 다른 DB와 수정된 DB의 캐시를 구별한다."""
    path = Path(dataset.path).resolve()
    stat = path.stat()
    return str(path), stat.st_mtime_ns, stat.st_size


@st.cache_data(show_spinner=False, max_entries=8)
def _catalog_rows(path, modified_ns, size):
    # 연결 객체는 공유하지 않고 캐시가 비어 있을 때 읽기 전용 연결을 열고 닫는다.
    return TestDataset(path).catalog()


@st.cache_data(show_spinner=False, max_entries=8)
def _store_source_rows(path, modified_ns, size):
    return TestDataset(path).stores()


@st.cache_data(show_spinner=False, max_entries=32)
def _product_provenance(path, modified_ns, size, product_ids):
    return TestDataset(path).provenance(product_ids)


def catalog_rows(dataset):
    """각 호출자가 별도 사전 복사본을 받도록 데이터 캐시를 통과시킨다."""
    return _catalog_rows(*_dataset_key(dataset))


def store_source_rows(dataset):
    """점포 원본 행을 반환해 출처 요약의 기존 표시 규칙을 유지한다."""
    return _store_source_rows(*_dataset_key(dataset))


def product_provenance(dataset, product_ids):
    """파일 식별 정보와 상품 ID 쿼리를 모두 포함해 출처 캐시를 구별한다."""
    return _product_provenance(*_dataset_key(dataset), tuple(product_ids))
