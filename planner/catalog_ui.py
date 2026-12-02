"""상품 검색·카탈로그 화면을 기존 표시와 사용자 확인 절차대로 렌더링한다.

모듈을 읽을 때 화면이나 조회를 실행하지 않는다. 제공자와 상태 콜백은
화면을 그리거나 사용자가 위젯을 실행할 때만 사용한다.
"""
import streamlit as st

from planner import app_state, catalog_data, product_art, providers, view_models


def product_card(name,spec,pid,price,button_key,callback,args,in_cart=False):
    """원래 상품 카드와 담을 수량·콜백 연결을 같은 키로 표시한다."""
    with st.container(border=True,height='stretch',key='product-card-'+button_key.replace(':','-')):
        st.image(str(product_art.icon_path(pid)),alt=name+' 구분용 그림',width=112)
        st.markdown('**'+view_models.short_name(name)+'**')
        # TEST 상품의 축약 규격도 기존 표시 규칙을 그대로 따른다.
        st.caption(view_models.item_spec(spec,pid))
        st.markdown(('**'+f'{price:,}원'+'**' if price is not None else '**가격 미확인**')+' · 참고가')
        # 실제 클릭 시 콜백이 이 위젯의 최신 수량을 읽는다.
        quantity_key='add_qty_'+button_key
        st.number_input('수량',min_value=1,max_value=12,value=1,step=1,key=quantity_key,
                        disabled=in_cart,persist_state='session',
                        help=view_models.short_name(name)+' 담을 수량 · 증정분을 포함해 받을 개수입니다.')
        st.button('담김' if in_cart else '담기',key=button_key,on_click=app_state.add_card_selection,args=(callback,args,quantity_key),
                  disabled=in_cart,width='stretch',icon=':material/check:' if in_cart else ':material/add:')


def render_catalog(provider,origin,brands,products,links,cart,data_mode):
    """전달받은 제공자로 상품 찾기 화면을 기존 위젯 순서와 키로 표시한다."""
    st.subheader('상품 둘러보기')
    saved_context=st.session_state.get('search_context')
    st.session_state.setdefault('search_keyword',saved_context[2] if saved_context else '')
    # 입력 도중 조회하지 않고 기존 검색 폼의 제출 시점에만 검색한다.
    with st.form('product_search',border=False):
        search_input,search_action=st.columns([4,1],gap='small',vertical_alignment='bottom')
        search_input.text_input('상품 이름',key='search_keyword',max_chars=80,placeholder='우유, 과자, 커피 등',persist_state='session')
        searched=search_action.form_submit_button('검색',key='search_button',width='stretch')
    if searched:
        app_state.reset_confirmation();keyword=st.session_state['search_keyword'].strip()
        with st.spinner('상품을 찾고 있습니다.'):
            st.session_state['search_result']=provider.search(keyword,origin,brands) if keyword else None
            st.session_state['search_context']=(origin,tuple(brands),keyword)
        if not keyword:st.warning('상품 이름을 입력해 주세요.')
    search=st.session_state.get('search_result');search_context=st.session_state.get('search_context')
    valid_search=search is not None and search_context and search_context[:2]==(origin,tuple(brands))
    if valid_search:
        st.button('전체 상품으로 돌아가기',key='clear_search',on_click=app_state.clear_search,type='tertiary')
        if data_mode=='LIVE':
            for notice in search.messages:st.caption(notice)
        if search.candidates:
            # 먼저 연결된 상품을 유지하여 중복 후보의 담김 판정을 바꾸지 않는다.
            linked_candidates=view_models.linked_candidate_products(links)
            grouped={brand:providers.group_search_candidates(c for c in search.candidates if c.brand==brand) for brand in brands}
            st.caption('참고가 · 점포 확정 판매가와 다를 수 있습니다.')
            for tab,(brand,groups) in zip(st.tabs([f'{brand} · {len(groups)}종' for brand,groups in grouped.items()]),grouped.items()):
                with tab:
                    if not groups:st.caption('받은 검색 결과가 없습니다.')
                    for offset in range(0,len(groups),3):
                        cards=st.columns(3,gap='small')
                        for column,group in zip(cards,groups[offset:offset+3]):
                            c=group[0];prices=[x.reference_price for x in group if x.reference_price and x.reference_price>0]
                            existing=linked_candidates.get(c.id)
                            in_cart=existing is not None and st.session_state.get('qty_'+existing,0)>0
                            with column:product_card(c.name,c.spec,c.seed_id,min(prices) if prices else None,
                                'search_add_'+c.id,app_state.add_candidate,(c.id,),in_cart)
            if data_mode=='LIVE' and products:
                with st.expander('다른 브랜드의 같은 상품 연결 (선택)'):
                    by_id={c.id:c for c in search.candidates};targets={p.id:p.name+' · '+p.spec for p in products}
                    st.selectbox('연결할 검색 상품',list(by_id),key='manual_candidate_id',
                        format_func=lambda id:by_id[id].brand+' · '+by_id[id].name+' · '+by_id[id].spec,on_change=app_state.reset_confirmation)
                    st.selectbox('연결할 장바구니 상품',list(targets),key='manual_link_target',format_func=targets.get,on_change=app_state.reset_confirmation)
                    st.checkbox('기존 상품과 용량·맛·포장 수가 같은 것을 확인했습니다',key='confirm_link')
                    st.button('같은 상품으로 연결',key='manual_link',on_click=app_state.link_selected_candidate,disabled=not st.session_state.get('confirm_link'))
        else:st.info('상품을 찾지 못했습니다. 다른 검색어로 다시 확인해 주세요.')
    elif search is not None:
        st.info('브랜드나 위치가 바뀌었습니다. 다시 검색해 주세요.')
    elif data_mode=='TEST':
        catalog=catalog_data.catalog_rows(provider.dataset)
        filters,pagination=st.columns([2,1],gap='small',vertical_alignment='bottom')
        category=filters.selectbox('상품 분류',('전체',)+tuple(dict.fromkeys(p['category'] for p in catalog)),key='catalog_category',on_change=app_state.reset_gallery_page,persist_state='session')
        visible=[p for p in catalog if category=='전체' or p['category']==category]
        # 공개 목록에서 고른 서로 다른 분류의 실제 상품 순서를 그대로 유지한다.
        pages=max(1,(len(visible)+11)//12)
        page=min(pages,max(1,st.session_state.get('catalog_page',1)))
        st.session_state['catalog_page']=page
        with pagination:
            with st.container(horizontal=True,wrap=False,vertical_alignment='center',gap='small',key='catalog-pagination'):
                st.button('이전 페이지',key='catalog_previous',icon=':material/chevron_left:',
                          width=44,wrap=False,help='이전 페이지',on_click=app_state.move_gallery_page,args=(-1,pages),disabled=page==1)
                st.markdown(f'**{page} / {pages}**',width='stretch',text_alignment='center')
                st.button('다음 페이지',key='catalog_next',icon=':material/chevron_right:',
                          width=44,wrap=False,help='다음 페이지',on_click=app_state.move_gallery_page,args=(1,pages),disabled=page==pages)
        st.caption(f'{len(visible)}종 · 상품 구분용 그림 · 참고가')
        for offset in range((page-1)*12,min(page*12,len(visible)),3):
            cards=st.columns(3,gap='small')
            for column,p in zip(cards,visible[offset:min(offset+3,page*12)]):
                with column:product_card(p['name'],p['spec'],p['id'],p['base_price'],'catalog_add_'+p['id'],
                    app_state.add_from_gallery,(p,),p['id'] in cart)
    else:st.caption('상품 이름을 검색해 시작하세요.')
