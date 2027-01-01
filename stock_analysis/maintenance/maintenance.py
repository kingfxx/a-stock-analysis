"""Local database inventory and explicitly requested space compaction."""
from __future__ import annotations

from datetime import datetime, timezone
from threading import Lock
from time import monotonic
import shutil
import sqlite3
import tempfile

from stock_analysis.maintenance.sqlite_sizes import physical_sizes
from stock_analysis.infrastructure.idle_cache import IDLE_SECONDS


def compact_database(db, validate):
    """VACUUM outside a transaction, while holding an exclusive SQLite lock."""
    with db.connection():
        pass  # Validate the project schema before opening an autocommit connection.
    conn=sqlite3.connect(db.path.resolve().as_uri()+'?mode=rw',uri=True,timeout=1,isolation_level=None)
    conn.row_factory=sqlite3.Row
    try:
        if conn.execute('PRAGMA journal_mode').fetchone()[0]!='delete':
            raise ValueError('当前仅支持回滚日志模式的数据库空间整理')
        conn.execute('PRAGMA synchronous=FULL')
        conn.execute('PRAGMA locking_mode=EXCLUSIVE')
        conn.execute('BEGIN EXCLUSIVE')
        validate(conn)
        before=db.path.stat().st_size
        required=2*before
        for folder in (db.path.parent,tempfile.gettempdir()):
            if shutil.disk_usage(folder).free<required:
                raise ValueError('数据库目录或临时目录磁盘空间不足，需至少预留当前数据库大小的两倍空闲空间')
        if conn.execute('PRAGMA quick_check').fetchone()[0]!='ok' or conn.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('数据库完整性检查未通过，未执行空间整理')
        conn.execute('COMMIT')  # EXCLUSIVE locking mode retains the lock until close.
        conn.execute('VACUUM')
        if conn.execute('PRAGMA quick_check').fetchone()[0]!='ok' or conn.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('整理后完整性检查未通过，请检查后台日志')
        after=db.path.stat().st_size
        return {'before_bytes':before,'after_bytes':after,'released_bytes':max(0,before-after),
                'free_bytes':conn.execute('PRAGMA freelist_count').fetchone()[0]*conn.execute('PRAGMA page_size').fetchone()[0]}
    finally:
        conn.close()

DESCRIPTIONS={
 'market_trading_calendar':('市场数据','当前已核验的沪深 A 股交易日期，每日一行'),
 'market_trading_calendar_state':('市场数据','当前交易日历的覆盖、来源与核验记录'),
 'portfolio_accounts':('持仓分析','券商账户及建立时间'),
 'portfolio_snapshots':('持仓分析','券商同日资金与持仓快照、原件哈希及修订关系'),
 'portfolio_revaluation_snapshots':('持仓分析','本地收盘估算快照、券商仓位依据及保存的报价结果'),
 'portfolio_reference_revision':('持仓分析','持仓本地行情、估值、分红和行业引用的缓存版本'),
 'portfolio_performance_revision':('持仓分析','持仓盈亏的成交、快照、证券行情和 ETF 分红缓存版本'),
 'portfolio_snapshot_positions':('持仓分析','各版持仓快照的证券数量、成本、市值和盈亏'),
 'portfolio_ledger_entries':('持仓分析','券商历史成交、银证转账和其他业务事件、导入来源及重复关联'),
 'portfolio_historical_closes':('持仓分析','清仓股票人民币未复权日收盘价、修订与腾讯来源页引用'),
 'etf_pcf_snapshots':('ETF','ETF 申赎清单及生效日修订'),
 'etf_pcf_components':('ETF','ETF 篮子证券与现金替代明细'),
 'xueqiu_rankings':('雪球热度','沪深24小时完整榜单及实取时间'),
 'xueqiu_author_keys':('雪球热度','匿名作者密钥版本指纹'),
 'xueqiu_author_profiles':('雪球热度','按雪球用户 ID 保存最近观测的公开昵称与来源'),
 'xueqiu_posts':('雪球热度','讨论元数据与修订'),
 'xueqiu_coverage':('雪球热度','每日窗口覆盖证据'),
 'xueqiu_sentiment_versions':('雪球热度','逐帖分类的模型与口径版本'),
 'xueqiu_sentiment_batches':('雪球热度','逐帖模型批次、执行状态和实际用量'),
 'xueqiu_post_sentiment':('雪球热度','帖子分类、短理由和覆盖状态'),
 'xueqiu_sentiment_inputs':('雪球热度','等待分类的临时清洗正文'),
 'etf_daily_shares':('ETF','沪深 ETF 每日总份额与来源精度'),
 'etf_daily_prices':('ETF','ETF 未复权日行情、成交额及来源扩展字段'),
 'etf_cash_dividend_events':('ETF','ETF 逐笔现金分红、发放日及来源版本'),
 'collection_operations':('运行与配置','公共采集整次启动、范围、状态和简短结果；保留行业数字运行身份'),
 'research_shipping_rate_points':('行业研究','CCFI/SCFI周月综合及航线事实、统计区间、来源质量与真实修订'),
 'research_shipping_report_metrics':('行业研究','海控正式财报累计收入和箱量、范围、单位及解析页引用'),
 'research_shipping_forecast_versions':('行业研究','海控目标季度模型和三情景不可改写快照，含输入版本及训练截止'),
 'research_aluminum_forecast_versions':('行业研究','中国铝业和云铝股份三情景利润与股息预测不可改写快照'),
 'research_shipping_industry_metrics':('行业研究','港口全国/沿海/内河吞吐量，指标月、报告月、披露日及来源修订'),
 'market_indicator_observations':('市场指标','市场拥挤度、收盘点位和两类亿元成交额；独立来源通道、真实取得时间及修订'),
 'collection_schedule_slots':('运行与配置','定时槽位领取、领域运行引用、崩溃待恢复及真实执行时间'),
 'collection_rate_limits':('运行与配置','按采集任务及真实提供方保存的限速参数；updated_at为真实配置更新时间'),
 'collection_schedules':('运行与配置','各模块多日程的稳定身份、开关、时区、规则/范围参数、删除标志和真实配置更新时间'),
 'business_segment_versions':('个股数据','主营构成报告期完整结构化版本、真实修订及来源批次；不保存原始JSON'),
 'business_segment_items':('个股数据','主营构成行业、产品、地区明细；十进制原值及精确来源页引用'),
 'index_price_definitions':('指数数据','指数点位来源字段、点数单位、采样频率及缺值规则的版本定义'),
 'index_price_series':('指数数据','宽基、行业、策略共用的点位序列身份；提供方、频率及收益口径独立'),
 'index_price_observations_read':('指数数据','紧凑行情的日期/hash/来源时间逻辑读取视图，溯源按codec展开，无额外业务副本'),
 'index_price_observations':('指数数据','指数OHLC及交易字段，每序列日期一行；字段来源、同行估算标记/依赖和真实取得/写入时间，修订仅计数'),
 'collection_batches':('运行与配置','公共真实数据分段、排队/领取/复用、父运行与业务同步引用、范围和独立覆盖判定'),
 'collection_sources':('运行与配置','公共逐次请求来源；归档保留双哈希，个股及拥挤度日更按授权仅登记 metadata-only 请求结果'),
 'collection_source_archive_members':('运行与配置','公共响应文件与月度归档包成员的映射及校验信息'),
 'collection_provider_state':('运行与配置','公共来源共享请求预算、拒绝原因及跨任务冷却截止时间'),
 'market_trade_snapshot':('行业数据','全市场交易日快照：东财原值、历史合成及经停牌和股本校验的参考价估值；含价格、股本、市值及估值，当前仅季末'),
 'market_cap_latest':('行业数据','东财、经验证停牌参考价、普通历史合成及旧同日市值依次读取的逻辑视图'),
 'index_identities':('指数数据','带发布体系命名空间的稳定指数身份'),
 'index_catalog':('指数数据','指数名称、类别、行业体系与层级、父级及历史有效期；未知期明确标记'),
 'index_provider_codes':('指数数据','指数提供方原始代码与稳定身份的有效期映射'),
 'index_metric_definitions':('指数数据','估值序列字段、统计方法、利润期间、单位和证据的版本定义'),
 'index_valuation_series':('指数数据','指数估值序列身份：指数、提供方、口径、频率及定义版本；整数 ID 供事实引用'),
 'index_read_revisions':('指数数据','Index chart cache revision; incremented only by committed index valuation, index point, catalog, definition, sequence and industry taxonomy changes'),
 'index_valuation_observations':('指数数据','整数序列 ID 引用的指数估值事实、原始来源及真实修订版本'),
 'sovereign_yield_observations':('宏观数据','中美国债收益率与GDP年增率日度原值、来源修订及真实写入时间'),
 'instruments':('个股数据','股票代码、交易所、名称及预生成的全拼和首字母检索键'),
 'financial_reports':('个股数据','新浪关键指标和三表原始财报，按公司及报告期逐条无损压缩保存'),
 'stock_announcement_identities':('个股数据','股票对应巨潮组织标识及身份来源、查询和真实更新时间'),
 'stock_announcement_metadata':('个股数据','巨潮公告结构化元数据及真实修订版本；不保存原文/PDF'),
 'report_disclosure_dates':('个股数据','公告候选推导的报告期首次披露/最新已知修订日期和版本状态'),
 'raw_daily_prices':('个股数据','不复权日线行情及来源记录'),
 'market_quarterly_prices':('行业数据','当前沪深名单回溯的季末交易日未复权收盘价；仅季末稀疏数据，不加入个股关注列表'),
 'market_price_sources':('行业数据','全市场季末股价及交易日历的查询参数、gzip 来源响应、哈希和采集时间'),
 'market_price_batches':('运行与配置','全市场季末未复权价格导入批次、名单版本、范围及覆盖报告'),
 'adjusted_daily_prices':('个股数据','各版本复权日线价格'),
 'adjusted_price_versions':('个股数据','复权价格版本及覆盖范围'),
 'valuation_observations':('个股数据','市值、估值、股息率等时点观测'),
 'dividend_events':('个股数据','分红方案及实施事件'),
 'stock_fact_revisions':('个股数据','个股已修订事实的旧版本，关联原同步运行和取得时间'),
 'financing_daily':('个股数据','融资融券日度数据'),
 'shareholder_observations':('个股数据','股东户数观测及公告信息'),
 'industry_snapshots':('个股数据','个股历史行业分类快照'),
 'sw_financial_facts':('行业数据','全市场轻量财务：六项金额、每股指标、加权 ROE、来源毛利率、股息率和公告日期，含修订版本'),
 'market_financial_income':('行业数据','全 A 股东财摘要利润表全部返回字段、来源引用及真实修订版本'),
 'market_financial_balance':('行业数据','全 A 股东财摘要资产负债表全部返回字段、来源引用及真实修订版本'),
 'market_financial_cashflow':('行业数据','全 A 股东财摘要现金流量表全部返回字段、来源引用及真实修订版本'),
 'market_financial_performance':('行业数据','全 A 股东财业绩指标全部返回字段（含每股指标、加权 ROE）、来源及真实修订版本'),
 'market_financial_industry':('行业数据','行业页面最新东财财务及每股净资产逻辑视图；不存储副本，不含行业或周期计算'),
 'market_financial_batches':('运行与配置','旧全市场财务报告期批次；新采集批次使用 collection_batches'),
 'market_financial_sources':('行业数据','迁移前全市场财务分页来源；新来源登记在 collection_sources'),
 'sw_financial_provenance':('行业数据','共享财务来源说明；明细通过来源 ID 引用'),
 'sw_cap_facts':('行业数据','公司季末总市值明细，含来源与修订版本'),
 'sw_cap_provenance':('行业数据','共享市值来源说明；明细通过来源 ID 引用'),
 'sw_industry_cap_quarters':('行业数据','由全市场交易快照生成的三级行业季度市值汇总及覆盖家数，按输入版本审计'),
 'sw_industries':('行业数据','申万三级行业分类及父子关系'),
 'sw_imports':('行业数据','行业采集批次、来源清单、成员导入及快照汇总审计版本'),
 'sw_memberships':('行业数据','行业成分公司名单、分类版本及上市日期；上市日期可引用旧或公共来源'),
 'sw_listing_sources':('行业数据','上市日期共享来源响应、字段定义及采集时间'),
 'sw_membership_checks':('运行与配置','全市场任务前每日名单检查、结果及失败记录'),
 'sw_membership_history':('行业数据','来源提供的历史分类变更'),
 'sw_cap_quarter_rosters':('行业数据','固定季度成员版本、实际季末交易日和统计口径'),
 'sw_cap_quarter_members':('行业数据','固定季度的公司及行业归属'),
 'ai_analysis_runs':('分析与财报','Checklist、经营判断及历史分析任务、结果、联网来源、用量'),
 'ai_analysis_snapshots':('分析与财报','分析输入快照及质量、本地来源信息（联网来源随任务结果保存）'),
 'ai_analysis_preferences':('运行与配置','模型及分析配置'),
 'company_report_documents':('分析与财报','正式财报 PDF 的版本、路径、哈希和披露信息'),
 'company_report_parses':('分析与财报','财报解析版本、页数和质量信息'),
 'company_report_facts':('分析与财报','财报主题提取结果及版本'),
 'sync_runs':('运行与配置','个股数据采集任务及执行结果'),
 'sync_state':('运行与配置','采集覆盖范围、检查时间及成功版本'),
 'schema_migrations':('运行与配置','数据库结构迁移记录及校验值'),
 'report_overrides':('个股数据','财报科目人工修正值及来源'),
 'legacy_imports':('运行与配置','旧数据文件导入记录'),
 'legacy_valuation_snapshots':('个股数据','旧估值月度快照及计算口径'),
 'price_version_leases':('运行与配置','价格版本使用租约及到期时间'),
 'stock_groups':('运行与配置','股票分组及排列顺序'),
 'stock_group_members':('运行与配置','分组内股票及顺序'),
 'stock_picker_preferences':('运行与配置','股票选择器偏好'),
 'stock_recent_views':('运行与配置','最近浏览的股票'),
 'stock_unfollowed':('运行与配置','已取消关注的股票及取消时间；来源数据继续保留'),
 'stock_unfollowed_groups':('运行与配置','取消关注前的分组归属及顺序，用于恢复关注'),
 'stock_cleanup_runs':('运行与配置','未关注股票清理的提交记录、范围、备份及结果；用于中断恢复'),
}
TIME_COLUMNS=('updated_at','obtained_at','archived_at','checked_at','completed_at','finished_at','started_at','validated_at',
              'captured_at','imported_at','applied_at','viewed_at','created_at','unfollowed_at','written_at')
PARENT_TIMES={
 'xueqiu_author_profiles':('collection_sources','source_id','id','obtained_at'),
 'etf_pcf_components':('etf_pcf_snapshots','snapshot_id','id','updated_at'),
 'portfolio_snapshot_positions':('portfolio_snapshots','snapshot_id','id','imported_at'),
 'business_segment_items':('business_segment_versions','version_id','id','obtained_at'),
 'stock_unfollowed_groups':('stock_unfollowed','instrument_id','instrument_id','unfollowed_at'),
 'adjusted_daily_prices':('adjusted_price_versions','version_id','id','created_at'),
 'industry_snapshots':('sync_runs','run_id','id','finished_at'),
 'sw_financial_facts':('sw_imports','import_id','id','obtained_at'),
 'stock_announcement_identities':('collection_sources','source_id','id','obtained_at'),
 'stock_announcement_metadata':('collection_sources','source_id','id','obtained_at'),
 'report_disclosure_dates':('sync_runs','run_id','id','finished_at'),
 'sw_cap_facts':('sw_imports','import_id','id','obtained_at'),
 'sw_industry_cap_quarters':('sw_imports','import_id','id','obtained_at'),
 'sw_memberships':('sw_imports','import_id','id','obtained_at'),
 'sw_membership_history':('sw_imports','import_id','id','obtained_at'),
 'sw_cap_quarter_rosters':('sw_imports','member_import_id','id','obtained_at'),
}


def quote(name):
    return '"'+name.replace('"','""')+'"'


def table_time(conn, name, columns):
    xueqiu_times = {'xueqiu_posts':'updated_us','xueqiu_post_sentiment':'updated_us',
                    'xueqiu_sentiment_versions':'created_us','xueqiu_sentiment_inputs':'queued_us'}
    xueqiu_time = xueqiu_times.get(name)
    if xueqiu_time in columns:
        from stock_analysis.domains.xueqiu.codec import decode_time
        latest = conn.execute(f'SELECT max({xueqiu_time}) FROM {quote(name)}').fetchone()[0]
        return decode_time(latest), xueqiu_time+'（UTC 微秒）'
    if name == 'xueqiu_sentiment_batches':
        from stock_analysis.domains.xueqiu.codec import decode_time
        latest = conn.execute('SELECT max(coalesce(finished_us,started_us)) FROM xueqiu_sentiment_batches').fetchone()[0]
        return decode_time(latest), 'finished_us／started_us（UTC 微秒）'
    if name in ('market_trading_calendar','market_trading_calendar_state'):
        row=conn.execute('SELECT checked_at FROM market_trading_calendar_state WHERE id=1').fetchone()
        return row[0] if row else None, 'market_trading_calendar_state.checked_at'
    if name=='sovereign_yield_observations':
        value=conn.execute('SELECT max(f.updated_at),max(s.obtained_at) FROM sovereign_yield_observations f '
            'LEFT JOIN collection_sources s ON s.id=f.source_id').fetchone()
        times=[v for v in value if v]
        return max(times,key=lambda v:datetime.fromisoformat(v),default=None),'updated_at, collection_sources.obtained_at'
    if name in ('index_price_observations','index_price_observations_read') and (name.endswith('_read') or 'obtained_at' not in columns):
        from stock_analysis.domains.indices.index_price_codec import decode_time
        integer,text,obtained=conn.execute("SELECT max(CASE WHEN typeof(f.updated_at)='integer' THEN f.updated_at END),max(CASE WHEN typeof(f.updated_at)='text' THEN f.updated_at END),max(s.obtained_at) FROM index_price_observations f JOIN collection_sources s ON s.id=f.source_id").fetchone()
        values=[v for v in (decode_time(integer),text,obtained) if v]
        return max(values,key=lambda v:datetime.fromisoformat(v),default=None),'updated_at（整数微秒解码）, collection_sources.obtained_at'
    if name=='sw_memberships':
        values=conn.execute('SELECT max(i.obtained_at),max(s.obtained_at),max(cs.obtained_at) FROM sw_memberships m '
            'JOIN sw_imports i ON i.id=m.import_id LEFT JOIN sw_listing_sources s ON s.id=m.listing_source_id '
            'LEFT JOIN collection_sources cs ON cs.id=m.collection_source_id').fetchone()
        return max((v for v in values if v),default=None),'名单导入、旧上市日期来源或 collection_sources.obtained_at（公共来源）'
    fields=[c for c in TIME_COLUMNS if c in columns]
    if fields:
        # Take max over the separate non-null aggregates.
        values=conn.execute('SELECT '+','.join(f'max({quote(c)})' for c in fields)+' FROM '+quote(name)).fetchone()
        return max((v for v in values if v),default=None),', '.join(fields)
    if name=='sw_cap_quarter_members':
        value=conn.execute('SELECT max(i.obtained_at) FROM sw_cap_quarter_members m '
            'JOIN sw_cap_quarter_rosters r ON r.quarter=m.quarter JOIN sw_imports i ON i.id=r.member_import_id').fetchone()[0]
        return value,'季度名单关联的采集批次时间'
    if name in ('sw_financial_provenance','sw_cap_provenance'):
        facts='sw_financial_facts' if name=='sw_financial_provenance' else 'sw_cap_facts'
        value=conn.execute(f'SELECT max(i.obtained_at) FROM {name} p '
            f'JOIN {facts} f ON f.provenance_id=p.id JOIN sw_imports i ON i.id=f.import_id').fetchone()[0]
        return value,('财务' if name=='sw_financial_provenance' else '市值')+'明细关联的采集批次时间'
    if name in PARENT_TIMES:
        parent,child_key,parent_key,column=PARENT_TIMES[name]
        value=conn.execute(f'SELECT max(p.{quote(column)}) FROM {quote(name)} c JOIN {quote(parent)} p '
                           f'ON c.{quote(child_key)}=p.{quote(parent_key)}').fetchone()[0]
        return value,f'{parent}.{column}（关联批次）'
    return None,'未记录写入时间'


class MaintenanceService:
    def __init__(self, db, *, clock=None):
        self.db=db;self._lock=Lock();self._snapshot=None;self._at=0
        self._clock=clock or monotonic
        self._used=0

    def expire_idle(self):
        if not self._lock.acquire(blocking=False):
            return 0
        try:
            if self._snapshot is not None and self._clock()-self._used>=IDLE_SECONDS:
                self._snapshot=None
                return 1
            return 0
        finally:
            self._lock.release()

    def read(self, refresh=False):
        with self._lock:
            self._used=self._clock()
            if self._snapshot and not refresh and self._clock()-self._at<60:
                return self._snapshot
            data=self._read()
            self._snapshot=data;self._at=self._clock()
            return data

    def _read(self):
        with self.db.connection() as conn:
            objects=[dict(r) for r in conn.execute("SELECT name,type,tbl_name,rootpage FROM sqlite_master "
                                                 "WHERE type IN ('table','index') ORDER BY name")]
            views=[]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='view' ORDER BY name"):
                name=row['name']
                columns=[r['name'] for r in conn.execute('PRAGMA table_info('+quote(name)+')')]
                updated,basis=table_time(conn,name,columns)
                category,description=DESCRIPTIONS.get(name,('其他','尚未登记用途'))
                views.append({'name':name,'category':category,'description':description,
                              'updated_at':updated,'time_basis':basis,'total_bytes':0})
            page_size=conn.execute('PRAGMA page_size').fetchone()[0]
            page_count=conn.execute('PRAGMA page_count').fetchone()[0]
            free_bytes=conn.execute('PRAGMA freelist_count').fetchone()[0]*page_size
            sizes,method=physical_sizes(conn,self.db.path)
            indexes={}
            for obj in objects:
                if obj['type']=='index':
                    indexes.setdefault(obj['tbl_name'],[]).append(obj['name'])
            tables=[]
            for obj in objects:
                if obj['type']!='table':continue
                name=obj['name'];category,description=DESCRIPTIONS.get(name,('其他','尚未登记用途'))
                columns=[r['name'] for r in conn.execute(f'PRAGMA table_info({quote(name)})')]
                count=conn.execute('SELECT count(*) FROM '+quote(name)).fetchone()[0]
                updated,basis=table_time(conn,name,columns)
                table_bytes=sizes.get(name);index_names=indexes.get(name,[])
                index_bytes=sum(sizes.get(i,0) for i in index_names) if method!='unavailable' else None
                total=table_bytes+index_bytes if table_bytes is not None and index_bytes is not None else None
                tables.append({'name':name,'category':category,'description':description,'rows':count,
                    'table_bytes':table_bytes,'index_bytes':index_bytes,'total_bytes':total,
                    'index_count':len(index_names),'column_count':len(columns),'updated_at':updated,'time_basis':basis})
            allocated=sum(r['total_bytes'] or 0 for r in tables) if method!='unavailable' else None
            summary={'database_path':str(self.db.path),'database_bytes':page_size*page_count,
                'free_bytes':free_bytes,'page_size':page_size,'schema_version':conn.execute('PRAGMA user_version').fetchone()[0],
                'journal_mode':conn.execute('PRAGMA journal_mode').fetchone()[0],'sqlite_version':sqlite3_version(conn),
                'table_count':len(tables),'row_count':sum(r['rows'] for r in tables),
                'table_bytes':sum(r['table_bytes'] or 0 for r in tables) if allocated is not None else None,
                'index_bytes':sum(r['index_bytes'] or 0 for r in tables) if allocated is not None else None,
                'system_bytes':max(0,page_size*page_count-free_bytes-allocated) if allocated is not None else None,
                'size_method':method}
        backup_root=self.db.path.parent/'backups'
        backups=list(backup_root.glob('*.sqlite3'))+list((backup_root/'stock_cloud_bkp').glob('*.sqlite3'))
        entries=[(p,p.stat()) for p in backups]
        latest=max(entries,key=lambda pair:pair[1].st_mtime,default=None)
        summary['backups']={'count':len(entries),'total_bytes':sum(s.st_size for _,s in entries),
            'latest':{'name':latest[0].name,'bytes':latest[1].st_size,
                      'created_at':datetime.fromtimestamp(latest[1].st_mtime,timezone.utc).isoformat()} if latest else None}
        return {'generated_at':datetime.now(timezone.utc).isoformat(),'summary':summary,'tables':tables,'views':views,
            'notes':['大小按已分配 SQLite 页统计，包含页内空余；表与索引分别列出。',
                     '记录数包含保留的历史版本；不同表的记录不能简单视为公司数。',
                     '更新时间来自已有采集、写入或关联批次字段，未记录的表不推算。',
                     '此处仅统计 SQLite；原始响应文件、财报 PDF 和备份单独占用磁盘。']}


def sqlite3_version(conn):
    return conn.execute('SELECT sqlite_version()').fetchone()[0]
