"""One public batch per PCF or exchange share list."""
import json
from stock_analysis.collection.collection import (Cancelled, begin_batch, encoded, finish_batch,
    parsed_source, read_source, archive_source)
from stock_analysis.infrastructure.storage import utc_now
from . import daily_parsers as parse, daily_storage as store

SH = 'https://query.sse.com.cn/'
SZ = 'https://fund.szse.cn/api/report/ShowReport'
REFERER = {'sh':'https://www.sse.com.cn/', 'sz':'https://fund.szse.cn/marketdata/fundslist/index.html'}


def archived_pcf(db, code, day, provider):
    # Explicit verification captures only. Trust the XML date, never the URL date alone.
    with db.connection() as conn:
        ids = [r[0] for r in conn.execute("""SELECT id FROM collection_sources
            WHERE dataset IN ('verification.sh','verification.sz') AND source_system=?
            AND parse_status='complete' AND request_status='success'
            AND (json_extract(request_json,'$.params.fundCode')=? OR
                 json_extract(request_json,'$.url') LIKE ?) ORDER BY id DESC""",
            (provider,code,'%/pcf_'+code+'_'+day.replace('-','')+'.xml'))]
    for sid in ids:
        raw, record = read_source(db,sid)
        try:
            parse.pcf(raw,code,day)
        except ValueError:
            continue
        return raw,record


def collect(db, ref, http, key, day, item, review, latest, universe):
    basket = key=='etf_pcf'
    history = not basket and item.startswith('15')
    exchange = ('sh' if item.startswith('5') else 'sz') if basket or history else item
    provider = 'sse_fund' if exchange=='sh' else 'szse_fund'
    dataset = 'etf.pcf' if basket else 'etf.shares.history' if history else 'etf.shares'
    batch = begin_batch(db,ref,dataset,provider,day,day,domain='etf',frequency='daily',
        scope=dict(code=item,exchange=exchange,review=review), parser_version='daily-v1',
        definition_version='pcf-v1' if basket else 'shares-v1',universe_version=universe)
    ids = []

    def fetch(url, params, fmt, parser):
        reply,sid = http.get(batch,provider,dataset,url,params,expect=fmt,
            headers={'Referer':REFERER[exchange], 'User-Agent':'Mozilla/5.0'})
        ids.append(sid)
        return parser(json.loads(reply.content) if fmt=='json' else reply.content)

    try:
        if basket:
            cached = archived_pcf(db,item,day,provider) if not review or day<latest else None
            if cached:
                raw,old = cached
                ids.append(archive_source(db,batch,provider,dataset,json.loads(old['request_json']),1,
                    raw=raw,obtained_at=old['obtained_at'],request_status='reused',reused_source_id=old['id']))
                values = parse.pcf(raw,item,day)
            else:
                if exchange=='sh' and day<latest:
                    raise ValueError(f'{day} {item} 沪市仅提供最新清单，本地无历史证据')
                url = (SH+'etfDownload/downloadETF2Bulletin.do' if exchange=='sh' else
                       f"https://reportdocs.static.szse.cn/files/text/ETFDown/pcf_{item}_{day.replace('-', '')}.xml")
                values = fetch(url,{'fundCode':item} if exchange=='sh' else {},'binary',
                               lambda raw:parse.pcf(raw,item,day))
            count = len(values[1])
            source = ids[0]
        elif history:
            params = dict(SHOWTYPE='JSON',CATALOGID='fund_jjgm',TABKEY='tab1',
                          txtStart=day,txtEnd=day,txtDm=item)
            values = fetch(SZ+'/data',params,'json',lambda obj:parse.sz_history(obj,item,day))
            source,count = ids[0],1
        elif exchange=='sh':
            params = {'isPagination':'true','pageHelp.pageSize':'10000','pageHelp.pageNo':'1',
                'pageHelp.beginPage':'1','pageHelp.cacheSize':'1','pageHelp.endPage':'1',
                'sqlId':'COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L','STAT_DATE':day}
            values = fetch(SH+'commonQuery.do',params,'json',lambda obj:parse.sh_shares(obj,day))
            source, count = ids[0], len(values)
        else:
            if day != latest:
                raise ValueError('深市精确清单仅最新，历史请指定深市 ETF 代码')
            def header():
                return fetch(SZ+'/data',dict(SHOWTYPE='JSON',CATALOGID='1000_lf',TABKEY='tab1'),
                             'json',lambda obj:parse.sz_header(obj,day))
            before = header()
            values = fetch(SZ,dict(SHOWTYPE='xlsx',CATALOGID='1000_lf',TABKEY='tab1'),
                           'binary',lambda raw:parse.sz_shares(raw,before))
            if header()!=before:
                raise ValueError('深市下载期间规模列表发生变化')
            source, count = ids[1], len(values)
        http.check_cancelled()
        for sid in ids:
            parsed_source(db,sid)
        with db.connection(write=True) as conn:
            if basket:
                changed = store.save_pcf(conn,batch,source,item,day,values)
            else:
                changed = store.save_shares(conn,batch,source,item,day,values,'sz_history' if history else exchange+'_list')
            conn.execute("""UPDATE collection_batches SET status='complete',coverage_status=?,
                finished_at=?,result_json=? WHERE id=?""",
                ('complete' if basket else 'unknown',utc_now(),encoded(dict(returned=count,published=changed,unchanged=count-changed)),batch))
        return count
    except Exception as exc:
        for sid in ids:
            parsed_source(db,sid,error=exc)
        finish_batch(db,batch,'cancelled' if isinstance(exc,Cancelled) else 'failed',error=exc)
        raise

