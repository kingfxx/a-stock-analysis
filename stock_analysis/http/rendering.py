"""HTML templates and interpolation; business payloads come from the stock service."""
from __future__ import annotations

from plotly import __version__ as plotly_version
from stock_analysis.http.assets import asset_path, asset_version
import html
import hashlib
import json
from stock_analysis import application as app


MOBILE_BOOTSTRAP = asset_path('mobile-bootstrap.js').read_text(encoding='utf-8')


def mobile_page(template: str) -> str:
    return template.replace('<!-- MOBILE_BOOTSTRAP -->', f'<script>{MOBILE_BOOTSTRAP}</script>')


TEMPLATE = mobile_page(asset_path('index.html').read_text(encoding='utf-8'))

RESEARCH_SIDEBAR_TEMPLATE = asset_path('research-sidebar.html').read_text(encoding='utf-8')

CHECKLIST_DISPLAY_VERSION = hashlib.sha256(asset_path('ai-checklist.js').read_bytes()).hexdigest()[:12]

def render_research_sidebar(page: str, template: str, *, nas_account=False) -> str:
    """Render the shared stock picker and research navigation for each page."""
    views = (('trend', '企业经营趋势', 'trend-panel'), ('business', '主营构成', 'business-panel'), ('statements', '财务分析', 'statements-panel'), ('notes', '投资笔记', 'notes-panel'), ('industry', '行业内对比', 'industry-panel'), ('maintenance', '后台维护', 'maintenance-panel'))
    if page in ('indices', 'portfolio'):
        items = [f'<a class="nav-link" data-view="{key}" href="/?tab={key}">{label}</a>' for key, label, _ in views]
        indices_current = ' aria-current="page"' if page == 'indices' else ''
        portfolio_current = ' aria-current="page"' if page == 'portfolio' else ''
        items[5:5] = [f'<a class="nav-link" href="/indices"{indices_current}>指数分析</a>',
                      f'<a class="nav-link" href="/portfolio"{portfolio_current}>持仓分析</a>']
        nav_role = ''
        filters = ''
        entity = ('当前指数', 'current-index-name', 'current-index-code', '指数分析', '当前指数、股票选择和研究视图')
        if page == 'portfolio':
            entity = ('账户', 'current-portfolio-name', 'current-portfolio-account', '持仓分析', '账户与研究视图')
    else:
        items = []
        for index, (key, label, panel) in enumerate(views):
            tabindex = '' if index == 0 else ' tabindex="-1"'
            items.append(f'<button id="{key}-tab" type="button" role="tab" aria-selected="{str(index == 0).lower()}" aria-controls="{panel}"{tabindex}>{label}</button>')
        items.insert(5, '<a id="indices-link" class="nav-link" href="/indices">指数分析</a>')
        items.insert(6, '<a class="nav-link" href="/portfolio">持仓分析</a>')
        nav_role = 'role="tablist"'
        filters = '<details id="industry-filter-details" class="industry-filter-details" hidden><summary>行业筛选</summary><div class="industry-filter-body"></div></details>\n  <details id="statement-filter-details" class="industry-filter-details statement-filter-details" open hidden><summary>财务筛选</summary><div class="statement-filter-body"></div></details>\n  <details id="business-filter-details" class="industry-filter-details business-filter-details" hidden><summary>主营筛选</summary><div class="business-filter-body"></div></details>'
        entity = ('当前标的', 'current-stock-name', 'current-stock-code', '—', '当前标的、股票选择和研究视图')
    caption, name_id, code_id, initial_name, aria_label = entity
    if nas_account:
        filters += '<a class="nav-link" href="/nas/account">NAS 会话</a>'
    return template.replace('__SIDEBAR_LABEL__', aria_label).replace('__ENTITY_CAPTION__', caption).replace('__ENTITY_NAME_ID__', name_id).replace('__ENTITY_CODE_ID__', code_id).replace('__ENTITY_NAME__', initial_name).replace('__ENTITY_CODE__', '—').replace('__NAV_ROLE__', nav_role).replace('__NAV_ITEMS__', ''.join(items)).replace('__FILTERS__', filters)

def research_sidebar(page: str, *, nas_account=False) -> str:
    return render_research_sidebar(page, RESEARCH_SIDEBAR_TEMPLATE, nas_account=nas_account)

PLOTLY_QUERY = 'v=' + plotly_version


def render_portfolio(*, nas_account=False) -> str:
    page = mobile_page(asset_path('portfolio.html').read_text(encoding='utf-8'))
    for name in ('portfolio.js', 'portfolio.css', 'portfolio-returns.js', 'portfolio-performance.js',
                 'portfolio-company.js', 'portfolio-manual.js', 'research-layout.css', 'research-theme.css',
                 'research-theme.js'):
        version = asset_version(asset_path(name).read_bytes())
        page = page.replace(f'"/{name}"', f'"/{name}?v={version}"')
    return page.replace('/plotly.min.js', '/plotly.min.js?' + PLOTLY_QUERY).replace(
        '__RESEARCH_SIDEBAR__', research_sidebar('portfolio', nas_account=nas_account))

def render_page(code: str, refresh: bool, *, nas_account=False, industry_entry=False, defer=False) -> str:
    if industry_entry and not refresh:
        code, payload, error = app.data.industry_entry_payload(code)
    elif defer and not refresh:
        code, payload, error = app.data.page_payload(code, refresh, defer=True)
    else:
        code, payload, error = app.data.page_payload(code, refresh)
    embedded = json.dumps(payload, ensure_ascii=False, allow_nan=False,
                          separators=(',', ':') if payload.get('dashboard_snapshot') else None).replace('<', r'\u003c')
    return TEMPLATE.replace('__RESEARCH_SIDEBAR__', research_sidebar('stock', nas_account=nas_account)).replace('__PAYLOAD__', embedded).replace('__CODE__', html.escape(code, quote=True)).replace('__ERROR__', html.escape(error))
